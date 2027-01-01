"""Disk-backed chat sessions.

One file per chat. The active chat is ``current.json``; starting a new chat
archives it into ``history/<id>.json``. Each session records everything about
the conversation: user messages (with attachments), tools called (name, args,
result preview), agents involved, and assistant replies — plus the compact
``conversation`` used to continue the chat with the LLM.

"Active" is per client, not per installation: a client that names a slot (the
browser extension's side panel does, see :mod:`app.routers.chat_scope`) keeps
its chat in ``current-<slot>.json``. Same format, same history: only the file
the chat waits in differs, so two clients can hold two conversations at once
without ever seeing each other's turns.

The module-level helpers (``now_iso``, ``read_json``, ``write_json``,
``new_session``) define the on-disk session format and are shared with the
channel-scoped store (:mod:`app.storage.channel_sessions`), so web and
connector chats stay format-compatible.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

# Ids arriving from URL path segments become filenames here: same guard as
# JsonStore (ids.py is the single definition of the charset).
from app import config
from app.ids import is_valid_id


def now_iso() -> str:
    """Timestamps in one canonical shape. The format is load-bearing, not
    cosmetic: sessions sort on ``updated_at`` and the event store compares
    ``due_at`` lexicographically — every producer must emit exactly this.
    The clock is config.now_local(), for the same reason."""
    return config.now_local().isoformat(timespec="seconds")


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def write_json(path: Path, data: dict, mode: int | None = None) -> None:
    """Atomic JSON write (tmp + rename). ``mode`` sets restrictive permissions
    on the temp file BEFORE the rename, for files that may hold secrets."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    if mode is not None:
        os.chmod(tmp, mode)
    tmp.replace(path)  # atomic


def new_session(session_id: str, agent_id: str = "", **extra) -> dict:
    """A blank session in the canonical format. ``extra`` adds provenance
    fields (e.g. ``channel``/``source`` for connector chats)."""
    return {
        "id": session_id,
        "title": "",
        "agent_id": agent_id,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "messages": [],       # rich event log for display
        "conversation": [],   # compact history for the LLM
        **extra,
    }


# --------------------------------------------------------------- turn format
# How a chat turn is recorded INTO a session dict. These used to be private
# helpers of the chat router, which forced the autonomy engine to import from
# a FastAPI router (an inverted dependency); they live here because they are
# the other half of the on-disk format that new_session() starts.

# `/skill` and the path it was given, quoted or not.
_SKILL_PATH_RE = re.compile(r'(/[\w-]+\s+)("(?:[^"\\]|\\.)*"|/\S+)')


def title_from(message: str, attachments=None) -> str:
    """A chat's title from its first user message (60 chars, single line). Of
    the path after a skill only the last name: a whole one takes the 60."""
    t = (message or "").strip().replace("\n", " ")
    skill = _SKILL_PATH_RE.match(t)
    if skill:
        t = skill[1] + skill[2].strip('"/').rpartition("/")[2] + t[skill.end():]
    if t:
        return t[:60] + ("…" if len(t) > 60 else "")
    return "(attachment)" if attachments else "New chat"


def derived_title(session: dict) -> str:
    """A title for a session that has none: its first message holding text.

    A channel session can be born from an outbound push — ``notify_user`` logs
    what it sent (``tools/notify_tools.py:_log_to_channel``) so the next inbound
    turn knows the agent already said it — and no user turn ever set a title.
    Those reached the history as "(untitled)" rows in droves (seen on the
    Orin's mail and Telegram bots, 2026-12-13). Derived at read time, so the
    files already on disk get a title too; the first real turn then persists
    one from what the person wrote.
    """
    for m in session.get("messages", []):
        if (m.get("text") or "").strip() or m.get("attachments"):
            return title_from(m.get("text") or "", m.get("attachments"))
    return ""


def memory_context(session: dict) -> list | None:
    """This session's archived-turn summaries (injected at prompt build)."""
    return (session.get("memory") or {}).get("context")


def record_user_turn(session: dict, message: str, attachments: list[dict],
                     agent_id: str, transcribed: bool = False, job: str = "") -> None:
    """Append the user turn to the session and set the title on first message.
    ``transcribed`` is kept so the history can mark a dictated message, and
    regenerating it runs as one again. ``job`` marks the turn as the report of
    that background job (app.engine.jobs): nobody typed it, and the chat shows
    it as such."""
    entry = {
        "role": "user",
        "text": message,
        "attachments": attachments or [],
        "agent_id": agent_id,
        "ts": now_iso(),
    }
    if job:
        entry["job"] = job
    if transcribed:
        entry["transcribed"] = True
    session.setdefault("messages", []).append(entry)
    session["agent_id"] = agent_id
    if not session.get("title"):
        session["title"] = title_from(message, attachments)
    elif message and len(asked := [m for m in session["messages"] if m["role"] == "user"]) == 2 \
            and _SKILL_PATH_RE.fullmatch(asked[0]["text"].strip()) \
            and session["title"] == title_from(asked[0]["text"]):
        # Opened on a project with nothing asked: the title is the same for
        # every chat about it until the user says what this one is for.
        session["title"] = title_from(f"{asked[0]['text'].strip()} {message}")


def tool_message_from_step(step: dict) -> dict:
    """Turn one executor trace step into a stored 'tool' message. Keeps the full
    result and — for call_agent — the nested sub_trace, so the archived session
    holds the complete recursive flow (sub-agent calls, results and tools)."""
    msg = {
        "role": "tool",
        "tool": step.get("tool"),
        "arguments": step.get("arguments"),
        "result_preview": step.get("result_preview"),
        "result": step.get("result"),
        "ts": step.get("ts") or now_iso(),
    }
    for key in ("resources", "sources"):
        if step.get(key):
            msg[key] = step[key]
    if step.get("sub_trace"):
        msg["sub_trace"] = step["sub_trace"]
    return msg


def steps_from(trace, tool_events: list[dict] | None) -> list[dict]:
    """Prefer the rich recursive trace; fall back to flat tool summaries
    (older path / no trace available)."""
    if trace and trace.get("steps"):
        return trace["steps"]
    return [
        {
            "tool": t.get("tool"),
            "arguments": t.get("arguments"),
            "result_preview": t.get("result_preview"),
            "result": t.get("result") or t.get("result_preview"),
            **{key: t[key] for key in ("resources", "sources") if t.get(key)},
        }
        for t in (tool_events or [])
    ]


# The tool whose result is the ONLY record of what a sub-agent found. That
# result is deliberately absent from ``conversation`` (the scaffolding
# predicate drops every ``tool`` message, or the model would mimic the
# protocol in later turns), so it is read back from ``messages``, where
# tool_message_from_step keeps it whole. Nothing extra is persisted for this:
# every session file — web, channel and autonomous alike — already has it.
DELEGATION_TOOL = "call_agent"

#: Tools :func:`tool_history` never quotes, because their result is not a FACT
#: the agent can answer from later. Two kinds, one rule:
#:
#:  * ``get_current_time`` EXPIRES. Quoted as a standing fact it is worse than
#:    absent: on a recurring autonomous wake the block offered YESTERDAY's date
#:    ("[t214] get_current_time: 2026-09-03 10:05:31") and the agent asked a
#:    sub-agent for yesterday's weather forecast, then relayed it to the user
#:    — four wakes running, observed 2026-08-29..09-04.
#:  * ``notify_user``, ``manage_tasks``, ``autonomy_control`` and
#:    ``memory_note`` answer "what I DID", not "what I found": their result is
#:    a receipt ("Message sent via binding 'master-it' to: …", "Saved as
#:    s-000016."). In that same wake three notify_user receipts held three of
#:    the window's four slots, so the one slot left was the stale date. Their
#:    readers stay: ``memory_read`` and ``memory_search`` retrieve facts.
#:  * ``recall_delegation`` serves the findings block. Quoting it here would
#:    show the same text through a second channel, free to disagree with it.
#:
#: Not a ``tool.json`` flag: this says how the PROMPT quotes a result, which a
#: tool author neither knows nor controls. Add a name when re-running the tool
#: is the only correct way to learn its answer again.
NON_FACT_TOOLS = frozenset({
    "get_current_time",
    "notify_user",
    "manage_tasks",
    "autonomy_control",
    "memory_note",
    "recall_delegation",
})


def delegation_history(session: dict) -> list[dict]:
    """The sub-agent replies recorded in this session, oldest first.

    Ids are ``d<N>`` numbered from the OLDEST: they must stay stable as the
    chat appends new delegations, because the model quotes them back to us
    (recall_delegation). Numbering from the newest would renumber every entry
    at every turn.
    """
    out: list[dict] = []
    for m in session.get("messages") or []:
        if m.get("role") != "tool" or m.get("tool") != DELEGATION_TOOL:
            continue
        args = m.get("arguments") if isinstance(m.get("arguments"), dict) else {}
        if args.get("background"):
            continue        # a job's launch: its result is the report's own step
        sub = m.get("sub_trace") if isinstance(m.get("sub_trace"), dict) else {}
        out.append({
            "id": f"d{len(out) + 1}",
            "agent_id": args.get("agent_id") or sub.get("agent_id") or "",
            "message": args.get("message") or "",
            # A failed delegation is kept (its reply reads "ERROR: ..."): "we
            # tried and it did not work" is information, not noise.
            "reply": m.get("result") or sub.get("reply") or m.get("result_preview") or "",
            "ts": m.get("ts") or "",
        })
    return out


def tool_history(session: dict) -> list[dict]:
    """What THIS agent's own tools returned earlier in the chat, oldest first.

    The twin of :func:`delegation_history`, and it exists for the same bug seen
    one level down. ``is_scaffolding_message`` drops every ``tool`` message from
    ``conversation`` — it has to, or the model mimics the tool protocol in later
    turns — so from the second turn on the model sees only its own past PROSE.
    Asked a follow-up it therefore answers from what it once said rather than
    from what it once found, and small models confabulate in both directions:
    observed on a real chat where the agent found a medical report, then
    answered "yes, it exists" and, one question later, "I cannot find it".

    ``call_agent`` is excluded: :func:`delegation_history` already covers it,
    verbatim and with its own recall tool. Quoting a delegation twice would
    double its cost and let the two blocks disagree about where it was cut.
    :data:`NON_FACT_TOOLS` is excluded for the opposite reason — those results
    are not a fact to answer from at all.

    Ids are ``t<N>`` from the OLDEST, like ``d<N>``: stable as the chat grows.
    Nothing extra is persisted — every session file already keeps the whole
    result (see :func:`tool_message_from_step`).
    """
    out: list[dict] = []
    for m in session.get("messages") or []:
        if m.get("role") != "tool" or m.get("tool") == DELEGATION_TOOL:
            continue
        if not m.get("tool") or m.get("tool") in NON_FACT_TOOLS:
            continue
        args = m.get("arguments") if isinstance(m.get("arguments"), dict) else {}
        out.append({
            "id": f"t{len(out) + 1}",
            "tool": m.get("tool"),
            "arguments": args,
            # A failed call is kept, same rule as a failed delegation: "we
            # looked there and it was not there" is information.
            "result": m.get("result") or m.get("result_preview") or "",
            "ts": m.get("ts") or "",
        })
    return out


#: How many finished turns back a tool still counts as "in use" (recent_tools).
#: Three: a follow-up question usually comes within a couple of turns, and a
#: tool used once should stop costing its schema soon after.
RECENT_TOOL_TURNS = 3


def recent_tools(session: dict, turns: int = RECENT_TOOL_TURNS) -> list[str]:
    """Ids of the tools called in the last ``turns`` finished turns of this
    chat, most recent first, each once.

    What ``Agent.sticky_tools_share`` switches back on. Read from ``messages``
    like the two histories above, so nothing extra is persisted. A turn is
    counted at its ``user`` message; a trailing one (the web chat records the
    question before running it) has no tools yet and is not a finished turn.
    Notifications appended between turns are no turn at all.
    """
    out: list[str] = []
    messages = session.get("messages") or []
    end = len(messages)
    if end and messages[-1].get("role") == "user":
        end -= 1
    for m in reversed(messages[:end]):
        if m.get("role") == "user":
            turns -= 1
            if turns <= 0:
                break
        elif m.get("role") == "tool" and m.get("tool") and m["tool"] not in out:
            out.append(m["tool"])
    return out


def record_turn(session: dict, steps: list[dict], reply: str, conversation,
                reasoning: str = "", context: dict | None = None) -> None:
    """Append the tool calls (recursive trace) and assistant reply, and update
    the compact LLM history.

    `reasoning` is a thinking model's chain-of-thought: kept on the display
    message (the chat shows it collapsed) and deliberately absent from
    `conversation`, which is what goes back to the model next turn.

    `context` is how full the model's window got (window/used/peak/demoted). It
    rides the display message for the same reason and by the same route: the
    trace's top-level fields are NOT persisted — steps_from() keeps only
    trace["steps"] — so a gauge fed from there would show live and vanish on
    reload."""
    for step in steps:
        session["messages"].append(tool_message_from_step(step))
    msg = {"role": "assistant", "text": reply, "ts": now_iso()}
    if reasoning:
        msg["reasoning"] = reasoning
    if context:
        msg["context"] = context
    session["messages"].append(msg)
    if conversation is not None:
        session["conversation"] = [
            m for m in conversation
            if (m.get("role") if isinstance(m, dict) else m.role) != "system"
        ]


def session_summary(s: dict, fallback_id: str = "") -> dict:
    """The listing projection of a session — ONE shape for both the web
    history and the channel store, so the sessions list never shows two
    different summaries for the same format."""
    return {
        "id": s.get("id") or fallback_id,
        "title": s.get("title") or derived_title(s) or "(untitled)",
        "agent_id": s.get("agent_id", ""),
        "created_at": s.get("created_at", ""),
        "updated_at": s.get("updated_at", ""),
        "message_count": len(s.get("messages", [])),
        # Provenance of archived connector chats ("channel_id" is the
        # legacy spelling written by older archives).
        "channel": s.get("channel") or s.get("channel_id") or "",
        "source": s.get("source", ""),
        # An answer or a background job's report ended here while the chat
        # was not open.
        "unread": bool(s.get("unread")),
    }


class SessionStore:
    def __init__(self, base_dir: Path):
        self.base = Path(base_dir)
        self.history_dir = self.base / "history"
        self.history_dir.mkdir(parents=True, exist_ok=True)
        # Summary cache for list_history(): sessions hold full recursive traces
        # and grow large, so re-parsing every file on each listing gets slow.
        # Keyed by path, invalidated by mtime (same pattern as ToolRegistry).
        self._summaries: dict[str, tuple[float, dict]] = {}
        # Holds "is it still the current chat?" and the write that follows
        # together against the end of a chat (archive_current, new_chat,
        # resume). Without it a turn saving in a thread could check, lose the
        # race to "new chat", and write a temporary chat back after its end.
        # Re-entrant: new_chat and resume archive inside it.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ utils
    def _gen_id(self, taken: str = "") -> str:
        """A timestamped, sortable session id used as the on-disk file name
        (``history/<id>.json``). Second-granularity, so two chats created within
        the same second get a ``-2``, ``-3`` … suffix to avoid clobbering.
        ``taken``: the id of a chat just dropped, which is in no file but may
        still be held by a turn about to persist it. Every active chat counts
        too: two slots read empty in the same second, and one id in two
        ``current-*.json`` files would send a turn's write to the wrong one."""
        base = config.now_local().strftime("%Y-%m-%d_%H-%M-%S")
        active = {s.get("id") for s in self.currents()}
        candidate, n = base, 2
        while (candidate in active or candidate == taken
               or (self.history_dir / f"{candidate}.json").exists()):
            candidate = f"{base}-{n}"
            n += 1
        return candidate

    # ---------------------------------------------------------------- current
    def current_path(self, slot: str = "") -> Path:
        """Where that client's active chat waits. "" is the web UI's own,
        ``current.json``, the file every version before slots read."""
        return self.base / (f"current-{slot}.json" if slot else "current.json")

    def current_paths(self) -> list[Path]:
        """Every active chat on disk, the web UI's first."""
        return sorted(self.base.glob("current*.json"),
                      key=lambda path: path.name != "current.json")

    def currents(self) -> list[dict]:
        """Every active chat, one per client: the web UI's and each slot's."""
        out = []
        for path in self.current_paths():
            s = read_json(path)
            if s is not None:
                out.append(s)
        return out

    def get_current(self, slot: str = "") -> dict:
        """That client's active chat, started blank when it has none."""
        path = self.current_path(slot)
        with self._lock:
            if path.exists():
                s = read_json(path)
                if s is not None:
                    return s
            s = new_session(self._gen_id())
            write_json(path, s)
            return s

    def save_current(self, session: dict, slot: str = "") -> dict:
        session["updated_at"] = now_iso()
        write_json(self.current_path(slot), session)
        return session

    def _current_of(self, session_id: str) -> Path | None:
        """The file that holds that chat as an active one, if any. A chat is
        active for at most one client: it is active for the client that last
        made it so (see resume())."""
        for path in self.current_paths():
            cur = read_json(path)
            if cur is not None and cur.get("id") == session_id:
                return path
        return None

    def slot_of(self, session_id: str) -> str | None:
        """The slot that has that chat active ("" is the web UI's), or None."""
        path = self._current_of(session_id)
        return None if path is None else self._slot_in(path)

    @staticmethod
    def _slot_in(path: Path) -> str:
        """The inverse of :meth:`current_path`."""
        return path.stem.removeprefix("current").removeprefix("-")

    def is_current(self, session_id: str) -> bool:
        """Whether any client has that chat active. Callers routing a write
        want :meth:`persist`; this is for "is it still in someone's window"."""
        return self._current_of(session_id) is not None

    def persist(self, session: dict, touch: bool = True) -> dict:
        """Write a session back to wherever it currently lives: the active file
        of whichever client holds it, otherwise history/<id>.json. Used by
        background generation, which may finish after the user has already
        started/opened a different chat (so an active file must not be
        clobbered). A temporary chat that is no longer active is gone: nothing
        is written. ``touch=False`` keeps ``updated_at``: housekeeping is not a
        turn, and the history sorts on it."""
        if touch:
            session["updated_at"] = now_iso()
        sid = session.get("id")
        with self._lock:
            path = self._current_of(sid)
            if path is not None:
                write_json(path, session)
            elif not session.get("temporary"):
                write_json(self.history_dir / f"{sid}.json", session)
        return session

    def persist_finished(self, session: dict) -> dict:
        """:meth:`persist` for a turn that just ended: ``unread`` when the chat
        is in nobody's window, so the history says the answer is there."""
        with self._lock:
            if self.is_current(session.get("id")):
                session.pop("unread", None)
            else:
                session["unread"] = True
            return self.persist(session)

    def archive_current(self, slot: str = "") -> str | None:
        """Move that client's active chat into history (only if it has
        content). A temporary chat is deleted instead."""
        path = self.current_path(slot)
        with self._lock:
            if not path.exists():
                return None
            s = read_json(path)
            if s is None or not s.get("messages") or s.get("temporary"):
                path.unlink(missing_ok=True)  # drop empty/corrupt/temporary
                return None
            sid = s.get("id") or self._gen_id()
            s["id"] = sid
            write_json(self.history_dir / f"{sid}.json", s)
            path.unlink(missing_ok=True)
            return sid

    def keep_current(self, slot: str = "") -> dict:
        """A temporary chat becomes an ordinary one ("Keep this chat"). Its
        files stay where they are (tmp-<id>/): the session points at them."""
        with self._lock:
            s = self.get_current(slot)
            if s.pop("temporary", None):
                write_json(self.current_path(slot), s)
            return s

    def exists(self, session_id: str) -> bool:
        """Whether a web chat with this id is active for some client, or in the
        history."""
        return is_valid_id(session_id) and (
            self.is_current(session_id)
            or (self.history_dir / f"{session_id}.json").exists())

    def archive_session(self, session: dict) -> str | None:
        """Archive an arbitrary session dict (e.g. an external channel session)
        into history under a fresh, unique id — so repeated resets of the same
        external chat don't clobber each other. Returns the new history id, or
        None if there's nothing worth keeping. The channel key is preserved in
        ``channel`` (with ``source``, when known) so the history list can show
        where the chat came from."""
        if not session.get("messages"):
            return None
        sid = self._gen_id()
        s = dict(session)
        s.setdefault("channel", session.get("id"))
        s["id"] = sid
        if not s.get("title"):
            # Legacy light-format sessions carry no title: fall back to the
            # first message with text, then to the channel key.
            s["title"] = derived_title(s) or s.get("channel") or "(channel)"
        write_json(self.history_dir / f"{sid}.json", s)
        return sid

    def new_chat(self, agent_id: str = "", temporary: bool = False,
                 slot: str = "") -> dict:
        """Archive that client's active chat and start a fresh empty one. Only
        an empty chat can be temporary: one already started may have left turns
        in memory, and the promise would be false."""
        path = self.current_path(slot)
        with self._lock:
            old = read_json(path) if path.exists() else None
            self.archive_current(slot)
            s = new_session(self._gen_id((old or {}).get("id", "")), agent_id,
                            **({"temporary": True} if temporary else {}))
            write_json(path, s)
            return s

    def resume(self, session_id: str, slot: str = "") -> dict | None:
        """Reopen a chat as that client's active one (archiving the chat it was
        holding first). The resumed session keeps its original agent_id, so the
        caller can restore the agent it was held with.

        The chat comes from the history, or from another client that holds it
        active: one active chat per session, or a turn's write would have two
        places to land in. Either way the other side loses it: history is a
        copy that moves, a client's window finds a blank chat next time it
        looks, and its conversation goes on where it was reopened."""
        if not is_valid_id(session_id):
            return None
        path = self.current_path(slot)
        src = self.history_dir / f"{session_id}.json"
        with self._lock:
            if not src.exists():
                elsewhere = self._current_of(session_id)
                if elsewhere is None:
                    return None
                if elsewhere == path:
                    return read_json(elsewhere)   # already this client's
                src = elsewhere                   # another client's: it moves here
            s = read_json(src)
            if s is None:
                return None
            self.archive_current(slot)      # park whatever this client holds now
            s.pop("unread", None)           # opened: whatever was reported is seen
            write_json(path, s)
            src.unlink(missing_ok=True)     # it is now active, not history
        return s

    # ---------------------------------------------------------------- history
    def list_history(self) -> list[dict]:
        out = []
        seen: set[str] = set()
        for f in self.history_dir.glob("*.json"):
            key = str(f)
            seen.add(key)
            try:
                mtime = f.stat().st_mtime
            except OSError:
                continue
            cached = self._summaries.get(key)
            if cached and cached[0] == mtime:
                out.append(cached[1])
                continue
            s = read_json(f)
            if s is None:
                continue
            summary = session_summary(s, fallback_id=f.stem)
            self._summaries[key] = (mtime, summary)
            out.append(summary)
        # Drop cache entries for deleted files
        for key in list(self._summaries):
            if key not in seen:
                del self._summaries[key]
        out.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
        return out

    def list_slots(self, but: str = "") -> list[dict]:
        """Summaries of the chats clients with a slot hold active, except the
        slot ``but``. A browser tab closed for good never archives its chat:
        unlisted, it could not be found until another tab took that slot.
        Empty and temporary chats are nobody else's business. ``open`` tells
        them from the archived ones, ``slot`` is how to enter one."""
        skipped = {self.current_path(), self.current_path(but)}
        held = ((self._slot_in(path), read_json(path))
                for path in self.current_paths() if path not in skipped)
        return [{**session_summary(s), "open": True, "slot": slot} for slot, s in held
                if s and s.get("messages") and not s.get("temporary")]

    def get(self, session_id: str) -> dict | None:
        if not is_valid_id(session_id):
            return None
        f = self.history_dir / f"{session_id}.json"
        if f.exists():
            return read_json(f)
        # Active for any client, not only the web UI: a slot's chat is opened
        # by id too (the page reloads into it), and an agent reading a past
        # conversation reaches one this way.
        path = self._current_of(session_id)
        return read_json(path) if path is not None else None

    def mark_seen(self, session_id: str) -> bool:
        """Clear ``unread`` on an archived chat that was opened. Its mtime is
        kept: reading a chat is not a change, and the history sorts by it."""
        if not is_valid_id(session_id):
            return False
        f = self.history_dir / f"{session_id}.json"
        s = read_json(f) if f.exists() else None
        if s is None or not s.pop("unread", None):
            return False
        write_json(f, s)
        return True

    def delete(self, session_id: str) -> bool:
        if not is_valid_id(session_id):
            return False
        f = self.history_dir / f"{session_id}.json"
        if f.exists():
            f.unlink()
            return True
        return False

    def discard_if_current(self, session_id: str) -> bool:
        """Drop a chat without archiving it WHERE it is active, whoever holds
        it; False when it is not active anywhere (the caller archives or
        deletes it by id instead)."""
        with self._lock:
            path = self._current_of(session_id)
            if path is None:
                return False
            path.unlink(missing_ok=True)
            return True
