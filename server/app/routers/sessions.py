import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.engine.turn.history import is_scaffolding_message
from app.routers.chat_scope import chat_page, chat_slot, expect_chat
from app.routers.system import turns_in_flight
from app.storage.attachments import remove_chat_files

router = APIRouter()

#: How long deleting a chat waits for its stopped generation to finish writing.
#: For a temporary chat this is not what keeps it out of the history (the
#: store's lock does that): a file written later recreates its folder, and the
#: clean-up at start removes it.
END_WAIT_S = 10


class NewChatReq(BaseModel):
    agent_id: str = ""
    # A temporary chat: when it ends it leaves nothing (no history, no memory,
    # no trace, no files made for it). Only a new, empty chat can be one.
    temporary: bool = False
    # Refused (409) while another device has this slot's chat open: a client
    # that takes a slot left by a closed tab must not pull it from under it.
    if_unvisited: bool = False


async def _ended(run) -> None:
    """Wait for a stopped generation (None = there was none) to write its last."""
    if run is not None and run.task is not None:
        await asyncio.wait({run.task}, timeout=END_WAIT_S)


async def _replace_current(request: Request, replace, slot: str = ""):
    """Run ``replace`` (which ends the current chat and makes another one
    current) and return what it returns. When the chat ending is temporary,
    its generation and its jobs are stopped first, and its files deleted
    after. ``slot`` says whose "current": the web UI's, or a client's own."""
    state = request.app.state
    current = await asyncio.to_thread(state.sessions.get_current, slot)
    if not current.get("temporary"):
        return await asyncio.to_thread(replace)
    sid = current["id"]
    run = state.live.get(sid)
    await state.live.stop(sid)
    await state.jobs.stop_chat(sid)
    out = await asyncio.to_thread(replace)
    await _ended(run)
    await asyncio.to_thread(remove_chat_files, sid)
    return out


async def _tell_emptied(request: Request, slot: str | None) -> None:
    """The chat of ``slot`` was moved or deleted from elsewhere: the pages open
    on it, if any, go on with an empty one."""
    state = request.app.state
    if slot in state.presence.slots():
        session = await asyncio.to_thread(state.sessions.get_current, slot)
        state.presence.changed(slot, session["id"])


class ArchiveReq(BaseModel):
    ids: list[str]
    archived: bool = True


class RewindReq(BaseModel):
    # 0-based ordinal of the user message to rewind to; -1 = the last one.
    user_turn: int = -1
    # The chat the page shows, as in ChatRequest.
    chat_id: str | None = None


def _truncate_conversation(conversation: list[dict], keep_turns: int) -> list[dict]:
    """Cut the compact LLM history right before its ``keep_turns``-th real user
    turn, so a re-sent turn cannot see the answers being discarded.

    The stored history also holds tool scaffolding (results delivered as a user
    turn, '(used tool: ...)' markers, native tool messages), which are not turns
    — hence the shared predicate. When the history holds fewer real turns than
    the message log there is nothing to cut: the discarded turn never made it in
    (a chat stopped before 2026-12-10 recorded the message log only; a Stop now
    writes the question and the partial answer to the history too)."""
    seen = 0
    for i, m in enumerate(conversation):
        if m.get("role") != "user":
            continue
        if is_scaffolding_message("user", m.get("content"), m.get("tool_calls")):
            continue
        if seen == keep_turns:
            return conversation[:i]
        seen += 1
    return conversation


def _listing(state, slot: str) -> list[dict]:
    """Every chat but the web UI's current one and this client's own, newest
    first."""
    rows = (state.sessions.list_history() + state.sessions.list_slots(but=slot)
            + state.named_sessions.list_summaries())
    return sorted(rows, key=lambda row: row["updated_at"], reverse=True)


@router.get("")
async def list_sessions(request: Request, slot: str = Depends(chat_slot)):
    """List archived chats (newest first), plus every LIVE channel session:
    autonomous wakes AND connector conversations (Telegram, satellite, ...).
    None of those pass through "new chat", so they only reach the history when
    reset or rotated — a Telegram chat active minutes ago was invisible while
    an autonomous one was listed, for no reason beyond the prefix filter this
    used to pass (reported 2026-08-10). Their `channel`/`source` fields already
    feed the provenance badge, so no listing shape changes. ``running``: an answer
    is being written there now, by a chat left mid-turn or by a channel.
    ``connected``: a page is open on that slot now, so its chat can be entered;
    a slot left behind by a closed tab may pass to another tab at any time."""
    state = request.app.state
    rows = await asyncio.to_thread(lambda: state.archived_chats.mark(_listing(state, slot)))
    busy = {turn["session_id"] for turn in turns_in_flight(request.app)}
    connected = state.presence.slots()
    return [{**row, "running": row["id"] in busy,
             **({"connected": row["slot"] in connected} if "slot" in row else {})}
            for row in rows]


@router.post("/archive")
async def archive_sessions(req: ArchiveReq, request: Request,
                           slot: str = Depends(chat_slot)):
    """Put chats away from the list, or bring them back. They stay readable,
    searchable and resumable, and a new message brings one back by itself.
    Answers with the ids that changed; one that is not listed is skipped."""
    state = request.app.state
    changed = await asyncio.to_thread(
        lambda: state.archived_chats.set(_listing(state, slot), req.ids, req.archived))
    return {"changed": changed}


@router.get("/current")
async def get_current(request: Request, slot: str = Depends(chat_slot)):
    """The active chat of that client: the web UI's when no slot is named."""
    return request.app.state.sessions.get_current(slot)


@router.post("/current/rewind")
async def rewind_current(req: RewindReq, request: Request,
                         slot: str = Depends(chat_slot), page: str = Depends(chat_page)):
    """Drop a user turn and everything after it from the active chat, returning
    the removed message so the caller can send it again (regenerate) or send an
    edited version (edit prompt). The re-send goes through the normal chat
    endpoints, so this only rewinds state — it never runs the agent."""
    store = request.app.state.sessions
    session = store.get_current(slot)
    expect_chat(session, req.chat_id)
    if request.app.state.live.is_active(session["id"]):
        raise HTTPException(409, "A generation is already running for this chat")

    messages = session.get("messages", [])
    user_idx = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if not user_idx:
        raise HTTPException(400, "This chat has no user message to rewind to")
    turn = req.user_turn if req.user_turn >= 0 else len(user_idx) - 1
    if turn >= len(user_idx):
        raise HTTPException(404, f"No user turn {turn} in this chat")

    cut = user_idx[turn]
    removed = messages[cut]
    session["messages"] = messages[:cut]
    # Memory-enabled agents: the oldest turns may have been archived to deep
    # memory (spliced out of the compact history), so the ordinal in the
    # message log is offset by archived_user_turns. Rewinding to BEFORE the
    # archived boundary empties the history and this session's summary context
    # — the deep chunks stay: memory is not the transcript.
    mem = session.get("memory") or {}
    conv_turn = turn - mem.get("archived_user_turns", 0)
    if conv_turn >= 0:
        session["conversation"] = _truncate_conversation(
            session.get("conversation", []), conv_turn)
    else:
        session["conversation"] = []
        mem["context"] = []
        mem["archived_user_turns"] = turn
        session["memory"] = mem
    if turn == 0:
        session["title"] = ""  # nothing left to title the chat: the re-send will
    # Sessions carry full recursive traces and grow large: write off the loop.
    await asyncio.to_thread(store.save_current, session, slot)
    request.app.state.presence.changed(slot, session["id"], page)
    return {
        "ok": True,
        "message": {
            "text": removed.get("text") or "",
            "attachments": removed.get("attachments") or [],
            # A voice message regenerates as one: the model is told again
            # that the text may be misheard.
            "transcribed": bool(removed.get("transcribed")),
        },
        "session": session,
    }


@router.post("/new")
async def new_chat(req: NewChatReq, request: Request,
                   slot: str = Depends(chat_slot), page: str = Depends(chat_page)):
    """Archive the current chat and start a fresh one. A temporary chat is
    deleted instead of archived: this is also its "Close and delete"."""
    store = request.app.state.sessions
    if req.if_unvisited and request.app.state.presence.visited(slot, page):
        raise HTTPException(409, "This chat is open on another device")
    session = await _replace_current(
        request,
        lambda: store.new_chat(req.agent_id, temporary=req.temporary, slot=slot),
        slot)
    request.app.state.presence.changed(slot, session["id"], page)
    return session


@router.post("/current/keep")
async def keep_current(request: Request, slot: str = Depends(chat_slot),
                       page: str = Depends(chat_page)):
    """A temporary chat becomes an ordinary one ("Keep this chat"). Refused
    while it generates: the running turn holds the session with the flag
    still on, and its next write would put it back."""
    store = request.app.state.sessions
    if request.app.state.live.is_active(store.get_current(slot)["id"]):
        raise HTTPException(409, "A generation is already running for this chat")
    session = await asyncio.to_thread(store.keep_current, slot)
    request.app.state.presence.changed(slot, session["id"], page)
    return session


@router.post("/{session_id}/resume")
async def resume_session(session_id: str, request: Request,
                         slot: str = Depends(chat_slot), page: str = Depends(chat_page)):
    """Reopen an archived chat as the current one (keeps its original agent).
    For a client with a slot, as ITS current one: the web UI's chat stays as it
    was, which is the whole point of the slot."""
    store, presence = request.app.state.sessions, request.app.state.presence
    held_by = await asyncio.to_thread(store.slot_of, session_id)
    if store.exists(session_id) and not store.is_current(session_id):
        s = await _replace_current(request, lambda: store.resume(session_id, slot),
                                   slot)
    else:
        s = store.resume(session_id, slot)  # already current, or 404
    if s is None:
        raise HTTPException(404, "Session not found")
    presence.changed(slot, session_id, page)
    if held_by != slot:
        await _tell_emptied(request, held_by)
    return s


@router.post("/{session_id}/seen")
async def mark_seen(session_id: str, request: Request):
    """The chat was opened: what a background job reported there is seen."""
    return {"ok": await asyncio.to_thread(request.app.state.sessions.mark_seen, session_id)}


@router.get("/{session_id}")
async def get_session(session_id: str, request: Request):
    s = request.app.state.sessions.get(session_id)
    if s is None:
        # Any live channel session, not just the autonomous ones: whatever the
        # listing offers must be openable, or a row in the history is a dead
        # link. `exists()` gates it, so `get` (which would otherwise mint an
        # empty session) can never invent one.
        named = request.app.state.named_sessions
        if named.exists(session_id):
            s = await asyncio.to_thread(named.get, session_id)
    if s is None:
        raise HTTPException(404, "Session not found")
    return s


@router.delete("/{session_id}")
async def delete_session(session_id: str, request: Request,
                         slot: str = Depends(chat_slot)):
    store, live = request.app.state.sessions, request.app.state.live
    # Listed, so deletable: another client's slot holds it (see list_slots).
    in_slot = next((row["slot"] for row in store.list_slots(but=slot)
                    if row["id"] == session_id), None)
    if in_slot is not None or (store.exists(session_id) and not store.is_current(session_id)):
        # Left mid-turn: the turn's last write would bring the chat back.
        run = live.get(session_id)
        await live.stop(session_id)
        await _ended(run)
    if in_slot is not None and store.discard_if_current(session_id):
        await _tell_emptied(request, in_slot)
        return {"ok": True}
    if store.delete(session_id):
        return {"ok": True}
    named = request.app.state.named_sessions
    if named.exists(session_id):
        # A channel session (autonomous wake or connector chat) is a living
        # file: deleting it means archiving the log into the regular history
        # first — exactly what a connector /reset does — serialized on the
        # session lock so it can't race an in-flight turn. It is a full reset,
        # conversation included: the next inbound message starts fresh.
        existed, archived = await named.archive_and_reset(session_id)
        if existed:
            return {"ok": True, "archived": archived}
    raise HTTPException(404, "Session not found")
