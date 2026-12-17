"""Per-agent long-term memory: one hand-editable memory.md plus flat Markdown chunks.

Layout (one directory per agent under ``config.MEMORY_DIR``):

    <memory>/<agent_id>/
    ├── memory.md                    # injected whole into the prompt (small!)
    └── chunks/
        └── 260730143012.md          # one archived item (summary or note)

``memory.md`` is split by load-bearing markers:

    # Memory — <agent_id>
    ## Profile        <- user prose, never touched
    ## Topics         <- one line per subject (cap TOPICS_CAP), see add_topic
    ## Notes          <- legacy index lines, no longer written
    ## Recent         <- legacy index lines, no longer written

A topic evicted by the cap disappears from memory.md only: its chunk files
stay on disk and remain reachable through ``search``. The legacy index lines
look like ``- 260730143012 — one-line summary``; files written before the
topic store still hold them, and ``forget_topic`` is the only code that edits
them.

A chunk file is frontmatter + body. The body is ONLY the summary (or the full
note text): full transcripts already live in the sessions store, the single
ground truth — memory never duplicates them.

This module is STORAGE ONLY — no LLM calls (summaries are produced by
:mod:`app.engine.memory_compactor`) — so it is fully testable on a temp dir.

Concurrency contract: MUTATING calls (``write_chunk``, ``add_topic``,
``add_note``, ``forget_topic``) must run while holding ``lock(agent_id)`` and
only do file I/O (never LLM work: milliseconds, not minutes). Pure reads are
safe lock-free:
writes are atomic replaces, so readers see the old or the new file, never a
torn one.

Crash safety: a chunk file is always written BEFORE its topic line. A chunk
whose line was never written is still found by ``search`` (which scans the
files), and the compactor's idempotent retry — keyed on the content ``hash``
in the frontmatter — files it without re-paying the LLM.

Legacy: the previous tree store (``tree.json`` + ``chunks/c-*.json``) is
simply ignored — all globs here are ``*.md``.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import unicodedata
from pathlib import Path

from app import config
from app.storage.sessions import now_iso

log = logging.getLogger(__name__)

# Section markers the code owns inside memory.md (exact stripped lines).
TOPICS_HEADER = "## Topics"
NOTES_HEADER = "## Notes"
RECENT_HEADER = "## Recent"
# One entry per SUBJECT, not per event, so the cap can be higher without the
# prompt growing the way Notes did: an entry is superseded, not appended.
TOPICS_CAP = 25
# Defensive cap on what get_memory_md hands to the prompt builder.
MD_MAX_CHARS = 4000
# One line of the legacy ## Notes / ## Recent indexes: "- <id> — <summary>".
# Chunk ids are local timestamps. TWO widths are legal, on purpose: ids written
# before 2026-08-10 are YYMMDDHHMMSS (12 digits), new ones are YYYYMMDDHHMMSS
# (14) because "260810190008" is unreadable in an index line a human is meant to
# skim. Both must keep resolving — the old ids are already written into every
# existing memory.md and into chunk filenames on disk, and nothing rewrites them.
_INDEX_LINE = re.compile(r"^- ((?:\d{14}|\d{12})(?:-\d+)?) — (.*)$")
# One topic line: "- <topic> — <summary> (verified: YYYY-MM-DD)". The date is
# what the model needs and the timestamp never was: "when I was told" lives in
# the chunk, "how much I trust it" has to travel with the sentence.
_TOPIC_LINE = re.compile(r"^- (?P<topic>[^—]{1,60}?) — (?P<text>.+?)"
                         r"(?:\s*\(verified: (?P<date>\d{4}-\d{2}-\d{2})\))?\s*$")
_TOPIC_STOP = {"the", "and", "for", "with", "che", "con", "per", "del", "della",
               "dei", "degli", "una", "uno", "gli", "sono", "come", "anche",
               "questo", "questa", "loro", "suo", "sua", "dal", "dallo",
               # Short ones only matter to topic_key: topic_slug skips words
               # under four letters anyway.
               "a", "e", "i", "o", "il", "lo", "la", "le", "un", "di", "da",
               "in", "su", "al", "ai", "nel", "sul", "of", "to", "an", "on",
               "at", "or"}


def topic_key(topic: str) -> str:
    """The identity of a subject: two topics with the same key ARE the same
    subject, and add_topic compares keys, never the written form.

    Without it supersession hung on the exact spelling: `server/backup` once
    and `Backup server` the next time left the stale fact in the prompt next to
    the new one. So: accents stripped (combining marks only — non-Latin
    letters survive), case folded, any punctuation is a separator, function
    words dropped, and the words SORTED, which makes `backup del server` and
    `server/backup` one subject. The line in memory.md keeps the form it was
    first written in; the key is never shown."""
    flat = "".join(c for c in unicodedata.normalize("NFKD", topic or "")
                   if not unicodedata.combining(c)).casefold()
    words = re.findall(r"[^\W_]+", flat)
    # A topic made only of function words still needs a key of its own.
    content = [w for w in words if w not in _TOPIC_STOP] or words
    return " ".join(sorted(set(content)))


def topic_slug(text: str, fallback: str = "generale") -> str:
    """Best-effort subject for a sentence: its first two content words, joined.

    Deliberately NOT a taxonomy and deliberately model-free — this is the
    fallback for a summary nobody labelled, so it is a LABEL and never an
    identity: summaries open alike ("L'utente ha chiesto…" → `utente/chiesto`
    for the NAS backup and the shopping list alike), and letting this slug
    supersede would drop an unrelated fact from the prompt. Callers pass it to
    add_topic with ``replace=False``. Supersession is for subjects somebody
    NAMED (memory_note's `topic` argument)."""
    words = [w for w in re.findall(r"[0-9A-Za-zÀ-ÿ]{4,}", (text or "").lower())
             if w not in _TOPIC_STOP]
    if not words:
        return fallback
    # A subject is a LABEL, not the sentence: an unbroken 400-char token would
    # otherwise become the entry's title (and the largest thing in the prompt).
    return "/".join(w[:16] for w in words[:2])[:40]
def _clean_topic(topic: str) -> str:
    """A topic as it may stand in a line. An em dash is the line's own
    separator: inside the topic it would split the entry in the wrong place on
    the next read."""
    return " ".join((topic or "").replace("—", "-").split())[:60] or "generale"


def _topic_entries(lines: list[str], section: str | None = None) -> list[re.Match]:
    """The topic lines of memory.md's ``## Topics`` section, in file order
    (newest first). Lines elsewhere are never topics, whatever they look like:
    a ``## Notes`` index line matches the topic shape too. ``section`` is the
    header the lines already sit under, for a caller that split them out."""
    found = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            section = stripped
        elif section == TOPICS_HEADER and (m := _TOPIC_LINE.match(stripped)):
            found.append(m)
    return found


def _overlap(key_a: str, key_b: str) -> float:
    """Share of words two topic keys have in common (Jaccard)."""
    a, b = set(key_a.split()), set(key_b.split())
    return len(a & b) / len(a | b) if a and b else 0.0


# Above this overlap a new topic is taken for an existing one — strictly above
# half, so the overlap must be a majority: `backup server nas` → `server/backup`
# (2/3) yes, `backup` → `server/backup` (1/2) no, only suggested.
_SAME_SUBJECT = 0.5
_MAX_SUGGESTIONS = 3


_VALID_CHUNK_ID = re.compile(r"^(?:\d{14}|\d{12})(-\d+)?$")


def _chunk_sort_key(stem: str) -> tuple[str, int]:
    """Recency key for a chunk id, across both id widths.

    Filenames are NOT lexicographically comparable once the widths mix: a new
    "20260810..." sorts BEFORE a legacy "260810...", which would make every new
    chunk look like the oldest one in iter_chunks. Normalize the legacy form to
    four-digit years (the store was created in the 2020s, so the century is not
    in doubt) and compare the collision suffix as a NUMBER — otherwise "-10"
    sorts before "-2".
    """
    base, _, suffix = stem.partition("-")
    if len(base) == 12:
        base = "20" + base
    try:
        n = int(suffix or 0)
    except ValueError:
        n = 0
    return (base, n)
_HTML_COMMENT = re.compile(r"<!--.*?-->\s*", re.DOTALL)
_MAX_KEYWORDS = 12
_LINE_SUMMARY_CHARS = 120


def _template(agent_id: str) -> str:
    return (
        f"# Memory — {agent_id}\n\n"
        "## Profile\n\n"
        "<!-- Durable facts about the user and standing instructions, edited by\n"
        "hand. This whole file is injected into the agent's prompt every turn:\n"
        "keep it short. HTML comments like this one are stripped on injection. -->\n\n"
        f"{TOPICS_HEADER}\n\n"
        "<!-- One entry per subject: \"- <argomento> — <sintesi> (verified: YYYY-MM-DD)\".\n"
        "A new fact on the same subject REPLACES the entry; the old sentence stays\n"
        "in its chunk and is still reachable with memory_search. \"verified\" is the\n"
        "date somebody last confirmed it, which is what matters when reading it.\n"
        "Case, accents, punctuation and word order do not make a new subject; other\n"
        "names for one go in aliases.json next to this file:\n"
        "{\"backup notturno\": \"server/backup\"}. -->\n\n"
        f"{NOTES_HEADER}\n\n"
        f"{RECENT_HEADER}\n"
    )


def _line_summary(text: str) -> str:
    """First sentence of a summary/note, flattened to one short index line."""
    flat = " ".join((text or "").split())
    for sep in (". ", "! ", "? "):
        idx = flat.find(sep)
        if 0 < idx < _LINE_SUMMARY_CHARS:
            return flat[: idx + 1]
    if len(flat) > _LINE_SUMMARY_CHARS:
        flat = flat[:_LINE_SUMMARY_CHARS].rstrip() + "…"
    return flat


def _parse_front(text: str) -> tuple[dict, str]:
    """Hand-rolled frontmatter: '---' + 'key: value' lines + '---' + body.
    No YAML lib on purpose (requirements stay small)."""
    if not text.startswith("---"):
        return {}, text.strip()
    lines = text.split("\n")
    meta: dict[str, str] = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return meta, "\n".join(lines[i + 1:]).strip()
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return {}, text.strip()  # unterminated frontmatter: treat all as body


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class MemoryStore:
    def __init__(self, base_dir: Path):
        self.base = Path(base_dir)
        # One asyncio.Lock per agent (same pattern as NamedSessionStore._locks):
        # serializes memory writes for the SAME agent without blocking others.
        self._locks: dict[str, asyncio.Lock] = {}
        # memory.md prompt-view cache keyed by agent_id, invalidated by mtime.
        self._md_cache: dict[str, tuple[float, str]] = {}

    # ------------------------------------------------------------------ paths
    def _agent_dir(self, agent_id: str) -> Path:
        return self.base / agent_id

    def _md_path(self, agent_id: str) -> Path:
        return self._agent_dir(agent_id) / "memory.md"

    def _aliases_path(self, agent_id: str) -> Path:
        return self._agent_dir(agent_id) / "aliases.json"

    def _chunks_dir(self, agent_id: str) -> Path:
        return self._agent_dir(agent_id) / "chunks"

    def _chunk_path(self, agent_id: str, chunk_id: str) -> Path:
        return self._chunks_dir(agent_id) / f"{chunk_id}.md"

    # ------------------------------------------------------------------ locks
    def lock(self, agent_id: str) -> asyncio.Lock:
        lk = self._locks.get(agent_id)
        if lk is None:
            lk = asyncio.Lock()
            self._locks[agent_id] = lk
        return lk

    # ------------------------------------------------------------------ reads
    def get_memory_md(self, agent_id: str) -> str:
        """Prompt-ready view of memory.md ("" when absent). Sync + mtime-cached:
        safe in the prompt-build hot path and in the autonomous wake prompt.
        Strips the H1 title and HTML comments (free hints for hand editors)."""
        path = self._md_path(agent_id)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return ""
        cached = self._md_cache.get(agent_id)
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return ""
        out = self._prompt_view(_HTML_COMMENT.sub("", text))
        if len(out) > MD_MAX_CHARS:
            log.warning("memory.md of agent '%s' exceeds %d chars — truncated "
                        "in the prompt, trim the file", agent_id, MD_MAX_CHARS)
            out = out[:MD_MAX_CHARS].rstrip() + "\n[… memory.md truncated]"
        self._md_cache[agent_id] = (mtime, out)
        return out

    @staticmethod
    def _prompt_view(text: str) -> str:
        """What the model reads out of memory.md: the Profile, and — once the
        agent has one — the Topics store.

        ``## Recent`` is NEVER injected. It was a line per archived turn, so a
        fact that changed three times appeared three times and the model had to
        guess which one still held; that block is what the agent using this
        called "the place where a small model convinces itself of something
        outdated". Its chunks stay on disk and ``memory_search`` still finds
        them — the problem was never that the detail existed, it was that it
        stood in front.

        While an agent has no Topics yet its ``## Notes`` stand in, so an
        upgrade drops nothing: the first topic written takes over, and from
        then on the notes are archive."""
        lines = text.splitlines()
        if lines and lines[0].startswith("# "):
            lines = lines[1:]
        blocks: dict[str, list[str]] = {}
        order: list[str] = []
        current = ""
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## "):
                current = stripped
                if current not in blocks:
                    blocks[current] = []
                    order.append(current)
                continue
            blocks.setdefault(current, []).append(line)
        # Every block names itself "## Memory ...": the prompt used to wrap
        # this view in a "## Memory" heading of its own, so the model read two
        # headings in a row ("## Memory" then "## Topics") for one block.
        if not order:                       # free prose, no sections
            prose = "\n".join(lines).strip()
            return f"## Memory\n\n{prose}" if prose else ""

        # Titles only: the body of every topic in every turn put unrelated
        # facts in front of each request (a medical record beside "set up an
        # htaccess", Orin 2026-12-03), and a 4B model reads whatever stands in
        # front. memory_read serves a topic's text by its title.
        topics = [m.group("topic")
                  for m in _topic_entries(blocks.get(TOPICS_HEADER, []),
                                          section=TOPICS_HEADER)]
        notes = blocks.get(NOTES_HEADER, [])
        out: list[str] = []
        # The template puts the profile UNDER "## Profile"; hand-written files
        # may keep it before the first header. Both go out as one block.
        profile = blocks.get("## Profile") or blocks.get("", [])
        while profile and not profile[0].strip():
            profile = profile[1:]
        while profile and not profile[-1].strip():
            profile = profile[:-1]
        if profile:
            out += ["## Memory profile", ""] + profile + [""]
        if topics:
            # One line that is also the instruction: the titles, and the tool
            # that opens them (2026-12-04).
            out += [f"## You can access and read the memory topics with: memory_read ({' | '.join(topics)})", ""]
        elif notes:
            out += ["## Memory notes", ""] + notes + [""]
        else:
            # An agent whose memory is Recent-only must not lose it on upgrade:
            # Recent is the LAST fallback, never a companion.
            recent = blocks.get(RECENT_HEADER, [])
            if recent:
                out += ["## Memory recent", ""] + recent + [""]
        return "\n".join(out).strip()

    def aliases(self, agent_id: str) -> dict[str, str]:
        """``aliases.json`` as {topic_key(alias): canonical topic}.

        The file maps other names of a subject to the topic it is filed under,
        ``{"nas backup notturno": "server/backup"}``, for the spellings that
        topic_key cannot fold (synonyms, other languages). Keys may be written
        in any form: they are folded here. One hop only, no chains. Optional
        and hand-editable, so a missing or broken file means "no aliases" —
        a typo there must never stop a fact from being stored."""
        path = self._aliases_path(agent_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.warning("aliases.json of agent '%s' ignored: %s", agent_id, e)
            return {}
        if not isinstance(data, dict):
            log.warning("aliases.json of agent '%s' ignored: not an object", agent_id)
            return {}
        out: dict[str, str] = {}
        for alias, canonical in data.items():
            if not isinstance(alias, str) or not isinstance(canonical, str):
                continue
            if topic_key(alias) and canonical.strip():
                out[topic_key(alias)] = canonical
        return out

    def _register_alias(self, agent_id: str, alias: str, canonical: str) -> None:
        """Pin a match decision in aliases.json, so it holds when a second
        similar topic later makes the overlap ambiguous, or after the
        canonical line ages out. Entries already there are kept as written; a
        broken file is left alone rather than overwritten — it is a human's."""
        path = self._aliases_path(agent_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        data[alias] = canonical
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def topics(self, agent_id: str) -> list[str]:
        """The subjects in memory.md's ``## Topics``, as written, newest first
        — what the compactor shows the model so it files a summary under an
        existing subject instead of inventing a near-duplicate."""
        try:
            lines = self._md_path(agent_id).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return [m.group("topic") for m in _topic_entries(lines)]

    def topic_text(self, agent_id: str, topic: str) -> str | None:
        """The text filed under a topic, found by its title in any spelling
        topic_key folds or an alias maps; None when there is no such topic."""
        try:
            lines = self._md_path(agent_id).read_text(encoding="utf-8").splitlines()
        except OSError:
            return None
        key = self.subject_key(agent_id, topic)
        return next((m.group("text") for m in _topic_entries(lines)
                     if topic_key(m.group("topic")) == key), None)

    def subject_key(self, agent_id: str, topic: str,
                    aliases: dict[str, str] | None = None) -> str:
        """topic_key of the subject a name stands for, aliases resolved. Pass
        ``aliases`` when resolving many names, to read the file once."""
        if aliases is None:
            aliases = self.aliases(agent_id)
        return topic_key(aliases.get(topic_key(topic), topic))

    def topic_list(self, agent_id: str) -> list[dict]:
        """Every subject the memory holds, newest line first:
        ``{topic, text, verified, listed, chunks}``.

        ``chunks`` are the ids tied to the subject by construction: a
        ``topic:`` in the frontmatter, or, for chunks written before that
        field, a body that is the line's own text. ``listed`` is False for a
        subject the cap pushed out of ``## Topics`` while its chunks stayed:
        without those entries it could be searched but never forgotten."""
        try:
            lines = self._md_path(agent_id).read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        aliases = self.aliases(agent_id)
        found: dict[str, dict] = {}
        for m in _topic_entries(lines):
            found.setdefault(self.subject_key(agent_id, m.group("topic"), aliases), {
                "topic": m.group("topic"), "text": m.group("text"),
                "verified": m.group("date") or "", "listed": True, "chunks": []})
        by_text = {entry["text"]: entry for entry in found.values()}
        for chunk_id, meta, body in self.iter_chunks(agent_id):
            named = meta.get("topic", "")
            if named:
                entry = found.setdefault(self.subject_key(agent_id, named, aliases), {
                    "topic": named, "text": "", "verified": meta.get("date", "")[:10],
                    "listed": False, "chunks": []})
            else:
                entry = by_text.get(" ".join(body.split()))
            if entry:
                entry["chunks"].append(chunk_id)
        return list(found.values())

    def _match_topic(self, agent_id: str, topic: str,
                     existing: list[str]) -> tuple[str, list[str]]:
        """Which subject a NAMED topic is: (topic to file under, similar ones).

        Cheapest first, the first that answers wins: an alias; the same key as
        an existing subject; a majority overlap (_SAME_SUBJECT) with exactly
        ONE existing subject — recorded as an alias; else it is new. Two
        candidates above the bar are not a match: guessing between them is
        what this must never do. "Similar" are the existing subjects sharing a
        word, for a new topic only — memory_note hands them to the model,
        which can tell whether they are the same subject."""
        key = topic_key(topic)
        canonical = self.aliases(agent_id).get(key)
        if canonical:
            return canonical, []
        same = next((t for t in existing if topic_key(t) == key), None)
        if same:
            return same, []      # the form the line is written in
        scored = sorted(((_overlap(key, topic_key(t)), t) for t in existing),
                        key=lambda s: -s[0])
        above = [t for score, t in scored if score > _SAME_SUBJECT]
        if len(above) == 1:
            self._register_alias(agent_id, topic, above[0])
            return above[0], []
        return topic, [t for score, t in scored if score > 0][:_MAX_SUGGESTIONS]

    def read_chunk(self, agent_id: str, chunk_id: str) -> dict | None:
        """{"id", "meta": {frontmatter}, "body": str} or None. The id regex
        doubles as the path-traversal guard."""
        if not _VALID_CHUNK_ID.match(chunk_id or ""):
            return None
        try:
            text = self._chunk_path(agent_id, chunk_id).read_text(encoding="utf-8")
        except OSError:
            return None
        meta, body = _parse_front(text)
        return {"id": chunk_id, "meta": meta, "body": body}

    def iter_chunks(self, agent_id: str, newest_first: bool = True):
        """Yield (chunk_id, meta, body) for every chunk file."""
        chunks_dir = self._chunks_dir(agent_id)
        if not chunks_dir.is_dir():
            return
        files = sorted(chunks_dir.glob("*.md"),
                       key=lambda f: _chunk_sort_key(f.stem),
                       reverse=newest_first)
        for f in files:
            if not _VALID_CHUNK_ID.match(f.stem):
                continue
            try:
                meta, body = _parse_front(f.read_text(encoding="utf-8"))
            except OSError:
                continue
            yield f.stem, meta, body

    def find_chunk_by_hash(self, agent_id: str, session_id: str, hash_: str) -> str | None:
        """Id of an already-archived chunk with this content hash — the
        idempotent-retry key after a crash between the chunk write and the
        session splice. Chunks are small (summaries only), the scan is cheap."""
        if not hash_:
            return None
        for cid, meta, _body in self.iter_chunks(agent_id):
            if meta.get("hash") == hash_ and (
                not session_id or meta.get("session", "") == session_id
            ):
                return cid
        return None

    def search(self, agent_id: str, query: str, max_results: int = 5) -> list[dict]:
        """Case-insensitive token match over each chunk's frontmatter + body.
        Score = distinct tokens found; notes rank above conversation summaries
        on equal score ("remember this" outranks automatic archiving), then
        newest first. Returns [{id, date, kind, summary, score}]."""
        tokens = [t for t in re.findall(r"\w+", (query or "").lower()) if len(t) > 1]
        if not tokens:
            return []
        # A number adds to the score but cannot match on its own, unless the
        # query is only numbers (a phone number, a year): every chunk holds
        # dates, so "lista spesa 2026-12-04" returned chunks sharing "2026" or
        # "12" and the 4B opened one of them (Orin, 2026-12-04).
        words = [t for t in tokens if not t.isdigit()]
        # And at least half of the words: one common word in three ("lista"
        # of "lista spesa oggi") returned the same unrelated chunk to every
        # search, and the 4B opened it (Orin, 2026-12-04).
        need = (len(words) + 1) // 2
        results: list[dict] = []
        for cid, meta, body in self.iter_chunks(agent_id):
            text = (body + " " + meta.get("keywords", "")
                    + " " + meta.get("session", "")).lower()
            if words and sum(t in text for t in words) < need:
                continue
            score = sum(1 for t in tokens if t in text)
            if score:
                results.append({
                    "id": cid,
                    "date": meta.get("date", ""),
                    "kind": meta.get("kind", "conversation"),
                    "summary": _line_summary(body),
                    "score": score,
                })
        # Three stable sorts, least significant first: recency, note-priority,
        # score. iter_chunks already yields newest first.
        results.sort(key=lambda r: 0 if r["kind"] == "note" else 1)
        results.sort(key=lambda r: -r["score"])
        return results[:max_results]

    def list_recent(self, agent_id: str, n: int = 5) -> list[dict]:
        """Newest chunks (any kind) — the fallback for vague searches."""
        out = []
        for cid, meta, body in self.iter_chunks(agent_id):
            out.append({
                "id": cid,
                "date": meta.get("date", ""),
                "kind": meta.get("kind", "conversation"),
                "summary": _line_summary(body),
            })
            if len(out) >= n:
                break
        return out

    # ----------------------------------------------------------------- writes
    def write_chunk(self, agent_id: str, *, body: str, kind: str = "conversation",
                    session_id: str = "", channel: str = "", source: str = "",
                    keywords: list[str] | None = None, hash_: str = "",
                    degraded: bool = False) -> str:
        """Durably store one chunk file, return its id. Caller must hold
        lock(agent_id). Ids are local timestamps with a FULL year
        (YYYYMMDDHHMMSS) — they are read by humans in memory.md's index, where
        the old two-digit form was indistinguishable from a random number; a
        same-second collision gets a -2/-3 suffix. See _chunk_sort_key for why
        the legacy 12-digit ids still sort correctly alongside these."""
        chunks_dir = self._chunks_dir(agent_id)
        chunks_dir.mkdir(parents=True, exist_ok=True)
        base = config.now_local().strftime("%Y%m%d%H%M%S")
        chunk_id, n = base, 1
        while self._chunk_path(agent_id, chunk_id).exists():
            n += 1
            chunk_id = f"{base}-{n}"
        front = [
            "---",
            f"id: {chunk_id}",
            f"kind: {kind}",
            f"date: {now_iso()}",
            f"session: {session_id}",
            f"channel: {channel}",
            f"source: {source}",
            f"hash: {hash_}",
            f"keywords: {', '.join(list(keywords or [])[:_MAX_KEYWORDS])}",
        ]
        if degraded:
            # The summary lost details the user gave (see memory_compactor
            # _missing_details): recorded, so a later pass knows not to trust it.
            front.append("degraded: true")
        front.append("---")
        _write_text_atomic(self._chunk_path(agent_id, chunk_id),
                           "\n".join(front) + "\n" + (body or "").strip() + "\n")
        return chunk_id

    def index_lines(self, agent_id: str) -> list[tuple[str, str]]:
        """(chunk id, text) of the lines in the legacy ``## Notes`` and
        ``## Recent`` indexes. A line can outlive its chunk file, and is then
        the last place the fact is written."""
        try:
            lines = self._md_path(agent_id).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        found = []
        section = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## "):
                section = stripped
            elif (section in (NOTES_HEADER, RECENT_HEADER)
                  and (m := _INDEX_LINE.match(stripped))):
                found.append((m.group(1), m.group(2)))
        return found

    def set_chunk_topic(self, agent_id: str, chunk_id: str, topic: str) -> None:
        """Record in a chunk the subject it was filed under: the link
        forget_topic follows. Written after add_topic, which is what decides
        the title (alias, same key, overlap). Caller must hold lock(agent_id)."""
        path = self._chunk_path(agent_id, chunk_id)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return
        head, closing, body = text.partition("\n---\n")
        if not text.startswith("---") or not closing:
            return
        front = [line for line in head.split("\n") if not line.startswith("topic:")]
        _write_text_atomic(path, "\n".join(front + [f"topic: {topic}"]) + closing + body)

    def forget_topic(self, agent_id: str, topic: str, chunk_ids: list[str]) -> dict:
        """Remove a subject from the memory: its ``## Topics`` line, the
        aliases that lead to it, the given chunks and their lines in the
        legacy indexes. Returns ``{line, aliases, chunks}``: whether a line
        went, how many aliases, the ids that left a file or an index line.

        ``chunk_ids`` is the caller's choice: which chunks belong to a subject
        is certain only for the ones topic_list returns. An id whose file is
        already gone still clears its index line, the only trace left of it.

        Caller must hold lock(agent_id)."""
        aliases = self.aliases(agent_id)
        key = self.subject_key(agent_id, topic, aliases)
        ids = {i for i in chunk_ids if _VALID_CHUNK_ID.match(i or "")}
        gone = {"line": False, "aliases": 0, "chunks": []}
        removed: set[str] = set()

        path = self._md_path(agent_id)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        kept: list[str] = []
        section = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## "):
                section = stripped
            elif section == TOPICS_HEADER:
                m = _TOPIC_LINE.match(stripped)
                if m and self.subject_key(agent_id, m.group("topic"), aliases) == key:
                    gone["line"] = True
                    continue
            elif (section in (NOTES_HEADER, RECENT_HEADER)
                  and (m := _INDEX_LINE.match(stripped)) and m.group(1) in ids):
                removed.add(m.group(1))
                continue
            kept.append(line)
        if len(kept) != len(lines):
            _write_text_atomic(path, "\n".join(kept).rstrip() + "\n")
            self._md_cache.pop(agent_id, None)

        # Same care as _register_alias: a broken file is a human's, left alone.
        try:
            data = json.loads(self._aliases_path(agent_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            left = {alias: canonical for alias, canonical in data.items()
                    if not (isinstance(alias, str) and isinstance(canonical, str)
                            and key in (topic_key(alias), topic_key(canonical)))}
            gone["aliases"] = len(data) - len(left)
            if gone["aliases"]:
                _write_text_atomic(self._aliases_path(agent_id),
                                   json.dumps(left, ensure_ascii=False, indent=2) + "\n")

        for chunk_id in ids:
            try:
                self._chunk_path(agent_id, chunk_id).unlink()
                removed.add(chunk_id)
            except OSError:
                pass
        gone["chunks"] = sorted(removed)
        return gone

    def add_topic(self, agent_id: str, topic: str, summary: str,
                  verified: str | None = None,
                  replace: bool = True) -> tuple[str, list[str]]:
        """One subject, one line: a new fact REPLACES the one on that subject.

        The store's whole reason to exist. `## Recent` queued a line per
        archived turn, so a fact that changed three times appeared three times
        and the model picked one; here the line is overwritten in place, and
        the superseded sentence survives in its chunk where `memory_search` can
        reach it.

        ``replace`` is True only when somebody NAMED the subject (the model in
        `memory_note`, a human). A topic DERIVED by topic_slug is a label that
        unrelated facts share, so with ``replace=False`` the entry never
        supersedes: a clashing label gets a ``-2``/``-3`` suffix and the fact
        becomes a line of its own, and the same text again is a no-op (the
        compactor's crash retry re-runs this). The wrong-supersession failure
        hides a valid fact; the extra line only ages out through the cap.

        Subjects are compared by topic_key(); a NAMED topic is first matched
        against the existing ones (_match_topic: alias, same key, a majority
        overlap with exactly one). A replaced line keeps the form its topic
        was first written in.

        Returns (the topic the fact was filed under, similar existing topics
        when it opened a new one) — memory_note tells the model both.

        Caller must hold lock(agent_id)."""
        topic = _clean_topic(topic)
        text = " ".join((summary or "").split())
        if not text:
            return topic, []
        stamp = (verified or now_iso())[:10]
        path = self._md_path(agent_id)
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        if not raw.strip():
            raw = _template(agent_id)
        lines = raw.splitlines()
        present = _topic_entries(lines)
        taken = {topic_key(m.group("topic")) for m in present}
        similar: list[str] = []
        if replace:
            topic, similar = self._match_topic(
                agent_id, topic, [m.group("topic") for m in present])
            topic = _clean_topic(topic)
        else:
            same = next((m for m in present if m.group("text") == text), None)
            if same:
                return same.group("topic"), []
            base, n = topic[:56], 1
            while topic_key(topic) in taken:
                n += 1
                topic = f"{base}-{n}"
        key = topic_key(topic)
        if not any(l.strip() == TOPICS_HEADER for l in lines):
            # First topic: put the section above the legacy notes so the file
            # keeps its order (Profile, Topics, Notes, Recent).
            at = next((i for i, l in enumerate(lines)
                       if l.strip() == NOTES_HEADER), len(lines))
            lines[at:at] = [TOPICS_HEADER, ""] if at < len(lines) else ["", TOPICS_HEADER, ""]

        def entry(subject: str) -> str:
            return f"- {subject} — {text} (verified: {stamp})"

        # Replacing does not grow the section, so only an ADD has to leave a
        # slot for itself; the oldest entries live at the bottom.
        limit = TOPICS_CAP if key in taken else TOPICS_CAP - 1
        out: list[str] = []
        section = None
        replaced = False
        kept = 0
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## "):
                section = stripped
                out.append(line)
                continue
            m = _TOPIC_LINE.match(stripped) if section == TOPICS_HEADER else None
            if m:
                if topic_key(m.group("topic")) == key:
                    # Supersede in place. A hand-edited file may hold the same
                    # subject twice: both lines collapse into this one entry.
                    if not replaced:
                        out.append(entry(m.group("topic")))
                        replaced = True
                        kept += 1
                    continue
                if replace and m.group("text") == text:
                    # The same fact under another subject: the model filed it
                    # under a new topic, was told a similar one exists, and
                    # filed it again there. One fact, one line — and the
                    # abandoned name becomes an alias of the chosen one.
                    self._register_alias(agent_id, m.group("topic"), topic)
                    continue
                kept += 1
                if kept > limit:
                    continue
            out.append(line)
        if not replaced:
            at = next(i for i, l in enumerate(out) if l.strip() == TOPICS_HEADER) + 1
            while at < len(out) and not out[at].strip():
                at += 1
            out[at:at] = [entry(topic), ""]
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_text_atomic(path, "\n".join(out).rstrip() + "\n")
        self._md_cache.pop(agent_id, None)
        return topic, similar

    def add_note(self, agent_id: str, text: str, keywords: list[str] | None = None,
                 topic: str | None = None) -> tuple[str, str, list[str]]:
        """Store an explicit fact (memory_note): full text in a chunk, one line
        in ## Topics — immediately visible in the injected memory.md, no LLM
        involved. Returns (chunk id, topic filed under, similar topics; see
        add_topic). Caller must hold the lock."""
        body = (text or "").strip()
        chunk_id = self.write_chunk(
            agent_id, body=body, kind="note", source="tool:memory_note",
            keywords=keywords, hash_=hashlib.sha1(body.encode()).hexdigest(),
        )
        # Into the topic store, not the note log: an explicit "remember this"
        # is exactly the kind of fact that gets superseded later, and the log
        # could not express that. Only a subject the model NAMED supersedes;
        # without one the derived label is just a label (see topic_slug).
        if topic:
            filed, similar = self.add_topic(agent_id, topic, body)
        else:
            filed, similar = self.add_topic(agent_id, topic_slug(body), body,
                                            replace=False)
        self.set_chunk_topic(agent_id, chunk_id, filed)
        return chunk_id, filed, similar

    # ------------------------------------------------------------------ utils
    @staticmethod
    def hash_messages(messages: list[dict]) -> str:
        """Content hash of a cleaned message list — the idempotency key that
        makes a post-crash compaction retry find its already-archived chunk."""
        payload = json.dumps(
            [(m.get("role", ""), m.get("content", "")) for m in messages],
            ensure_ascii=False, sort_keys=True,
        )
        return hashlib.sha1(payload.encode()).hexdigest()
