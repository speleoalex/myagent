"""Which active chat a request is about.

The web UI's active chat used to be one per installation (``current.json``).
It is one per CLIENT now: the browser extension's side panel keeps a chat of
its own (#/chat?slot=<name>), so opening it never takes the conversation in a
MyAgent tab with it: no shared turns, no 409 from the other window, no "new
chat" archiving what the other was writing.

The client names its chat with ``slot``: a short token it generates and keeps.
No slot is the web UI's chat, so every existing caller keeps working
unchanged, and a slot's chat is otherwise an ordinary one: same storage, same
history (it lands there when the slot starts a new chat), same tools.
"""
from __future__ import annotations

from fastapi import HTTPException, Query

from app.ids import is_valid_slot


def chat_slot(slot: str = Query("")) -> str:
    """FastAPI dependency: the requested slot, or 400.

    A slot becomes part of a file name (``current-<slot>.json``), so the
    charset is checked here, once, for both routers that take one."""
    if slot and not is_valid_slot(slot):
        raise HTTPException(400, "invalid slot")
    return slot
