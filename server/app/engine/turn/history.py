"""The conversation history a turn reads and gives back.

How much of it fits (``newest_turns``), which entries are dialogue and which
are tool-call plumbing (``is_scaffolding_message``, ``clean_conversation``),
and the turns another agent answered (``split_history``).
"""
from __future__ import annotations

from app.engine import prompts
from app.models import ChatMessage

# Cap (chars) on the quoted transcript of history turns another agent answered
# (see split_history). Generous on purpose: the user's rule is that the agent
# sees the whole conversation, and this is the channel those turns travel on.
_FOREIGN_CONTEXT_MAX = 6000


def newest_turns(messages: list[dict], budget: int, estimate) -> list[dict]:
    """The most recent whole turns of ``messages`` that fit in ``budget``
    tokens, oldest first. A turn starts at a user message. The newest turn
    always enters, every message of it cut by the same factor when it alone is
    over budget, with the cut declared: a chat whose last exchange vanished
    would answer a follow-up blind. ``estimate(text)`` returns tokens.

    The single rule for "how much history fits": the prompt build and
    autonomy.task_history both use it."""
    turns: list[list[dict]] = []
    for m in messages:
        if m.get("role") == "user" or not turns:
            turns.append([])
        turns[-1].append(m)
    kept: list[dict] = []
    used = 0
    for turn in reversed(turns):
        cost = sum(estimate(m.get("content") or "") for m in turn)
        if used + cost <= budget:
            kept[:0] = turn
            used += cost
            continue
        if not kept:
            scale = max(budget, 1) / cost
            kept = [{**m, "content": cut_text(m.get("content") or "", scale)} for m in turn]
        break
    return kept


def cut_text(text: str, scale: float) -> str:
    """The first ``scale`` of ``text``, the cut declared."""
    keep = int(len(text) * scale)
    return text if keep >= len(text) else text[:keep].rstrip() + " … [cut]"


def flatten_content(content):
    """Collapse a multimodal content list to a plain string. Text parts are
    kept; images become a '[image]' marker so base64 blobs are never carried
    into conversation history (avoids resending them every turn)."""
    if not isinstance(content, list):
        return content
    parts = []
    for p in content:
        if not isinstance(p, dict):
            continue
        if p.get("type") == "text":
            parts.append(p.get("text", ""))
        elif p.get("type") == "image_url":
            parts.append("[image]")
    return "\n".join(x for x in parts if x)


def is_scaffolding_message(role: str, content, tool_calls=None) -> bool:
    """True when a conversation entry is tool-call plumbing rather than a
    turn of the dialogue: the tool results we hand back as a user turn, the
    '(used tool: ...)' assistant marker, native tool_calls/tool messages.

    Two callers must agree on this: history injection (below, which drops
    them so the model doesn't mimic the format in later turns) and the
    session rewind endpoint (which counts real user turns to cut the stored
    history at the right place).

    Every literal comes from app.engine.prompts, the same module the writer
    side uses — a marker reworded here but not there (or vice versa) fails
    silently: the plumbing leaks into the next turn's history and rewind cuts
    in the wrong place, with nothing raised anywhere."""
    text = flatten_content(content) or ""
    if role == "user":
        return (
            text.startswith((prompts.TOOL_RESULTS_PREFIX, prompts.MALFORMED_PREFIX))
            or any(s in text for s in prompts.LEGACY_USER_SUBSTRINGS)
        )
    if role == "assistant":
        return (bool(tool_calls)
                or text.startswith(prompts.ASSISTANT_MARKER_PREFIXES
                                   + prompts.LEGACY_ASSISTANT_PREFIXES))
    return role == "tool"


def clean_conversation(conversation: list[ChatMessage], max_messages: int = 10) -> list[dict]:
    """Remove internal tool-call artifacts from conversation history.
    Keeps only clean user/assistant exchanges so the LLM doesn't
    mimic the '[Called tool ...]' format in follow-up turns.
    Also limits to last max_messages to avoid context overflow."""
    cleaned = []
    for msg in conversation:
        content = flatten_content(msg.content) or ""
        if is_scaffolding_message(msg.role, content, msg.tool_calls):
            continue
        data = msg.model_dump(exclude_none=True)
        data["content"] = content  # store flattened (string) content
        cleaned.append(data)
    # Sliding window: keep only the last N messages
    if len(cleaned) > max_messages:
        cleaned = cleaned[-max_messages:]
    return cleaned


def split_history(history: list[dict]) -> tuple[list[dict], str | None]:
    """Divide the cleaned history into (messages to send, foreign transcript).

    Entries flagged ``foreign`` (ChatMessage.foreign, set by the chat
    router in Auto mode on turns another agent answered) leave the
    message list and come back as a ``role: content`` transcript for
    prompts.SECTION_FOREIGN_HISTORY. The flag is POPPED from every entry
    here — it must reach neither the LLM payload nor the stored
    conversation. Transcript capped at _FOREIGN_CONTEXT_MAX chars, tail
    kept (a follow-up refers to the latest thing said), cut declared."""
    own: list[dict] = []
    quoted: list[str] = []
    for m in history:
        if m.pop("foreign", None):
            quoted.append(f"{m.get('role')}: {m.get('content') or ''}")
        else:
            own.append(m)
    if not quoted:
        return own, None
    transcript = "\n".join(quoted)
    if len(transcript) > _FOREIGN_CONTEXT_MAX:
        transcript = "[oldest turns omitted]\n" + transcript[-_FOREIGN_CONTEXT_MAX:]
    return own, transcript
