"""The chat pages open right now, and how they hear of what others do.

A chat can be open on several devices: a phone that entered the chat of a
browser tab (``?slot=``, :mod:`app.routers.chat_scope`), two windows on the web
UI's. Each page keeps one WebSocket (``/api/chat/presence``) and is told when
something happened in its chat that it did not do itself; it then reads the
chat again and follows the turn, through the same routes as a page that loads.
The same line carries the calls to the tools a page lends to the others: the
browser tab of a PC, used by a turn written on the phone.

Pages are tied to a SLOT, not to a session: "new chat" on one of them changes
the session, and the others follow.

A WebSocket and not one more event stream: browsers allow about six HTTP/1.1
connections per address, and every open tab would hold one.
"""
from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Callable

from app.engine.device_tools import DeviceCalls, DeviceTools
from app.engine.live import LiveRun
from app.models import DeviceDeclaration

log = logging.getLogger(__name__)


class Page:
    """One open page: the slot whose chat it shows, and its outbox."""

    def __init__(self, slot: str, page_id: str):
        self.slot = slot
        self.id = page_id
        self.outbox: asyncio.Queue[dict] = asyncio.Queue()
        # The tools it lends to the turns the OTHER pages of its slot start,
        # when its user allowed it there: a browser tab, a screen.
        self.device: DeviceDeclaration | None = None
        self.gone = asyncio.Event()


class Presence:
    def __init__(self, slot_of: Callable[[str], str | None], calls: DeviceCalls):
        self._calls = calls
        # Which slot holds a session (SessionStore.slot_of): it reads files.
        self._slot_of = slot_of
        self._pages: set[Page] = set()
        # The loop keeps only weak references to its tasks.
        self._tasks: set[asyncio.Task] = set()

    def slots(self) -> set[str]:
        """The slots with a page open on them."""
        return {page.slot for page in self._pages}

    def visited(self, slot: str, by: str) -> bool:
        """Whether a page other than ``by`` is open on that slot."""
        return any(page.slot == slot and page.id != by for page in self._pages)

    def join(self, page: Page) -> None:
        new = page.slot not in self.slots()
        self._pages.add(page)
        if new:
            self._slots_changed(page)

    def leave(self, page: Page) -> None:
        self._pages.discard(page)
        page.gone.set()
        self.lend(page, None)
        if page.slot not in self.slots():
            self._slots_changed(page)

    def _slots_changed(self, cause: Page) -> None:
        """The history of every other page says which chats are open."""
        for page in self._pages:
            if page is not cause:
                page.outbox.put_nowait({"type": "slots"})

    def lend(self, page: Page, device: DeviceDeclaration | None) -> None:
        """What the page lends from now on; its slot hears when that changes."""
        device = device if device and device.tools else None
        if device == page.device:
            return
        page.device = device
        for other in self._pages:
            if other.slot == page.slot and other is not page:
                other.outbox.put_nowait({"type": "lent", "lent": self.lent_to(other)})

    def _lenders(self, slot: str, page_id: str) -> list[Page]:
        return [page for page in self._pages
                if page.slot == slot and page.device and page.id != page_id]

    def lent_to(self, page: Page) -> list[str]:
        """The tools of the other pages that a turn of this one gets."""
        return [tool.name for lender in self._lenders(page.slot, page.id)
                for tool in lender.device.tools]

    def devices(self, slot: str, by: str) -> list[DeviceTools]:
        """The devices lent to a turn that page ``by`` starts in ``slot``."""
        return [DeviceTools([tool.model_dump() for tool in page.device.tools],
                            partial(self._call, slot, page.id), page.device.replaces)
                for page in self._lenders(slot, by)]

    async def _call(self, slot: str, page_id: str, tool: str, arguments: dict) -> dict:
        """Run a tool on that page: asked on its own line, so no other page
        sees the call. Looked up now, because a page that lost its line for a
        moment is back under the same name, and may lend nothing any more."""
        page = next((p for p in self._lenders(slot, "") if p.id == page_id), None)
        if page is None:
            raise ConnectionError("the page is gone, or lends nothing any more")
        answer = asyncio.create_task(
            self._calls.ask(page.outbox.put_nowait, page.device.id, tool, arguments))
        gone = asyncio.create_task(page.gone.wait())
        try:
            await asyncio.wait({answer, gone}, return_when=asyncio.FIRST_COMPLETED)
            if not answer.done():
                raise ConnectionError("the page closed during the call")
            return answer.result()
        finally:
            answer.cancel()
            gone.cancel()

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
