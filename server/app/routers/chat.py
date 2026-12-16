from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
import asyncio
import base64
import json
import logging
import re
from functools import partial

from app import config, speech
from app.engine import prompts
from app.engine.agent_router import AUTO, mark_foreign, resolve_auto
from app.engine.channel_turn import run_channel_turn
from app.engine.device_tools import DeviceTools
from app.engine.executor import AgentExecutor, Stores, resolve_model_for_agent
from app.engine import model_probe
from app.engine.default_model import resolve_default
from app.engine.memory_compactor import cancel_compaction, schedule_compaction
from app.ids import is_valid_id
from app.storage.channel_sessions import mark_operator_turn
from app.models import (Agent, ChatRequest, ChatResponse, ChatMessage,
                        DeviceResult, ModelConfig, SpeakRequest, TranscribeRequest)
from app.storage.sessions import (delegation_history, memory_context, now_iso,
                                  recent_tools, record_turn, record_user_turn, steps_from,
                                  tool_history)

log = logging.getLogger(__name__)

router = APIRouter()


def _sse(agen):
    """Wrap an async generator of event dicts into an SSE StreamingResponse."""
    async def gen():
        async for event in agen:
            yield f"data: {json.dumps(event, default=str)}\n\n"
    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _record_user(session: dict, req: ChatRequest) -> None:
    record_user_turn(session, req.message,
                     [a.model_dump() for a in req.attachments], req.agent_id,
                     req.transcribed)


def _remember_model_override(session: dict, req: ChatRequest) -> None:
    """Keep the chat's model pick and reasoning switch on the CURRENT
    session, for the UI only.

    The override itself travels in every request — this stored copy is what
    lets the selector survive a page reload without pretending to be a
    setting: a new chat starts from a fresh session and is back on the
    default, and nothing outside the web current chat ever reads it."""
    if req.model_override:
        session["model_override"] = req.model_override
    else:
        session.pop("model_override", None)
    # The reasoning checkbox rides along for the same reason and with the same
    # scope. Stored even when False — here False is a choice, not an absence,
    # and popping it would reopen the box on every reload.
    if req.reasoning is None:
        session.pop("reasoning", None)
    else:
        session["reasoning"] = req.reasoning


def _remember_agent_auto(session: dict, on: bool) -> None:
    """Keep the chat's Auto mode on the CURRENT session, for the UI only —
    the exact mirror of _remember_model_override. It needs its own key because
    record_user_turn overwrites session["agent_id"] with the RESOLVED agent on
    every turn (which is also what makes the last-used fallback work), so the
    combo could never read "auto" back from there."""
    if on:
        session["agent_auto"] = True
    else:
        session.pop("agent_auto", None)


async def _route_auto(req: ChatRequest, request: Request, session: dict,
                      named: bool = False) -> str | None:
    """Resolve agent_id "auto" → a concrete id, IN PLACE on ``req``; returns
    the fallback note (or None). The resolution itself is agent_router.
    resolve_auto, shared with the connectors plugin — this wrapper owns the
    web session's Auto flag (web only: a channel session has no selector to
    restore), ``req.agent_auto`` and the HTTP error shape."""
    stores: Stores = request.app.state.stores
    was_auto = req.agent_id == AUTO and stores.agents.get(AUTO) is None
    if not named:
        _remember_agent_auto(session, was_auto)
    try:
        req.agent_id, note = await resolve_auto(
            req.agent_id, req.message, session, stores,
            request.app.state.tool_registry, model_override=req.model_override)
    except ValueError as e:
        raise HTTPException(404, str(e))
    req.agent_auto = was_auto
    return note


def _mark_foreign(prior: list[ChatMessage], session: dict, agent_id: str) -> None:
    """Auto mode only: flag the history turns another agent answered (see
    agent_router.mark_foreign). Outside Auto mode nothing is flagged — a
    manual agent switch mid-chat keeps its long-standing verbatim context
    ("traduci quello sopra" needs it)."""
    if session.get("agent_auto"):
        mark_foreign(prior, session, agent_id)


@router.post("")
async def chat(req: ChatRequest, request: Request) -> ChatResponse:
    stores: Stores = request.app.state.stores
    tool_registry = request.app.state.tool_registry
    session_store = request.app.state.sessions
    live = request.app.state.live

    # Auto-routing: the web chat owns the Auto flag on its current session; a
    # channel session (an external connector on this endpoint) resolves the
    # same way against its own history, no flag. The live check moves up so a
    # busy chat never pays a classification call.
    session = None
    routed_note = None
    if not req.session_id:
        session = session_store.get_current()
        if live.is_active(session["id"]):
            raise HTTPException(409, "A generation is already running for this chat")
        routed_note = await _route_auto(req, request, session)
        if live.is_active(session["id"]):  # the classification took time
            raise HTTPException(409, "A generation is already running for this chat")
    elif req.agent_id == AUTO:
        named_session = await asyncio.to_thread(
            request.app.state.named_sessions.get, req.session_id, req.agent_id)
        note = await _route_auto(req, request, named_session, named=True)
        if note:
            # run() drains no notice event; the log is where this path declares.
            log.info("%s: %s", req.session_id, note)

    try:
        executor = await AgentExecutor.create_for_agent(
            req.agent_id, tool_registry, stores,
            model_override=req.model_override, reasoning=req.reasoning,
            spoken=req.spoken)
    except ValueError as e:
        raise HTTPException(404, str(e))
    if routed_note:
        executor.notice = (f"{executor.notice} {routed_note}"
                           if executor.notice else routed_note)

    # External connectors address their own persistent, per-channel session.
    if req.session_id:
        return await run_channel_turn(req, request.app.state.named_sessions, executor)

    # A compaction still running for this chat would compete with THIS turn for
    # the model, and phase C would discard its result anyway.
    cancel_compaction(session["id"])
    _remember_model_override(session, req)
    prior = [ChatMessage(**m) for m in session.get("conversation", [])]
    _mark_foreign(prior, session, req.agent_id)
    attachments = [a.model_dump() for a in req.attachments] or None

    _record_user(session, req)
    await asyncio.to_thread(session_store.save_current, session)

    mark_operator_turn()
    response = await executor.run(req.message, prior, attachments,
                                  memory_context=memory_context(session),
                                  transcribed=req.transcribed,
                                  delegations=delegation_history(session),
                                  tool_results=tool_history(session),
                                  recent_tools=recent_tools(session))

    conv = [m.model_dump(exclude_none=True) for m in response.conversation]
    steps = steps_from(response.trace, response.tool_results)
    record_turn(session, steps, response.reply, conv, response.reasoning,
                response.context)
    # persist(), not save_current(): the user may have opened another chat
    # while this run was in flight — never clobber the new current.json.
    await asyncio.to_thread(session_store.persist, session)
    schedule_compaction(executor, session["id"], session_store=session_store,
                        live=live)
    return response


def _make_drive(executor, message, prior, attachments, session, session_store, live=None,
                announce_agent: str | None = None, transcribed: bool = False):
    """Build the async routine that drives one turn: stream events from the
    executor, persist the turn, and emit each event into the LiveRun. On Stop
    (task cancellation) it persists the partial answer instead of losing it.

    ``announce_agent`` (Auto mode): the RESOLVED agent id, emitted as the very
    first event so the UI can label the bubble before the first token — the
    ``done`` trace carries it too, but only at the end of the turn. Not
    persisted: the reload path reads the id from the recorded user turn."""
    async def drive(run):
        tool_events: list[dict] = []
        reply_text = ""
        reasoning_text = ""
        recorded = False  # the completed turn has been recorded to `session`
        mark_operator_turn()
        if announce_agent:
            run.emit({"type": "agent", "data": announce_agent})
        try:
            async for event in executor.run_stream(
                    message, prior, attachments, memory_context(session),
                    transcribed=transcribed,
                    delegations=delegation_history(session),
                    tool_results=tool_history(session),
                    recent_tools=recent_tools(session)):
                et = event.get("type")
                # agent_event (a sub-agent's live tokens/tools) is deliberately
                # pass-through: it must reach SSE via run.emit below but never
                # touch reply_text/tool_events — the sub-agent's activity is
                # persisted via the trace's sub_trace, not here.
                if et == "tool_result":
                    tool_events.append(event.get("data", {}))
                elif et == "token":
                    reply_text += event.get("data", "")
                elif et == "reasoning":
                    reasoning_text += event.get("data", "")
                elif et == "clear_tokens":
                    reply_text = ""
                elif et in ("error", "notice"):
                    # A notice ("answering with X because the default is down")
                    # is recorded like an error so it survives a reload: it
                    # explains an answer the user is about to read, and losing
                    # it makes that answer look like it came from the model
                    # they configured.
                    session["messages"].append(
                        {"role": et, "text": str(event.get("data", "")), "ts": now_iso()}
                    )
                    await asyncio.to_thread(session_store.persist, session)
                elif et == "done":
                    data = event.get("data", {})
                    steps = steps_from(data.get("trace"), tool_events)
                    # Record + persist BEFORE emitting 'done' so a client that
                    # reacts to 'done' by reloading reads the fully-recorded
                    # turn. Sessions grow large (full traces) so the write runs
                    # off the event loop, but shielded: a Stop landing in this
                    # window must not lose the completed turn or trigger the
                    # partial-answer path below on top of it.
                    record_turn(session, steps, data.get("reply") or reply_text,
                                data.get("conversation"),
                                data.get("reasoning") or reasoning_text,
                                data.get("context"))
                    recorded = True
                    await asyncio.shield(asyncio.to_thread(session_store.persist, session))
                    schedule_compaction(executor, session["id"],
                                        session_store=session_store, live=live)
                run.emit(event)
        except asyncio.CancelledError:
            # Stop pressed mid-generation: keep the partial answer, unless the
            # turn already completed (Stop raced the final write). Persist
            # synchronously — no new awaits in an already-cancelled task.
            # The partial answer goes into the conversation too, not only on
            # screen: "stop and write" means the next message builds on it.
            if not recorded:
                partial = (f"{reply_text}\n\n{prompts.INTERRUPTED}" if reply_text
                           else prompts.INTERRUPTED)
                record_turn(session, steps_from(None, tool_events), partial, None,
                            reasoning_text)
                session.setdefault("conversation", []).extend(
                    executor.interrupted_turn(message, attachments, partial))
                session_store.persist(session)
            raise
    return drive


@router.post("/stream")
async def chat_stream(req: ChatRequest, request: Request):
    stores: Stores = request.app.state.stores
    tool_registry = request.app.state.tool_registry
    session_store = request.app.state.sessions
    live = request.app.state.live

    session = session_store.get_current()
    sid = session["id"]

    # If a generation is already running for this chat, just attach to it
    # (defensive: the UI shows Stop, not Send, while a run is active).
    # Checked BEFORE auto-routing, so a re-attach never pays an LLM call.
    if live.is_active(sid):
        return _sse(live.get(sid).subscribe())

    routed_note = await _route_auto(req, request, session)
    # Re-checked: the classification above can take seconds, and live.start()
    # overwrites silently — a second Send in that window must attach, not
    # start a twin run on the same session.
    if live.is_active(sid):
        return _sse(live.get(sid).subscribe())
    try:
        executor = await AgentExecutor.create_for_agent(
            req.agent_id, tool_registry, stores,
            model_override=req.model_override, reasoning=req.reasoning,
            spoken=req.spoken)
    except ValueError as e:
        raise HTTPException(404, str(e))
    if routed_note:
        # Rides the existing notice machinery: emitted once at depth 0,
        # recorded in the session by _make_drive, drawn above the bubble.
        executor.notice = (f"{executor.notice} {routed_note}"
                           if executor.notice else routed_note)
    if req.device and req.device.tools:
        # A call to the device is an event on this turn's own stream. The run
        # is looked up when the call is made: it does not exist yet.
        executor.device = DeviceTools(
            [tool.model_dump() for tool in req.device.tools],
            partial(request.app.state.device_calls.ask,
                    lambda event: live.get(sid).emit(event), req.device.id))

    cancel_compaction(sid)  # same reason as in chat() above
    _remember_model_override(session, req)

    prior = [ChatMessage(**m) for m in session.get("conversation", [])]
    _mark_foreign(prior, session, req.agent_id)
    attachments = [a.model_dump() for a in req.attachments] or None

    _record_user(session, req)
    await asyncio.to_thread(session_store.save_current, session)

    drive = _make_drive(executor, req.message, prior, attachments, session,
                        session_store, live,
                        announce_agent=req.agent_id if req.agent_auto else None,
                        transcribed=req.transcribed)
    run = live.start(sid, drive)
    return _sse(run.subscribe())


@router.post("/device-result/{call_id}")
async def chat_device_result(call_id: str, answer: DeviceResult, request: Request) -> dict:
    """A device's answer to a ``device_call`` event of a running turn."""
    if not request.app.state.device_calls.answer(call_id, answer.model_dump()):
        raise HTTPException(404, "No call is waiting for this answer")
    return {"ok": True}


@router.get("/capabilities")
async def chat_capabilities(request: Request, agent_id: str = "",
                            model_override: str = "") -> dict:
    """What the chat composer may offer for this (agent, model) pair.

    Only the frontend needs this: to name the model that will answer (the
    picker's "default" says nothing on its own) and to decide whether to draw
    the reasoning checkbox. It exists because the composer cannot work out the
    effective model on its own: most agents sit on the "default" sentinel,
    whose resolution includes a fallback to a reachable local model, and
    reimplementing that precedence in JS would give two answers that drift.

    Never raises for a bad pair — an unknown agent or a deleted override is
    "no switch to offer", and the real error belongs to the turn that
    follows, where it can be stated properly.
    """
    stores: Stores = request.app.state.stores
    out = {"model_id": None, "model_name": None, "reasoning": False,
           "reasoning_default": None,
           # Set when the default is down and another model stands in: the
           # picker must say so before the turn does, or the stand-in reads
           # as the user's own choice.
           "fallback_note": None,
           # The microphone button: shown only where a recording can become text.
           "transcribe": speech.transcription_available(request.app.state.tool_registry),
           # Languages the server reads replies in; the page uses the browser's
           # voice for any other.
           "speak": speech.voice_languages(),
           # Whether the composer offers the device's own tools (screen,
           # position, camera): the agent's switch. Auto picks the agent per
           # message, so there it is enough that one of them accepts.
           "device_tools": False}
    # Auto mode picks the agent only once the message is known, so there is no
    # effective model yet; the models it routes between are the user's own, so
    # fall back to the chat's own default rather than promising nothing.
    agent_data = stores.agents.get(agent_id) if agent_id else None
    agent = None
    if agent_id == AUTO:
        out["device_tools"] = any(
            a.get("device_tools") and a.get("enabled", True)
            for a in stores.agents.list_all())
    try:
        if agent_data is not None:
            agent = Agent(**agent_data)
            out["device_tools"] = agent.device_tools
            cfg, out["fallback_note"] = await resolve_model_for_agent(
                agent, stores, model_override or None)
        elif model_override:
            data = stores.models.get(model_override)
            if data is None:
                return out
            cfg = ModelConfig(**data)
        else:
            cfg, out["fallback_note"] = await resolve_default(
                stores.models, config.settings.default_model_id)
        # Named before the probe: a backend that is down still answers with
        # this model, so the UI must keep showing which one it is.
        out["model_id"] = cfg.id
        out["model_name"] = cfg.name or cfg.id
        info = await model_probe.probe(cfg)
        out["reasoning"] = model_probe.reasoning_support(cfg, info)["supported"]
        # The agent's own setting first, as create_for_agent applies it: the
        # lightbulb must show what the turn will do when left alone.
        out["reasoning_default"] = (agent.reasoning if agent is not None
                                    and agent.reasoning is not None else cfg.reasoning)
    except Exception as e:
        log.debug("Chat capabilities for '%s': %s", agent_id, e)
    return out


# The container a browser records in -> the extension of the stored file.
# document_extract picks the audio path by extension, and ".mp4" would read as
# a video: Safari's recording becomes .m4a.
_VOICE_EXT = {"webm": ".webm", "ogg": ".ogg", "mp4": ".m4a", "x-m4a": ".m4a",
              "aac": ".aac", "mpeg": ".mp3", "wav": ".wav", "x-wav": ".wav"}


@router.post("/transcribe")
async def chat_transcribe(req: TranscribeRequest, request: Request) -> dict:
    """A voice message from the chat's microphone, as text. The client then
    sends the turn with it, the recording attached and ``transcribed`` set.
    ``text`` is "" when no speech was recognized."""
    registry = request.app.state.tool_registry
    if not speech.transcription_available(registry):
        raise HTTPException(503, "Speech transcription is not installed")
    head, _, b64 = (req.data.partition(",") if req.data.startswith("data:")
                    else ("", "", req.data))
    try:
        content = base64.b64decode(b64, validate=True)
    except ValueError:
        raise HTTPException(400, "data is not valid base64")
    if not content:
        raise HTTPException(400, "Empty recording")
    if len(content) > speech.MAX_AUDIO:
        raise HTTPException(413, "Recording too large")
    container = re.match(r"data:audio/([\w.+-]+)", head)
    ext = _VOICE_EXT.get(container.group(1).lower() if container else "", ".webm")
    try:
        text = await speech.transcribe(registry, content, "voice" + ext,
                                      req.language.strip()[:8] or None)
    except Exception as e:
        log.warning("Chat transcription failed: %s", e)
        raise HTTPException(502, "Transcription failed")
    return {"text": text}


@router.post("/speak")
async def chat_speak(req: SpeakRequest) -> Response:
    """Read ``text`` aloud with the server's Piper voice for ``language``:
    the WAV the page plays. 404 when no voice speaks that language, so the
    page falls back to the browser's own."""
    text = req.text.strip()
    # Piper writes no audio for text without a letter or a digit, and an empty
    # WAV is an error to the browser's decoder rather than silence.
    if not any(ch.isalnum() for ch in text):
        raise HTTPException(400, "Nothing to read")
    if len(text) > speech.MAX_SPEAK_CHARS:
        raise HTTPException(413, "Text too long")
    if not speech.voice_languages():
        raise HTTPException(503, "Speech synthesis is not installed")
    try:
        audio = await asyncio.to_thread(speech.synthesize, text, req.language)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        log.warning("Speech synthesis failed: %s", e)
        raise HTTPException(502, "Speech synthesis failed")
    return Response(audio, media_type="audio/wav")


def _live_session_id(request: Request, session_id: str) -> str:
    """The session a live query is about: the one named, else the current web
    chat. Naming one is how the UI watches a run it did not start — an
    autonomous wake runs under its own session id, through the same manager."""
    if session_id:
        return _valid_session_id(session_id)
    return request.app.state.sessions.get_current()["id"]


@router.get("/stream/attach")
async def chat_attach(request: Request, session_id: str = ""):
    """Attach to a live generation (replay + tail): the current chat's when the
    user returns to it mid-answer, or the one of ``session_id``, read-only."""
    live = request.app.state.live
    run = live.get(_live_session_id(request, session_id))
    if run is None:
        async def idle():
            yield {"type": "idle"}
        return _sse(idle())
    return _sse(run.subscribe())


@router.post("/stop")
async def chat_stop(request: Request):
    """Stop the generation in progress for the current chat."""
    session_store = request.app.state.sessions
    live = request.app.state.live
    session = session_store.get_current()
    stopped = await live.stop(session["id"])
    return {"stopped": stopped}


@router.get("/live")
async def chat_live(request: Request, session_id: str = ""):
    """Whether a generation is running for the current chat, or for
    ``session_id``."""
    return {"active": request.app.state.live.is_active(
        _live_session_id(request, session_id))}


def _valid_session_id(session_id: str) -> str:
    """Path segments become filenames: reject anything outside the safe id
    charset (mirrors ChatRequest.session_id validation)."""
    if not is_valid_id(session_id):
        raise HTTPException(400, "invalid session_id")
    return session_id


@router.get("/sessions/{session_id}")
async def get_named_session(session_id: str, request: Request):
    """Fetch a channel-scoped session (used by external connectors)."""
    _valid_session_id(session_id)
    named = request.app.state.named_sessions
    if not named.exists(session_id):
        raise HTTPException(404, "Session not found")
    return await asyncio.to_thread(named.get, session_id)


@router.delete("/sessions/{session_id}")
async def delete_named_session(session_id: str, request: Request):
    """Reset a channel-scoped conversation (e.g. Telegram /reset command).

    Before clearing it, the store archives the conversation into the web UI
    history so past external (bot) chats remain reviewable in the storico —
    the reset "closes" the conversation just like starting a new chat archives
    the current one. Deliberately idempotent (a double /reset is fine)."""
    _valid_session_id(session_id)
    named = request.app.state.named_sessions
    _existed, archived = await named.archive_and_reset(session_id)
    return {"ok": True, "archived": archived}
