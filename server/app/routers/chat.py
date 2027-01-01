from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
import asyncio
import base64
import json
import logging
import re
from contextlib import contextmanager
from functools import partial

from app import config, skills, speech, voices
from app.engine.agent_router import AUTO, invocation_agent, resolve_auto
from app.engine.channel_turn import run_channel_turn
from app.engine.session_turn import make_web_drive, mark_foreign_if_auto
from app.engine.device_tools import DeviceTools
from app.engine.jobs import reply_address
from app.engine.executor import AgentExecutor, Stores
from app.engine.live import LiveRun
from app.engine.turn.permissions import lendable
from app.engine.llm_provider import LLMProvider
from app.engine import model_probe, privacy
from app.engine.default_model import resolve_default, resolve_model_for_agent
from app.engine.memory_compactor import cancel_compaction, schedule_compaction
from app.ids import is_valid_id
from app.routers.chat_scope import chat_page, chat_slot, expect_chat
from app.storage.attachments import MAX_BYTES, is_text, store_attachment
from app.storage.channel_sessions import mark_operator_turn
from app.models import (Agent, ChatRequest, ChatResponse, ChatMessage,
                        DeviceResult, ModelConfig, SpeakRequest, TranscribeRequest)
from app.storage.sessions import (delegation_history, memory_context, recent_tools, record_turn, record_user_turn, steps_from,
                                  tool_history)
from app.tools.registry import ToolRegistry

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


def _remember_chat_choices(session: dict, req: ChatRequest) -> None:
    """Keep the chat's model pick, reasoning switch and switched-on tools on
    the CURRENT session, for the UI only.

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
    if req.tools:
        session["tools_on"] = req.tools
    else:
        session.pop("tools_on", None)
    # The privacy shield: same scope, and the turn's choice reads it from
    # here (privacy.from_session). Stored even when False, like reasoning.
    if req.mask is None:
        session.pop("mask", None)
    else:
        session["mask"] = req.mask


def _remember_agent_auto(session: dict, on: bool) -> None:
    """Keep the chat's Auto mode on the CURRENT session, for the UI only —
    the exact mirror of _remember_chat_choices. It needs its own key because
    record_user_turn overwrites session["agent_id"] with the RESOLVED agent on
    every turn (which is also what makes the last-used fallback work), so the
    combo could never read "auto" back from there."""
    if on:
        session["agent_auto"] = True
    else:
        session.pop("agent_auto", None)


async def _route_auto(req: ChatRequest, request: Request, session: dict,
                      named: bool = False,
                      invoked: skills.Invocation | None = None) -> str | None:
    """Resolve agent_id "auto" → a concrete id, IN PLACE on ``req``; returns
    the fallback note (or None). The resolution itself is agent_router.
    resolve_auto, shared with the connectors plugin — this wrapper owns the
    web session's Auto flag (web only: a channel session has no selector to
    restore), ``req.agent_auto`` and the HTTP error shape.

    ``invoked`` (web only): a skill takes the chat to the agent it runs on
    even when an agent is selected, and the stream names it so the selector
    follows. A channel's agent is fixed: there the executor refuses."""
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
    if invoked and not was_auto:
        req.agent_id = invocation_agent(invoked.skills, stores, request.app.state.tool_registry,
                                        req.agent_id, req.tools) or req.agent_id
    return note


@contextmanager
def _one_turn(live, session_id: str):
    """Hold the chat for the turn being started, or 409. Never attach to the
    running one instead: the message would be lost with nobody told."""
    if live.is_active(session_id):
        raise HTTPException(409, "A generation is already running for this chat")
    with live.hold(session_id):
        yield


@router.post("")
async def chat(req: ChatRequest, request: Request,
               slot: str = Depends(chat_slot), page: str = Depends(chat_page)) -> ChatResponse:
    if req.session_id:
        return await _answer(req, request, None)
    session = request.app.state.sessions.get_current(slot)
    expect_chat(session, req.chat_id)
    with _one_turn(request.app.state.live, session["id"]):
        response = await _answer(req, request, session)
    # No run to follow here: the other pages read the chat once it is written.
    request.app.state.presence.changed(slot, session["id"], page)
    return response


async def _answer(req: ChatRequest, request: Request, session: dict | None) -> ChatResponse:
    """The turn of ``chat``: on ``session``, the client's active chat, or on
    the channel session the request names."""
    stores: Stores = request.app.state.stores
    tool_registry = request.app.state.tool_registry
    session_store = request.app.state.sessions
    live = request.app.state.live

    # Auto-routing: the web chat owns the Auto flag on its current session; a
    # channel session (an external connector on this endpoint) resolves the
    # same way against its own history, no flag.
    routed_note = None
    invoked = None
    if session is not None:
        # Before routing: the auto-router's call is a call of this turn too.
        _remember_chat_choices(session, req)
        privacy.from_session(session)
        invoked = skills.invocation(req.message)
        routed_note = await _route_auto(req, request, session, invoked=invoked)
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
    # No origin over HTTP: a job launched here reports into the session, and
    # nothing knows where to deliver it beyond.
    if req.session_id:
        return await run_channel_turn(req, request.app.state.named_sessions, executor,
                                      reply_to=reply_address("named", req.session_id))
    executor.reply_to = reply_address("web", session["id"])
    executor.chat_tools = req.tools

    # A compaction still running for this chat would compete with THIS turn for
    # the model, and phase C would discard its result anyway.
    cancel_compaction(session["id"])
    prior = [ChatMessage(**m) for m in session.get("conversation", [])]
    mark_foreign_if_auto(prior, session, req.agent_id)
    attachments = [a.model_dump() for a in req.attachments] or None

    _record_user(session, req)
    # persist, not save_current: routing took seconds, and the chat may have
    # ended meanwhile (a temporary one must not come back).
    await asyncio.to_thread(session_store.persist, session)

    mark_operator_turn()
    response = await executor.run(invoked.text if invoked else req.message, prior, attachments,
                                  memory_context=memory_context(session),
                                  transcribed=req.transcribed,
                                  delegations=delegation_history(session),
                                  tool_results=tool_history(session),
                                  recent_tools=recent_tools(session),
                                  invoked=invoked)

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


@router.post("/stream")
async def chat_stream(req: ChatRequest, request: Request,
                      slot: str = Depends(chat_slot), page: str = Depends(chat_page)):
    """Start a turn on the client's active chat and stream it. 409 while one
    is running there: ``/stream/attach`` is how to follow it. 410 when the
    page shows a chat this client no longer holds."""
    session = request.app.state.sessions.get_current(slot)
    expect_chat(session, req.chat_id)
    with _one_turn(request.app.state.live, session["id"]):
        run = await _start_turn(req, request, session, slot, page)
    return _sse(run.subscribe())


async def _start_turn(req: ChatRequest, request: Request, session: dict,
                      slot: str, page: str) -> LiveRun:
    """Record the message and start the turn that answers it."""
    stores: Stores = request.app.state.stores
    tool_registry = request.app.state.tool_registry
    session_store = request.app.state.sessions
    live = request.app.state.live
    sid = session["id"]

    # Before routing: the auto-router's call is a call of this turn too. The
    # run started below inherits the choice (live.start copies the context).
    _remember_chat_choices(session, req)
    privacy.from_session(session)
    invoked = skills.invocation(req.message)
    requested = req.agent_id
    routed_note = await _route_auto(req, request, session, invoked=invoked)
    # A temporary chat closed while the classification ran is gone, and there
    # was no run yet for its end to stop. Not 409: the page sends that again.
    if session.get("temporary") and not session_store.is_current(sid):
        raise HTTPException(410, "This temporary chat was closed")
    try:
        executor = await AgentExecutor.create_for_agent(
            req.agent_id, tool_registry, stores,
            model_override=req.model_override, reasoning=req.reasoning,
            spoken=req.spoken)
    except ValueError as e:
        raise HTTPException(404, str(e))
    if routed_note:
        # Rides the existing notice machinery: emitted once at depth 0,
        # recorded in the session by make_web_drive, drawn above the bubble.
        executor.notice = (f"{executor.notice} {routed_note}"
                           if executor.notice else routed_note)
    if req.device and req.device.tools:
        # A call to the device is an event on this turn's own stream. The run
        # is looked up when the call is made: it does not exist yet.
        executor.devices.append(DeviceTools(
            [tool.model_dump() for tool in req.device.tools],
            partial(request.app.state.device_calls.ask,
                    lambda event: live.get(sid).emit(event), req.device.id),
            req.device.replaces))
    # After the writer's own: the first device wins a name.
    executor.devices += request.app.state.presence.devices(slot, page)

    cancel_compaction(sid)  # same reason as in chat() above
    executor.reply_to = reply_address("web", sid)
    executor.chat_tools = req.tools

    prior = [ChatMessage(**m) for m in session.get("conversation", [])]
    mark_foreign_if_auto(prior, session, req.agent_id)
    attachments = [a.model_dump() for a in req.attachments] or None

    _record_user(session, req)
    await asyncio.to_thread(session_store.persist, session)  # see chat()

    drive = make_web_drive(executor, invoked.text if invoked else req.message, prior,
                        attachments, session, session_store, live,
                        announce_agent=(req.agent_id if req.agent_auto
                                        or req.agent_id != requested else None),
                        transcribed=req.transcribed, invoked=invoked)
    return live.start(sid, drive, agent_id=req.agent_id, kind="chat", page=page)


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
           "speak": voices.languages(),
           # Whether the composer offers the device's own tools (screen,
           # position, camera): the agent's switch. Auto picks the agent per
           # message, so there it is enough that one of them accepts.
           "device_tools": False,
           # The agent fixes its own model: the picker's "no pick" option
           # names it as the agent's, not as the default (a pick still wins).
           "pinned": False,
           # The model's privacy flag (off | on | always): what the shield
           # shows when the chat has not touched it, and whether it may.
           "masking": "off"}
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
            out["pinned"] = agent.model_id not in ("", "default")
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
        out["masking"] = cfg.masking
        info = await model_probe.probe(cfg)
        out["reasoning"] = model_probe.reasoning_support(cfg, info)["supported"]
        # The agent's own setting first, as create_for_agent applies it: the
        # lightbulb must show what the turn will do when left alone.
        out["reasoning_default"] = (agent.reasoning if agent is not None
                                    and agent.reasoning is not None else cfg.reasoning)
    except Exception as e:
        log.debug("Chat capabilities for '%s': %s", agent_id, e)
    return out


@router.get("/inject")
async def chat_inject(request: Request, agent_id: str = "", lend: bool = True) -> dict:
    """What the chat's "+" offers with ``agent_id``: the skills the user may
    start and the tools they may switch on or lend, each with what picking it
    does. Decided by the rules the turn applies (invocation_agent,
    lendable), so the menu never promises what the turn refuses. On Auto, or
    for an agent that is gone, nothing has a state: the agent is known only
    once the message is routed.

    A skill: ``agent`` is the one it names ("" = none, or gone), known on
    Auto too; ``runs_on`` the agent the chat moves to ("" = this one),
    ``lend`` the tools lent with it, ``missing`` those no agent can give it
    (it cannot run). One whose agent is switched off is left out: it runs
    nowhere. A tool: ``state`` is ``on`` (always in the turn), ``gate``
    (held behind activate_tools), ``lend`` or ``locked`` (granted only on
    the agent's page); ``tokens`` is what its schema adds to every request.

    ``lend=false`` is the task form's question: a task lends nothing, so a
    tool its agent lacks moves the skill to an agent that has it, or is
    missing."""
    stores: Stores = request.app.state.stores
    registry: ToolRegistry = request.app.state.tool_registry
    agent = stores.agents.get(agent_id) if agent_id and agent_id != AUTO else None
    held: set[str] | None = None
    if agent is not None:
        grant = agent.get("tools", [])
        # An MCP wildcard is expanded only by the definitions.
        held = set(registry.expand_tool_ids(grant)) | {
            d["id"] for d in registry.get_definitions_for_agent(grant)}
    out_skills = []
    for skill in sorted(skills.load_skills().values(), key=lambda s: s.id):
        owner = stores.agents.get(skill.agent) if skill.agent else None
        if not skill.user_invocable or (owner and not owner.get("enabled", True)):
            continue
        row = {"id": skill.id, "description": skill.description,
               "argument_hint": skill.argument_hint, "argument_path": skill.argument_path,
               "user_only": not skill.model_invocable,
               "agent": skill.agent if owner else "",
               "runs_on": "", "lend": [], "missing": []}
        if held is not None:
            target = invocation_agent((skill,), stores, registry, agent_id,
                                      list(skill.tools) if lend else None) or agent_id
            if target != agent_id:
                row["runs_on"] = target
            else:
                absent = [t for t in skill.tools if t not in held]
                can_lend = {d["id"] for d in registry.get_definitions_for_agent(absent)
                            if lendable(d)} if lend else set()
                row["lend"] = [t for t in absent if t in can_lend]
                row["missing"] = [t for t in absent if t not in can_lend]
        out_skills.append(row)
    out_tools = []
    for d in registry.get_all_definitions(include_mcp=True):
        # The gate is no tool to pick, and a memory tool works only with the
        # agent's memory on.
        if d["id"] == "activate_tools" or d.get("category") == "memory" \
                or d.get("available") is False:
            continue
        state = None
        if held is not None:
            state = (("gate" if agent.get("lazy_tools") else "on") if d["id"] in held
                     else "lend" if lendable(d) else "locked")
        server = (d.get("mcp") or {}).get("server")
        out_tools.append({
            "id": d["id"], "name": d.get("name") or d["id"],
            "description": d.get("description", ""),
            "group": d.get("category") or (f"mcp:{server}" if server else ""),
            "state": state,
            "tokens": LLMProvider._estimate_tokens(
                json.dumps(ToolRegistry.to_openai_format([d])))})
    return {"skills": out_skills, "tools": out_tools}


# The container a browser records in -> the extension of the stored file.
# The readers are picked by extension, and ".mp4" would read as a video (a
# video reader may claim it): Safari's recording becomes .m4a.
_VOICE_EXT = {"webm": ".webm", "ogg": ".ogg", "mp4": ".m4a", "x-m4a": ".m4a",
              "aac": ".aac", "mpeg": ".mp3", "wav": ".wav", "x-wav": ".wav"}


@router.post("/attachments")
async def chat_attachment(request: Request, name: str = "file",
                          slot: str = Depends(chat_slot)) -> dict:
    """A file for the next message, stored as it came: the message then names
    it by ``path``, so a tool finds the original (a picture's, not the preview
    the vision model gets) and the session never holds its bytes. A raw body,
    not a multipart form, so no extra dependency is needed. ``kind`` says
    whether its content can go into the prompt as text."""
    if int(request.headers.get("content-length") or 0) > MAX_BYTES:
        raise HTTPException(413, "File too large")
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "File too large")
    # For the current chat: a temporary one keeps it in its own folder.
    privacy.from_session(request.app.state.sessions.get_current(slot))
    path = store_attachment(raw, name)
    if not path:
        raise HTTPException(500, "The file could not be saved")
    return {"path": path, "kind": "text" if is_text(raw) else "file"}


@router.post("/transcribe")
async def chat_transcribe(req: TranscribeRequest, request: Request,
                          slot: str = Depends(chat_slot)) -> dict:
    """A voice message from the chat's microphone, as text. The client then
    sends the turn with it, the recording attached and ``transcribed`` set.
    ``text`` is "" when no speech was recognized; ``language`` is the one it
    was transcribed in, which the page reads the reply in."""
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
    privacy.from_session(request.app.state.sessions.get_current(slot))  # see chat_attachment
    try:
        text, heard = await speech.transcription(registry, content, "voice" + ext,
                                                 req.language.strip()[:8] or None)
    except Exception as e:
        log.warning("Chat transcription failed: %s", e)
        raise HTTPException(502, "Transcription failed")
    return {"text": text, "language": heard}


@router.post("/speak")
async def chat_speak(req: SpeakRequest) -> Response:
    """Read ``text`` aloud with the server's Piper voice for ``language``, or
    with ``voice`` (Settings trying one): the WAV the page plays. 404 when there
    is no such voice, so the page falls back to the browser's own."""
    text = req.text.strip()
    # Piper writes no audio for text without a letter or a digit, and an empty
    # WAV is an error to the browser's decoder rather than silence.
    if not any(ch.isalnum() for ch in text):
        raise HTTPException(400, "Nothing to read")
    if len(text) > speech.MAX_SPEAK_CHARS:
        raise HTTPException(413, "Text too long")
    if not voices.languages():
        raise HTTPException(503, "Speech synthesis is not installed")
    try:
        audio = await asyncio.to_thread(speech.synthesize, text, req.language, req.voice)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        log.warning("Speech synthesis failed: %s", e)
        raise HTTPException(502, "Speech synthesis failed")
    return Response(audio, media_type="audio/wav")


def _live_session_id(request: Request, session_id: str, slot: str = "") -> str:
    """The session a live query is about: the one named, else that client's
    active chat (the web UI's, or a slot's). Naming one is how the UI watches a
    run it did not start — an autonomous wake runs under its own session id,
    through the same manager."""
    if session_id:
        return _valid_session_id(session_id)
    return request.app.state.sessions.get_current(slot)["id"]


@router.get("/stream/attach")
async def chat_attach(request: Request, session_id: str = "",
                      slot: str = Depends(chat_slot)):
    """Attach to a live generation (replay + tail): the current chat's when the
    user returns to it mid-answer, or the one of ``session_id``, read-only."""
    live = request.app.state.live
    run = live.get(_live_session_id(request, session_id, slot))
    if run is None:
        async def idle():
            yield {"type": "idle"}
        return _sse(idle())
    return _sse(run.subscribe())


@router.post("/stop")
async def chat_stop(request: Request, session_id: str = "",
                    slot: str = Depends(chat_slot)):
    """Stop the generation in progress for the current chat, or for
    ``session_id`` (a background job's: ``job_<id>``, a delegation's turn or
    a tool call's process)."""
    sid = _live_session_id(request, session_id, slot)
    stopped = (await request.app.state.live.stop(sid)
               or request.app.state.jobs.stop(sid))
    return {"stopped": stopped}


@router.get("/jobs")
async def chat_jobs(request: Request):
    """The background jobs not yet reported, with the chat each reports to:
    the chat shows its own as running, and reloads its history when one of
    another chat ends (that chat then has an unread result)."""
    return request.app.state.jobs.running()


@router.get("/live")
async def chat_live(request: Request, session_id: str = "",
                    slot: str = Depends(chat_slot)):
    """Whether a generation is running for the current chat, or for
    ``session_id``."""
    return {"active": request.app.state.live.is_active(
        _live_session_id(request, session_id, slot))}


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
