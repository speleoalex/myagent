"""The shape of a tool call: its name, arguments and dedup key; whether a
reply's text holds a call that did not parse; which calls of a reply were
already made this turn, and which may be made again.
"""
from __future__ import annotations

import json
import logging
import re

from app.engine import trace
from app.engine.turn.state import TurnState

log = logging.getLogger(__name__)

# The gate of Agent.lazy_tools: the one schema an agent with the flag on
# starts its turn with. Named here rather than looked up, because three
# separate rules key on it (it is exempt from max_tool_calls, its round is
# refunded, and it is injected without a grant).
ACTIVATE_TOOLS = "activate_tools"

#: How many times one turn asks the model again: for a call that did not
#: parse, and for a reply whose calls were all repeats.
MAX_MALFORMED_RETRIES = 2

# A reply that carries the shape of a tool call: a JSON-ish object mentioning
# the call keys or a fenced json block. Deliberately narrow — it only gates
# the "resend that call" retry, and prose must never match.
_CALL_SHAPE = re.compile(r'"name"\s*:|"arguments"\s*:|"parameters"\s*:|```json', re.I)


def tool_call_name(tc: dict) -> str:
    return ((tc.get("function") or {}).get("name") or "")


def parsed_args(tc: dict) -> dict | None:
    """A tool call's arguments, None when they are not a JSON object."""
    raw = tc["function"].get("arguments", "{}")
    if isinstance(raw, dict):
        return raw
    try:
        args = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return args if isinstance(args, dict) else None


def tool_call_args(tc: dict) -> dict:
    """A tool call's arguments as a dict — {} when they don't parse."""
    return parsed_args(tc) or {}


def tool_call_key(tc: dict) -> tuple[str, str]:
    """Normalize a tool call into a hashable (name, args) key for dedup."""
    name = tc["function"]["name"]
    raw = tc["function"].get("arguments", "{}")
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
        # For call_agent, dedup by (agent_id, message): the SAME agent may be
        # called again with a DIFFERENT message (multi-step orchestration), but
        # an identical repeat is still skipped (prevents model looping).
        if name == "call_agent" and isinstance(args, dict) and "agent_id" in args:
            return (name, json.dumps(
                {"agent_id": args["agent_id"], "message": args.get("message", "")},
                sort_keys=True,
            ))
        return (name, json.dumps(args, sort_keys=True))
    except (json.JSONDecodeError, TypeError):
        return (name, str(raw))


def answer_may_change(definition: dict | None, args: dict, result: str,
                      device_tool: bool) -> bool:
    """Whether running this call again could answer something else, so a
    repeat is run instead of dropped (until it gets the same answer twice,
    see ToolRound._run_calls). A failure: "busy, retry in 10 seconds" must not
    become the final answer. A device tool: the screen a minute later is a
    new question. A call its tool.json declares ``volatile``: ``true`` for the
    whole tool, or argument values (``{"action": ["status"]}``), because the
    printer that reads its status also prints, and a print must not repeat."""
    if device_tool or result.lstrip().startswith("ERROR"):
        return True
    volatile = (definition or {}).get("volatile")
    if isinstance(volatile, dict):
        return any(isinstance(values, list) and args.get(name) in values
                   for name, values in volatile.items())
    return volatile is True


def bare_answer(args: dict, result: str) -> str:
    """The result without the text of the call's own arguments, so the same
    "nothing found" for two different queries compares equal."""
    values = {v.strip() for v in args.values() if isinstance(v, str) and v.strip()}
    for value in sorted(values, key=len, reverse=True):
        result = result.replace(value, "")
    return result.strip()


def listed_ids(result: str) -> list[str]:
    """The ids a `read_with` tool's result lists: one result per line, the id
    before the first ` | ` (docs/TOOLS.md)."""
    ids = []
    for line in result.splitlines():
        rid, sep, _ = line.partition(" | ")
        if sep and rid.strip():
            ids.append(rid.strip())
    return ids


_ID_BOUNDARY = ("", "/", "#", ":")


def listed_id_in(args: dict, ids) -> tuple[str, str] | None:
    """``(value, id)`` for the first string argument that is a listed id or a
    piece of one between its separators (`z14`, `library-speleo` and
    `p/library-speleo/guide.pdf` are all pieces of
    `p/library-speleo/guide.pdf#5`), or None."""
    for value in args.values():
        if not isinstance(value, str) or len(value.strip()) < 3:
            continue
        piece = value.strip()
        for rid in ids:
            at = rid.find(piece)
            while at >= 0:
                end = at + len(piece)
                if rid[at - 1:at] in _ID_BOUNDARY and rid[end:end + 1] in _ID_BOUNDARY:
                    return piece, rid
                at = rid.find(piece, at + 1)
    return None


def looks_like_tool_call(content: str, tool_defs: list[dict]) -> bool:
    """True when the model clearly ATTEMPTED a tool call that failed to parse:
    the text has the call shape and names one of this agent's tools."""
    text = (content or "").strip()
    if "{" not in text or not _CALL_SHAPE.search(text):
        return False
    return any(d["id"] in text for d in tool_defs)


def drop_repeats(turn: TurnState, tool_calls: list[dict],
                 content: str) -> tuple[list[dict] | None, bool]:
    """The calls left once those repeated within the reply, or already run
    this turn, are dropped; and whether to tell the model none is left."""
    seen = set()
    unique = []
    for tc in tool_calls:
        key = tool_call_key(tc)
        repeat = key in turn.executed_calls
        if repeat and turn.recallable.get(key):
            # Its result was demoted to a stub that said "call it
            # again": honour that once. Without this the model obeys
            # our own instruction and the call vanishes.
            turn.recallable.pop(key, None)
            turn.pinned.add(key)
            repeat = False
            trace.log(f"  RECALL allowed: {key[0]}({key[1][:80]})")
        if key in seen or repeat:
            trace.log(f"  DEDUP skipped: {key[0]}({key[1][:80]})")
            continue
        seen.add(key)
        unique.append(tc)
    if len(unique) < len(tool_calls):
        log.info("Filtered tool calls: %d -> %d", len(tool_calls), len(unique))
    if not unique and not content.strip():
        # EVERY call was a repeat and the model said nothing else.
        # Falling through leaves an assistant turn with content None
        # and breaks out mute, which then trips the forced synthesis
        # — a turn that ends in an apology because we swallowed its
        # calls without a word. Say so instead, once, in the shape
        # the malformed-call retry already uses.
        if turn.dedup_nudges < MAX_MALFORMED_RETRIES:
            turn.dedup_nudges += 1
            trace.log("  ALL CALLS DEDUPED -> nudging for an answer")
            return None, True
    return unique or None, False
