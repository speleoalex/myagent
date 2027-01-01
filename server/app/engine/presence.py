"""The chat pages open right now, and how they hear of what others do.

A chat can be open on several devices: a phone that entered the chat of a
browser tab (``?slot=``, :mod:`app.routers.chat_scope`), two windows on the web
UI's. Each page keeps one WebSocket (``/api/chat/presence``) and is told when
something happened in its chat that it did not do itself; it then reads the
chat again and follows the turn, through the same routes as a page that loads.

Pages are tied to a SLOT, not to a session: "new chat" on one of them changes
the session, and the others follow.

A WebSocket and not one more event stream: browsers allow about six HTTP/1.1
connections per address, and every open tab would hold one.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from app.engine.live import LiveRun

log = logging.getLogger(__name__)


class Page:
    """One open page: the slot whose chat it shows, and its outbox."""

    def __init__(self, slot: str, page_id: str):
        self.slot = slot
        self.id = page_id
        self.outbox: asyncio.Queue[dict] = asyncio.Queue()


class Presence:
    def __init__(self, slot_of: Callable[[str], str | None]):
        # Which slot holds a session (SessionStore.slot_of): it reads files.
        self._slot_of = slot_of
        self._pages: set[Page] = set()
        # The loop keeps only weak references to its tasks.
        self._tasks: set[asyncio.Task] = set()

    def slots(self) -> set[str]:
        """The slots with a page open on them."""
        return {page.slot for page in self._pages}

    def join(self, page: Page) -> None:
        new = page.slot not in self.slots()
        self._pages.add(page)
        if new:
            self._slots_changed(page)

    def leave(self, page: Page) -> None:
        self._pages.discard(page)
        if page.slot not in self.slots():
            self._slots_changed(page)

    def _slots_changed(self, cause: Page) -> None:
        """The history of every other page says which chats are open."""
        for page in self._pages:
            if page is not cause:
                page.outbox.put_nowait({"type": "slots"})

    def changed(self, slot: str | None, session_id: str, by: str = "") -> None:
        """The chat of ``slot`` is now ``session_id``, or that chat has a new
        turn or lost some. ``by`` is the page that did it, which knows."""
        for page in self._pages:
            if page.slot == slot and not (by and page.id == by):
                page.outbox.put_nowait({"type": "changed", "chat": session_id})

    def turn_started(self, run: LiveRun) -> None:
        """LiveRunManager's hook. It must not wait: whoever starts a run relies
        on nothing else running in between."""
        if run.kind != "chat" or not self._pages:
            return
        task = asyncio.create_task(self._tell_turn(run))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _tell_turn(self, run: LiveRun) -> None:
        slot = await asyncio.to_thread(self._slot_of, run.session_id)
        self.changed(slot, run.session_id, run.page)
