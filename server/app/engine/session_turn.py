"""One turn of the web chat, driven in the background (a LiveRun).

Here and not in the chat router because the router is not its only caller: the
job runner (app.engine.jobs) runs a report turn in a web chat the same way, and
the engine must not import a router.
"""
from __future__ import annotations

import asyncio

from app.engine import prompts
from app.engine.agent_router import mark_foreign
from app.engine.memory_compactor import schedule_compaction
from app.storage.channel_sessions import mark_operator_turn
from app.storage.sessions import (delegation_history, memory_context, now_iso,
                                  recent_tools, record_turn, steps_from,
                                  tool_history)


def mark_foreign_if_auto(prior, session: dict, agent_id: str) -> None:
    """Auto mode only: flag the history turns another agent answered (see
    agent_router.mark_foreign). Outside Auto mode nothing is flagged — a
    manual agent switch mid-chat keeps its long-standing verbatim context
    ("traduci quello sopra" needs it)."""
    if session.get("agent_auto"):
        mark_foreign(prior, session, agent_id)


def make_web_drive(executor, message, prior, attachments, session, session_store, live=None,
                   announce_agent: str | None = None, transcribed: bool = False,
                   invoked=None):
    """Build the async routine that drives one turn: stream events from the
    executor, persist the turn, and emit each event into the LiveRun. On Stop
    (task cancellation) it persists the partial answer instead of losing it.

    ``announce_agent`` (Auto mode, or a skill that runs on another agent):
    the RESOLVED agent id, emitted as the very first event so the UI can label
    the bubble before the first token — the ``done`` trace carries it too, but
    only at the end of the turn. Not persisted: the reload path reads the id
    from the recorded user turn. ``invoked``: see AgentExecutor.run_stream."""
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
                    recent_tools=recent_tools(session),
                    invoked=invoked):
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
                    await asyncio.to_thread(
                        session_store.persist_finished if et == "error"
                        else session_store.persist, session)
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
                    await asyncio.shield(
                        asyncio.to_thread(session_store.persist_finished, session))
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
