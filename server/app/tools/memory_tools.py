"""Internal tool handlers for the per-agent long-term memory (pattern: call_agent).

The store is reached through ``executor.stores.memory`` and the agent through
``executor.agent`` — the registry passes ``executor=self`` on dispatch, so no
partials are needed at registration time.

Access rule (hard exclusion): an agent with ``memory_enabled == False`` gets a
refusal even if the tools are attached to it — the flag is the single switch
for the whole memory subsystem. Memory is strictly per-agent: each handler
only ever touches the calling agent's own files.

Output is deliberately small and plain-text: these results are read back by
small local models.
"""
from __future__ import annotations

import logging

from app.engine import privacy
from app.tools.conversation_tools import count_mentions

log = logging.getLogger(__name__)

MAX_RESULTS = 5
READ_MAX_CHARS = 4000


def _gate(executor):
    """Common guard. Returns (memory, agent_id, error_string_or_None)."""
    if executor is None:
        return None, "", "ERROR: No executor context available for memory tools"
    agent = getattr(executor, "agent", None)
    memory = getattr(getattr(executor, "stores", None), "memory", None)
    if memory is None:
        return None, "", "ERROR: memory storage is not available"
    if agent is None or not getattr(agent, "memory_enabled", False):
        return None, "", "ERROR: memory is disabled for this agent"
    return memory, agent.id, None


def _fmt_line(r: dict) -> str:
    summary = " ".join((r.get("summary") or "").split())
    if len(summary) > 140:
        summary = summary[:140].rstrip() + "…"
    kind = "note | " if r.get("kind") == "note" else ""
    return f"{r.get('id')} | {(r.get('date') or '')[:10]} | {kind}{summary}"


async def memory_search_handler(query: str = "", deep: bool = False,
                                executor=None, _sessions=None, _named=None,
                                _state=None, **kwargs) -> str:
    """Keyword search over the memory chunks (notes rank first), then a pointer
    to the earlier chats that mention the query. ``deep`` is accepted and
    ignored — kept so cached prompts of older sessions don't break.

    The pointer exists because memory holds only what was compacted: a short
    chat never is, so a shopping list written yesterday was in no chunk and a
    4B model searching memory concluded it did not exist (Orin, 2026-12-04).
    It is a count and a call, not the chats themselves: reading them is
    recall_conversation's job, sized to the turn's room."""
    memory, agent_id, err = _gate(executor)
    if err:
        return err
    query = (query or "").strip()
    if not query:
        return "ERROR: 'query' is required"
    results = memory.search(agent_id, query, max_results=MAX_RESULTS)
    chats = await count_mentions(query, _sessions, _named, _state)
    in_chats = (f"{chats} earlier {'chat mentions' if chats == 1 else 'chats mention'} it: "
                f"call recall_conversation with query '{query}'.") if chats else ""
    if not results and in_chats:
        return f"No match in memory.\n{in_chats}"
    if not results:
        recent = memory.list_recent(agent_id, MAX_RESULTS)
        if not recent:
            return "Memory is empty."
        # No keyword match ≠ empty memory. Vague queries ("what do you
        # remember?") never match keywords: hand the model the most recent
        # entries so it has something true to report.
        lines = [f"No match for that query. Most recent memories:"]
        lines += [_fmt_line(r) for r in recent]
        lines.append("Use memory_read with an id to see the details.")
        return "\n".join(lines)
    lines = [_fmt_line(r) for r in results]
    lines.append("Use memory_read with an id to see the details.")
    if in_chats:
        lines.append(in_chats)
    return "\n".join(lines)


async def memory_read_handler(node_id: str = "", executor=None, **kwargs) -> str:
    """Read one memory item: a topic by its title (the prompt lists only the
    titles), or a chunk by id — a note returns its full text, a conversation
    chunk its summary plus the session holding the transcript."""
    memory, agent_id, err = _gate(executor)
    if err:
        return err
    node_id = (node_id or "").strip()
    data = memory.read_chunk(agent_id, node_id) if node_id else None
    if data is None:
        text = memory.topic_text(agent_id, node_id) if node_id else None
        if text is not None:
            return f"[{node_id}]\n{text}"
        # Orin, 2026-12-04: asked to show a file, the 4B passed its name here
        # (memory tools were the ones already switched on) and, told only
        # "no such id", went on searching memory instead of opening the file.
        return f"ERROR: no memory topic or id '{node_id}'. To read a file use file_read."
    meta, body = data["meta"], data["body"]
    if len(body) > READ_MAX_CHARS:
        body = body[:READ_MAX_CHARS].rstrip() + "\n[truncated]"
    date = meta.get("date", "")
    if meta.get("kind") == "note":
        return f"[note {node_id} — {date}]\n{body}"
    lines = [f"[conversation summary {node_id} — {date}"
             f" — session {meta.get('session') or '?'}]", body]
    if meta.get("session"):
        lines.append(f"Full transcript: session '{meta['session']}' in the "
                     "sessions store.")
    return "\n".join(lines)


async def memory_note_handler(content: str = "", keywords=None, topic: str = "",
                              executor=None, **kwargs) -> str:
    """Store an explicit fact in long-term memory. It lands in the '## Topics'
    store of memory.md — visible to every future session without any tool call,
    and one entry per SUBJECT: the same topic again replaces the previous fact
    instead of queueing behind it, which is what keeps a changed fact from
    looking current. Omit `topic` and the server derives a label from the
    text, which never replaces another entry (see MemoryStore.add_topic)."""
    memory, agent_id, err = _gate(executor)
    if err:
        return err
    if privacy.temporary():
        # Offered in a temporary chat too, to refuse here. Measured on the 4B
        # (2026-12-19): without the tool, "save it in your memory" became a
        # file_write in 3 runs of 3, a file that outlives the chat; with it,
        # no file in 8 runs. A system-prompt note on top made the replies
        # worse ("saved" in 3 runs of 4), so there is none.
        return "NOT saved: temporary chat, memory is off. Tell the user this will be forgotten. Do not save it anywhere else."
    if not (content or "").strip():
        return "ERROR: 'content' is required"
    if isinstance(keywords, str):
        keywords = [k.strip() for k in keywords.split(",") if k.strip()]
    elif not isinstance(keywords, (list, tuple)):
        keywords = []
    named = (topic or "").strip() or None
    async with memory.lock(agent_id):
        chunk_id, filed, similar = memory.add_note(agent_id, content,
                                                   list(keywords), topic=named)
    out = f"Saved as {chunk_id} under topic '{filed}'."
    if similar:
        # The store only merges a clear match; a near one is the model's call,
        # and the model is already here — no extra request to ask it.
        listed = ", ".join(f"'{t}'" for t in similar)
        out += (f" It is a NEW topic. Similar existing topics: {listed}. If this "
                "fact is about one of them, call memory_note again with that "
                "exact topic so it replaces the old entry.")
    return out
