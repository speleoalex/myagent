"""Forget one subject of an agent's memory, everywhere it reached.

A subject is more than its line in memory.md. The chunks keep every superseded
version of it, the sessions keep the summaries and the talk itself, the run
log and the tasks may name it. And a session that still holds it in
``conversation[]`` hands it back to the compactor at its next turn: the
subject is learned again.

Two calls over the same scan: ``preview`` writes nothing, ``forget`` removes
what the caller chose. What is tied to the subject by construction comes back
``certain``; what only names it is a candidate with an excerpt, for a human to
decide. A transcript is never edited word by word, because replacing a term
leaves its synonyms and everything said around it: a session is deleted,
cleared of what the model reads, or left.

Out of reach on purpose: the debug logs and the files an agent wrote on disk.
"""
from __future__ import annotations

import asyncio
import re
import unicodedata

from app.engine.memory_compactor import cancel_compaction
from app.storage.memory import topic_key

# Characters shown on each side of the term in an excerpt.
_EXCERPT = 80
# A shorter term matches inside unrelated words.
_MIN_TERM = 3
_MARKS = re.compile(r"[̀-ͯ]")


def _fold(text: str) -> str:
    """Text as the search compares it: no accents, no case. A regex over the
    Latin marks instead of topic_key's per-character test, because this runs
    over whole sessions."""
    return _MARKS.sub("", unicodedata.normalize("NFKD", text)).casefold()


def search_terms(topic: str, terms: list[str] | None) -> list[str]:
    """What the scan looks for: the caller's terms, else the words of the
    title."""
    given = [_fold(term).strip() for term in terms or []]
    return [term for term in (given or topic_key(topic).split())
            if len(term) >= _MIN_TERM]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _excerpt(value, terms: list[str]) -> str:
    """The first place a term shows up in any string of ``value``, with the
    text around it; "" when none does (and with no terms to look for)."""
    for text in _strings(value) if terms else ():
        folded = _fold(text)
        at = min((i for i in (folded.find(term) for term in terms) if i >= 0),
                 default=-1)
        if at < 0:
            continue
        # Folding rarely changes the length; when it does the positions no
        # longer match the original, and the folded text is shown instead.
        shown = text if len(text) == len(folded) else folded
        start, end = max(0, at - _EXCERPT), at + _EXCERPT
        return (("…" if start else "") + " ".join(shown[start:end].split())
                + ("…" if end < len(shown) else ""))
    return ""


def _sessions(state, agent_id: str):
    """(kind, session) for every stored session the agent took part in.
    Blocking: run in a thread."""
    web, named = state.sessions, state.named_sessions
    # get_current() would create the file: a preview writes nothing.
    found = [("web", web.get_current())] if web.current_file.exists() else []
    found += [("web", web.get(row["id"])) for row in web.list_history()]
    found += [("channel", named.get(sid)) for sid in named.ids()]
    for kind, session in found:
        if session and (session.get("agent_id") == agent_id or any(
                m.get("agent_id") == agent_id for m in session.get("messages", []))):
            yield kind, session


def _context(session: dict) -> list[dict]:
    return (session.get("memory") or {}).get("context") or []


def _scan(state, agent_id: str, topic: str, terms: list[str]) -> dict:
    """Everything that holds the subject. Blocking: run in a thread."""
    memory = state.memory
    aliases = memory.aliases(agent_id)
    key = memory.subject_key(agent_id, topic, aliases)

    def same_subject(name: str) -> bool:
        return bool(name) and memory.subject_key(agent_id, name, aliases) == key

    topics = memory.topic_list(agent_id)
    entry = next((e for e in topics if same_subject(e["topic"])), None)
    chunks = {chunk_id: (meta, body)
              for chunk_id, meta, body in memory.iter_chunks(agent_id)}
    certain = set(entry["chunks"]) if entry else set()

    sessions = []
    for kind, session in _sessions(state, agent_id):
        context = _context(session)
        # A summary the compactor filed under this subject: its chunk belongs
        # to it, whatever the chunk itself says. Only chunks of THIS agent: a
        # chat that changed agent holds the nodes of both.
        certain.update(c.get("node") for c in context
                       if same_subject(c.get("topic", "")) and c.get("node") in chunks)
        sessions.append({
            "id": session.get("id", ""), "kind": kind,
            "title": session.get("title", ""), "source": session.get("source") or "",
            "updated_at": session.get("updated_at", ""),
            "excerpt": _excerpt(
                [session.get("title"), session.get("messages"), context], terms),
            # Still in what the model reads: the next compaction files it again.
            "relearn": bool(_excerpt(session.get("conversation"), terms)),
            "nodes": [(c.get("node"), c.get("topic", "")) for c in context],
        })
    for row in sessions:
        row["context"] = sum(1 for node, name in row["nodes"]
                             if node in certain or same_subject(name))

    found_chunks = []
    for chunk_id, (meta, body) in chunks.items():
        excerpt = _excerpt([body, meta.get("keywords", "")], terms)
        if chunk_id in certain or excerpt:
            found_chunks.append({
                "id": chunk_id, "kind": meta.get("kind", "conversation"),
                "date": meta.get("date", ""), "certain": chunk_id in certain,
                "excerpt": excerpt or " ".join(body.split())[:2 * _EXCERPT]})
    # An index line whose chunk file is gone: the line is all that is left.
    found_chunks += [{"id": chunk_id, "kind": "index", "date": "", "certain": False,
                      "excerpt": text}
                     for chunk_id, text in memory.index_lines(agent_id)
                     if chunk_id not in chunks and _excerpt(text, terms)]

    runs = [{"started": run.get("started", ""), "result": run.get("result", ""),
             "excerpt": excerpt}
            for run in state.autonomy.runs(agent_id)
            if (excerpt := _excerpt([run.get("reply"), run.get("error")], terms))]
    tasks = [{"id": task["id"], "enabled": task.get("enabled", True), "excerpt": excerpt}
             for task in state.tasks.list_all(agent_id)
             if (excerpt := _excerpt([task.get("prompt"), task.get("last_reply")], terms))]
    return {
        "topic": entry["topic"] if entry else topic,
        "known": entry is not None, "listed": bool(entry and entry["listed"]),
        "terms": terms, "chunks": found_chunks, "sessions": sessions,
        "runs": runs, "tasks": tasks,
        # Other subjects whose own line names the terms. Their text is never
        # rewritten: each is forgotten as a subject of its own, or kept.
        "topics": [{"topic": e["topic"], "excerpt": excerpt} for e in topics
                   if e is not entry and (excerpt := _excerpt(e["text"], terms))],
    }


def _busy(state, kind: str, session_id: str) -> bool:
    """A turn is running on the session: writing it now would race the turn."""
    if kind == "web":
        return state.live.is_active(session_id)
    return state.named_sessions.lock(session_id).locked()


async def preview(state, agent_id: str, topic: str, terms: list[str] | None) -> dict:
    """What forgetting ``topic`` would touch. Writes nothing."""
    found = await asyncio.to_thread(_scan, state, agent_id, topic,
                                    search_terms(topic, terms))
    found["sessions"] = [row for row in found["sessions"]
                         if row["excerpt"] or row["relearn"] or row["context"]]
    for row in found["sessions"]:
        del row["nodes"]
        row["busy"] = _busy(state, row["kind"], row["id"])
    return found


def _rewrite(state, kind: str, session_id: str, action: str, chunk_ids: set[str],
             same_subject) -> int | None:
    """Apply one session's share of the forgetting; returns the summaries
    dropped from its context, None when the session is gone. Blocking: run in
    a thread (for a channel session, under its lock)."""
    web, named = state.sessions, state.named_sessions
    if kind == "channel" and not named.exists(session_id):
        return None
    session = named.get(session_id) if kind == "channel" else web.get(session_id)
    if not session:
        return None
    if action == "delete":
        if kind == "channel":
            named.delete(session_id)
        elif web.is_current(session_id):
            web.discard_current()
        else:
            web.delete(session_id)
        return 0
    memory = session.setdefault("memory", {})
    context = memory.get("context") or []
    if action == "clear":
        # What the model reads goes, the transcript stays. Every user turn in
        # the log is now "archived", which is what the rewind endpoint counts
        # from (routers/sessions.py).
        session["conversation"] = []
        kept = []
        memory["archived_user_turns"] = sum(
            1 for m in session.get("messages", []) if m.get("role") == "user")
    else:
        kept = [c for c in context
                if c.get("node") not in chunk_ids and not same_subject(c.get("topic", ""))]
        if len(kept) == len(context):
            return 0
    memory["context"] = kept
    # touch=False: this is housekeeping, and the history sorts on updated_at.
    if kind == "channel":
        named.save(session_id, session, touch=False)
    else:
        web.persist(session, touch=False)
    return len(context) - len(kept)


async def forget(state, agent_id: str, topic: str, *, terms: list[str] | None,
                 chunks: list[str], sessions: dict[str, str], runs: list[str],
                 tasks: list[str]) -> dict:
    """Remove ``topic`` and what the caller picked from the preview. Returns
    what went and what was skipped."""
    memory = state.memory
    terms = search_terms(topic, terms)
    aliases = memory.aliases(agent_id)
    key = memory.subject_key(agent_id, topic, aliases)

    def same_subject(name: str) -> bool:
        return bool(name) and memory.subject_key(agent_id, name, aliases) == key

    # Read before the memory changes: the scan is what says which sessions the
    # agent took part in and which summaries are tied to the subject.
    found = await asyncio.to_thread(_scan, state, agent_id, topic, terms)
    async with memory.lock(agent_id):
        report = memory.forget_topic(agent_id, topic, chunks)
    report.update(topic=topic, context_entries=0, deleted=[], cleared=[], skipped=[])

    known = {row["id"]: row for row in found["sessions"]}
    report["skipped"] += [{"id": sid, "reason": "missing"}
                          for sid in sessions if sid not in known]
    chunk_ids = set(chunks)
    for session_id, row in known.items():
        action = sessions.get(session_id, "")
        if not action and not any(node in chunk_ids or same_subject(name)
                                  for node, name in row["nodes"]):
            continue
        if _busy(state, row["kind"], session_id):
            report["skipped"].append({"id": session_id, "reason": "busy"})
            continue
        # A summary being written now would file the subject again after this.
        cancel_compaction(session_id)
        args = (state, row["kind"], session_id, action, chunk_ids, same_subject)
        if row["kind"] == "channel":
            async with state.named_sessions.lock(session_id):
                dropped = await asyncio.to_thread(_rewrite, *args)
        else:
            dropped = await asyncio.to_thread(_rewrite, *args)
        if dropped is None:
            report["skipped"].append({"id": session_id, "reason": "missing"})
            continue
        report["context_entries"] += dropped
        if action:
            report["deleted" if action == "delete" else "cleared"].append(session_id)

    report["runs"] = state.autonomy.forget_runs(agent_id, runs)
    report["tasks"] = 0
    for task_id in tasks:
        task = state.tasks.get(task_id)
        # Only this agent's own scheduled tasks: a background job belongs to
        # the job runner.
        if task and task.get("agent_id") == agent_id and not task.get("job"):
            report["tasks"] += 1 if state.tasks.delete(task_id) else 0
    # The profile is a human's prose and is never edited: say when it still
    # names the subject, so the human can.
    report["in_prompt"] = bool(_excerpt(memory.get_memory_md(agent_id), terms))
    return report
