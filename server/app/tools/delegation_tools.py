"""call_agent and recall_delegation: an agent hands a request to another
agent, and reads back what agents reported earlier in this chat."""

from __future__ import annotations

import re

# Module-level on purpose (no import cycle: executor -> registry, and neither
# imports this module; main.py wires the handlers after both are loaded).
from app.engine import prompts
from app.engine.executor import AgentExecutor


MAX_AGENT_DEPTH = 5


def trace_resources(trace: dict | None) -> list[dict]:
    """Every file the called agent's turn delivered (its steps' ``resources``),
    deepest delegations included, in order and without duplicates by path."""
    out, seen = [], set()
    for step in (trace or {}).get("steps") or []:
        found = list(step.get("resources") or [])
        found.extend(trace_resources(step.get("sub_trace")))
        for res in found:
            path = res.get("path")
            if path and path not in seen:
                seen.add(path)
                out.append(res)
    return out


def produced_files_note(agent_id: str, resources: list[dict],
                        unattended: bool = False) -> str:
    """The line appended to a sub-agent's reply naming the files it produced.

    Born from the heart-on-Telegram task: the illustrator drew the picture,
    generate_image told it "do not paste the path", and its prose reply was ALL
    the master got back — so the master, asked to send the picture with
    notify_user, invented ``/workspace/heart_image.png`` twice and gave up on the
    attachment the third time. The resources travel in the sub-trace for the
    UI, but the calling MODEL reads only the reply text; this is where the
    names reach it."""
    names = ", ".join(
        f"{r.get('path')} ({r.get('mime')})" if r.get("mime") else str(r.get("path"))
        for r in resources)
    head = f"\n\n[files produced by '{agent_id}', in the workspace: {names}. "
    if unattended:
        # Same correction as resources._note, one level up: during a wake the
        # sub-agent's files were shown to nobody either, and this line is all
        # the caller reads of them.
        return head + ("Nobody has seen them: this turn is unattended. To let "
                       "the user see one, pass its name in notify_user's "
                       "attachments.]")
    return head + ("In a chat they are already shown to the user, so refer to "
                   "them by name and do not paste the path; to send one to "
                   "somebody, pass its name in notify_user's attachments.]")


def _resolve_attachments(executor, indices) -> list[dict]:
    """Map attachment_indices (from a call_agent tool-call) to the parent turn's
    actual attachments. The tool-call only carries small integer indices, so the
    model never has to reproduce base64 blobs. Accepts an int, a list, or a
    loose string (e.g. "[0, 1]" / "0,1") since text-based tool calls vary."""
    pool = executor.turn_attachments if executor is not None else []
    if not pool or indices is None:
        return []
    if isinstance(indices, str):
        indices = [p for p in re.split(r"[,\s]+", indices.strip().strip("[]")) if p]
    elif isinstance(indices, int):
        indices = [indices]
    if not isinstance(indices, (list, tuple)):
        return []

    resolved: list[dict] = []
    seen: set[int] = set()
    for raw in indices:
        try:
            i = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(pool) and i not in seen:
            seen.add(i)
            resolved.append(pool[i])
    return resolved


async def call_agent_handler(
    agent_id: str, message: str, executor=None, attachment_indices=None,
    background=False, _jobs=None, **kwargs
) -> str:
    """Call another agent and return its response.

    ``attachment_indices`` optionally forwards a subset of the current user
    turn's attachments (referenced by 0-based index) to the sub-agent, so a
    router agent can hand an image/file to a specialized sub-agent.

    ``background`` hands the delegation to the job runner (``_jobs``,
    app.engine.jobs) and returns at once; the result comes back as a later
    turn of the caller's session. Honoured only where the executor offered it
    (``may_background``): a model that writes it anyway gets the call run in
    the foreground, which is the safe reading of a parameter it was not given."""
    if executor is None:
        return "ERROR: No executor context available for agent chaining"

    # An empty message is never a real delegation: it is what a small model
    # produces when the prompt pushes it to delegate and it has nothing to say
    # (or when the text-tool-call parser could not find a message). Refuse here,
    # before spawning a sub-agent — the sub-agent would just answer "send me
    # something". The error goes back as the tool result, so the model gets a
    # chance to retry properly or answer the user itself.
    if not (message or "").strip() and not _resolve_attachments(executor, attachment_indices):
        return (
            "ERROR: 'message' is empty. call_agent needs the actual request for "
            f"'{agent_id}' (or an attachment to forward via attachment_indices). "
            "Send the user's request as 'message', or answer the user yourself."
        )

    depth = executor.depth
    if depth >= MAX_AGENT_DEPTH:
        return f"ERROR: Maximum agent chaining depth ({MAX_AGENT_DEPTH}) reached"

    try:
        # Access gate: the caller may only delegate to agents it's allowed to
        # reach (target enabled + callable + in the caller's allowlist). This is
        # the real enforcement — the system-prompt directory is only advisory.
        target = executor.stores.agents.get(agent_id)
        if target is None:
            return f"ERROR: agent '{agent_id}' not found"
        if not executor.can_call(target):
            return f"ERROR: agent '{agent_id}' is not callable from '{executor.agent.id}'"

        if (_jobs is not None and str(background).lower() in ("true", "1", "yes")
                and executor.may_background()):
            # The attachments are this turn's, inline: a job outlives the turn.
            if _resolve_attachments(executor, attachment_indices):
                return prompts.JOB_REFUSED.format(
                    why="attachments cannot go to a background job")
            return _jobs.launch(executor, agent_id, message)

        sub_executor = await AgentExecutor.create_for_agent(
            agent_id,
            executor.tool_registry,
            executor.stores,
            depth=depth + 1,
            # The chat's model pick follows the delegation: a sub-agent on
            # "default" runs on the same model the user chose for this chat
            # (depth > 0, so a pinned one keeps its own).
            model_override=executor.model_override,
            reasoning=executor.reasoning_choice,
            sandboxed=bool(getattr(executor, "sandboxed", False)),
        )
        # A wake delegating to another agent is still a wake: the sub-agent
        # must not be told its files reached anybody either.
        unattended = bool(getattr(executor, "unattended", False))
        sub_executor.unattended = unattended
        # So does a turn from outside (executor.external): an agent called
        # from a channel cannot change MyAgent either.
        sub_executor.external = bool(getattr(executor, "external", False))
        # The user's devices follow the delegation; the called agent's own
        # device_tools flag still decides whether it gets the tools.
        sub_executor.devices = list(getattr(executor, "devices", ()))
        forwarded = _resolve_attachments(executor, attachment_indices)
        # The event_sink streams the sub-agent's activity (tokens + tools)
        # into the parent's SSE stream WHILE it runs — the parent's tool loop
        # drains the queue concurrently (see executor._follow).
        response = await sub_executor.run(
            message,
            attachments=forwarded or None,
            event_sink=lambda ev: executor.push_sub_event(agent_id, ev),
        )
        # What the called agent changed is this turn's change too: an
        # unattended caller reports it (AutonomyService._report_changes).
        if getattr(executor, "restore_point", None) is None:
            executor.restore_point = getattr(sub_executor, "restore_point", None)

        # Hand the sub-agent's full trace to the parent so the whole flow is
        # persisted recursively (consumed by the parent's call_agent step).
        executor.record_sub_trace(
            response.trace or {
                "agent_id": agent_id,
                "iterations": response.iterations,
                "reply": response.reply,
                "steps": [],
            }
        )

        # The reply is all the calling model sees of this turn (the trace goes
        # to the UI, not to the prompt): name the files the sub-agent produced,
        # or the caller cannot attach them to a notification.
        produced = trace_resources(response.trace)
        if produced:
            return (response.reply or "") + produced_files_note(
                agent_id, produced, unattended)
        return response.reply
    except Exception as e:
        return f"ERROR: Failed to call agent '{agent_id}': {e}"


# ------------------------------------------------------------------ recall
# The other half of delegation. A sub-agent's reply is the only record of what
# it found, and it never survives into conversation[] (the scaffolding
# predicate drops every `tool` message, or the model would mimic the protocol
# next turn) — so the newest few are quoted verbatim in the system prompt
# (executor._build_findings_section) and the full text is served here on
# demand. Same split as the memory: memory.md injected whole, chunks read
# through memory_read.
#
# Budget lives HERE, under the registry's max_output: that cut appends only
# "... [truncated]", which a small model cannot tell from "that is all".
_RECALL_MAX_ENTRIES = 8
_RECALL_SNIPPET = 160
_RECALL_MAX_CHARS = 6000

# Every refusal opens with this and asks for a retry in the SAME turn: the
# lesson of manage_tasks' _NOT_SCHEDULED — given a bare "ERROR: ...", the
# model abandoned the call and told the user the thing was unavailable.
_NOT_RECALLED = "NOTHING RECALLED — "


def _recall_line(d: dict) -> str:
    """One index line: id | time | agent | question -> snippet."""
    reply = " ".join((d.get("reply") or "").split())
    if len(reply) > _RECALL_SNIPPET:
        reply = reply[:_RECALL_SNIPPET].rstrip() + "…"
    question = " ".join((d.get("message") or "").split())
    if len(question) > 60:
        question = question[:60].rstrip() + "…"
    ts = (d.get("ts") or "")[11:16]
    return f"{d.get('id')} | {ts} | {d.get('agent_id') or '?'} | {question} -> {reply}"


async def recall_delegation_handler(id: str = "", agent_id: str = "",
                                    executor=None, **kwargs) -> str:
    """List, or read in full, what agents reported earlier in this chat.

    No ``id`` -> index (newest first, capped and the cap declared). With
    ``id`` -> that delegation's full reply. The data comes from the session
    the turn was started with (executor.delegations): the CURRENT turn's own
    delegations are still in the model's own message list, so they are
    deliberately not here."""
    if executor is None:
        return "ERROR: No executor context available for recall"
    entries = list(executor.delegations or [])
    if not entries:
        return (_NOT_RECALLED + "no agent has been called earlier in this chat. "
                "The information was never obtained, so delegate it NOW with "
                "call_agent instead of telling the user it is unavailable.")

    id = (id or "").strip()
    if id:
        match = next((d for d in entries if d.get("id") == id), None)
        if match is None:
            return (_NOT_RECALLED + f"no delegation with id '{id}' in this chat. "
                    "Call recall_delegation with no arguments to see which ids "
                    "exist (they look like d1, d2, …).")
        reply = match.get("reply") or "(the agent returned an empty reply)"
        if len(reply) > _RECALL_MAX_CHARS:
            reply = (reply[:_RECALL_MAX_CHARS].rstrip()
                     + f"\n[cut here — {len(match['reply'])} chars in full]")
        return (f"{match.get('id')} | {(match.get('ts') or '')[:16].replace('T', ' ')} | "
                f"agent '{match.get('agent_id') or '?'}'\n"
                f"You asked: {match.get('message') or '(no message)'}\n\n{reply}")

    wanted = (agent_id or "").strip()
    if wanted:
        entries = [d for d in entries if d.get("agent_id") == wanted]
        if not entries:
            return (_NOT_RECALLED + f"agent '{wanted}' was not called earlier in "
                    "this chat. Call recall_delegation with no arguments to see "
                    "who was, or delegate to it NOW with call_agent.")
    shown = entries[-_RECALL_MAX_ENTRIES:]
    # A reached cap is DECLARED: "8" and "8 of 23" are opposite messages.
    head = (f"Replies from agents earlier in this chat ({len(shown)} of "
            f"{len(entries)}, newest first):")
    lines = [_recall_line(d) for d in reversed(shown)]
    return "\n".join([head] + lines
                     + ["Call recall_delegation with id=<id> for the full reply."])
