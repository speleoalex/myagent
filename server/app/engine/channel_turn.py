"""One agent turn against a channel-scoped named session.

Extracted from the chat router because it has two callers that must not drift:
the HTTP endpoint (`POST /api/chat` with a session_id) and any in-process
connector plugin driving a messaging channel. The per-session lock lives here,
so both callers get the serialization for free instead of each remembering to
take it.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager

from app import skills
from app.engine import privacy
from app.models import Agent, ChatRequest, ChatResponse, ChatMessage
from app.engine.agent_router import (AUTO, invocation_agent, mark_foreign,
                                     mark_guest_notifications)
from app.engine.turn.permissions import granted_tools, invocation_refusal
from app.engine.memory_compactor import cancel_compaction, schedule_compaction
from app.storage.channel_sessions import holding
from app.storage.sessions import (delegation_history, memory_context,
                                  now_iso, recent_tools, record_turn,
                                  record_user_turn, steps_from, title_from,
                                  tool_history)

# The turns in flight, by session id. A messaging channel's turn runs under no
# LiveRun, so without this nothing could tell that its agent is working.
_running: dict[str, dict] = {}


def running() -> list[dict]:
    """The channel turns in flight, in the shape of LiveRunManager.active()."""
    return list(_running.values())


def channel_skills(stores, tool_registry, agent_id: str) -> list[skills.Skill]:
    """The skills a person may start from a channel bound to ``agent_id``:
    those its turn would run, asked of the turn's own rule (invocation_refusal,
    with the barrier of a turn from outside). A bot's command menu lists them.

    On Auto the router sends a skill to the agent it names or to the first
    that holds its tools (invocation_agent); the menu asks about that agent."""
    out = []
    for skill in sorted(skills.load_skills().values(), key=lambda s: s.id):
        if not skill.user_invocable:
            continue
        target = (invocation_agent((skill,), stores, tool_registry, None)
                  if agent_id == AUTO else agent_id)
        data = stores.agents.get(target) if target else None
        if not data or not data.get("enabled", True):
            continue
        agent = Agent(**data)
        invoked = skills.invoke([skill], "")
        if invoked and not invocation_refusal(
                invoked, agent, granted_tools(tool_registry, agent.tools, True), True,
                stores, tool_registry):
            out.append(skill)
    return out


@contextmanager
def _in_flight(req: ChatRequest):
    _running[req.session_id] = {"session_id": req.session_id, "agent_id": req.agent_id,
                                "kind": "channel", "source": req.source or "",
                                "since": now_iso()}
    try:
        yield
    finally:
        _running.pop(req.session_id, None)


async def run_channel_turn(req: ChatRequest, named, executor, *,
                           event_sink=None, reply_to: dict | None = None,
                           report_of: str = "", external: bool = True,
                           typed: bool = True) -> ChatResponse:
    """Run one turn against a channel-scoped named session (external
    connectors). Serialized per session_id so concurrent messages from the same
    external chat can't interleave their conversation writes.

    Turns are recorded with the same storage helpers as web chats
    (record_user_turn / record_turn), so channel sessions share the web
    session format — title, attachments and the recursive tool trace included.

    Also the turn of every other named session: a background job's own turns
    (``event_sink`` streams them into the job's live run) and the report of a
    job (``report_of``, its id: the user message is recorded as the report's
    first line, AgentExecutor.history_message). ``reply_to`` is where a job
    launched in this turn reports (app.engine.jobs.reply_address); None = this
    turn may not launch one.

    ``external`` (AgentExecutor.external) is set here, the one way in for a
    connector plugin, which may be older than the flag: a turn is from
    outside unless its caller, a job, says otherwise.

    ``typed``: a person wrote ``req.message``, so a ``/skill`` in it is
    invoked (skills.invocation). False for a job's turns, whose message a
    model wrote: ``external`` cannot tell, a job launched from a channel
    keeps it."""
    sid = req.session_id
    executor.external = external
    if reply_to is not None:
        executor.reply_to = reply_to
    async with named.lock(sid):
        session = await asyncio.to_thread(named.get, sid, req.agent_id)
        # A compaction still running for this session would compete with THIS
        # turn for the model, and would be discarded anyway.
        cancel_compaction(sid)
        # Provenance: upgrade sessions created before these fields existed.
        session.setdefault("channel", sid)
        # A job's session of a temporary chat is temporary too: no compaction
        # into the worker's memory, no archive on rotation, no recall.
        if privacy.temporary():
            session["temporary"] = True
        if req.source:
            session["source"] = req.source
        if not session.get("title"):
            # Legacy light-format sessions carry no title: backfill it from
            # the conversation's first user message, so the turn recorder
            # doesn't title a years-old chat with whatever message arrives today.
            first = next((m.get("text") or "" for m in session.get("messages", [])
                          if m.get("role") == "user" and m.get("text")), "")
            if first:
                session["title"] = title_from(first)
        prior = [ChatMessage(**m) for m in session.get("conversation", [])]
        # A binding on "auto" routes per message, so this session's history
        # may hold other agents' turns: quoted, not imitated. Gated on the
        # request flag like the web chat's Auto mode — an admin who re-points
        # a binding to a fixed agent keeps the verbatim history.
        if req.agent_auto:
            session["agent_auto"] = True  # the web UI's "via <agent>" labels
            mark_foreign(prior, session, req.agent_id)
        mark_guest_notifications(prior, session, req.agent_id)
        attachments = [a.model_dump() for a in req.attachments] or None

        # Provenance the MODEL sees: who wrote this, on which channel. Prefixed
        # to the message (so a group chat, where the sender changes at every
        # turn, stays attributable in the conversation history) and kept out of
        # the display record below — the UI shows what the person typed.
        # No English words in the wrapper: a small model reads the FIRST line
        # of the user turn as the user's language, and "Message from" was
        # enough to flip whole replies to English (observed on Qwen3-VL-4B).
        invoked = skills.invocation(req.message) if typed else None
        model_message = invoked.text if invoked else req.message
        if req.sender:
            model_message = f"[{req.sender}]\n{model_message}"

        # Tell the code the turn runs that THIS session's lock is taken, so a
        # notify_user to the person being answered does not wait on it (see
        # app.storage.channel_sessions.holding).
        with holding(named, sid), _in_flight(req):
            response = await executor.run(model_message, prior, attachments,
                                          memory_context=memory_context(session),
                                          transcribed=req.transcribed,
                                          delegations=delegation_history(session),
                                          tool_results=tool_history(session),
                                          recent_tools=recent_tools(session),
                                          event_sink=event_sink, invoked=invoked)

        conv = [m.model_dump(exclude_none=True) for m in response.conversation]
        record_user_turn(session,
                         executor.history_message if report_of else req.message,
                         [a.model_dump() for a in req.attachments], req.agent_id,
                         req.transcribed, job=report_of)
        record_turn(session, steps_from(response.trace, response.tool_results),
                    response.reply, conv, response.reasoning, response.context)
        await asyncio.to_thread(named.save_rotating, sid, session)
    schedule_compaction(executor, sid, named=named)
    return response
