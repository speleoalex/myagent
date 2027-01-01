"""The WebSocket of an open chat page (app/engine/presence.py).

The page says ``{"type": "hello", "key", "slot", "page", "device"}`` and gets
``state``: which chat its slot holds, when it changed last, whether a turn is
running, which tools the other pages lend it. ``device`` is what it lends itself
(as in ChatRequest). It says hello again to change that, or to ask for the state
again. Then the server speaks: ``changed``, ``slots``, ``lent``, and
``device_call``, answered with POST /api/chat/device-result like the others.

The middlewares of server/main.py see HTTP only: the name, the origin and the
key are checked HERE, and nothing is sent before all three.
"""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app import config
from app.engine.presence import Page
from app.ids import is_valid_slot
from app.models import DeviceDeclaration

router = APIRouter()

#: How long a connection may stay silent before it says who it is.
HELLO_TIMEOUT_S = 10
#: The close code of a wrong key: the page stops trying.
WRONG_KEY = 4401


def _origin_allowed(ws: WebSocket) -> bool:
    """CORS does not cover WebSockets: without this, any page the user visits
    could open one to localhost. No Origin = not a browser. The host alone is
    compared: behind a TLS proxy the server does not know its own scheme."""
    origin = ws.headers.get("origin")
    if origin is None or origin in config.CORS_ORIGINS or "*" in config.CORS_ORIGINS:
        return True
    return urlsplit(origin).netloc.lower() == ws.headers.get("host", "").lower()


async def _hello(ws: WebSocket) -> dict | None:
    """The next hello; None for anything else."""
    try:
        message = json.loads(await ws.receive_text())
    except (ValueError, KeyError):      # not JSON, or a binary frame
        return None
    return message if isinstance(message, dict) and message.get("type") == "hello" else None


def _device(hello: dict) -> DeviceDeclaration | None:
    try:
        return DeviceDeclaration.model_validate(hello.get("device"))
    except ValidationError:             # none, or not one
        return None


async def _state(ws: WebSocket, page: Page) -> dict:
    state = ws.app.state
    session = await asyncio.to_thread(state.sessions.get_current, page.slot)
    return {"type": "state", "chat": session["id"], "updated_at": session.get("updated_at", ""),
            "active": state.live.is_active(session["id"]),
            "lent": state.presence.lent_to(page)}


@router.websocket("/presence")
async def chat_presence(ws: WebSocket) -> None:
    if not config.host_allowed(ws.headers.get("host", "")) or not _origin_allowed(ws):
        await ws.close()                # before accept: the handshake gets a 403
        return
    await ws.accept()
    try:
        hello = await asyncio.wait_for(_hello(ws), HELLO_TIMEOUT_S)
    except (asyncio.TimeoutError, WebSocketDisconnect):
        hello = None
    if hello is None:
        await _close(ws, 1008)
        return
    if not config.api_key_matches(str(hello.get("key") or "")):
        await _close(ws, WRONG_KEY)
        return
    slot = str(hello.get("slot") or "")
    if slot and not is_valid_slot(slot):
        await _close(ws, 1008)
        return

    page = Page(slot, str(hello.get("page") or "")[:64])
    presence = ws.app.state.presence
    # Joined first: a change that lands while the state is read is not missed.
    presence.join(page)
    sender = asyncio.create_task(_send(ws, page))
    try:
        while hello is not None:
            presence.lend(page, _device(hello))
            page.outbox.put_nowait(await _state(ws, page))
            hello = await _hello(ws)
        await _close(ws, 1008)
    except WebSocketDisconnect:
        pass
    finally:
        presence.leave(page)
        sender.cancel()


async def _send(ws: WebSocket, page: Page) -> None:
    """The one writer of this connection."""
    try:
        while True:
            await ws.send_json(await page.outbox.get())
    except (WebSocketDisconnect, RuntimeError):
        pass                            # gone: the reader sees it too


async def _close(ws: WebSocket, code: int) -> None:
    try:
        await ws.close(code)
    except (WebSocketDisconnect, RuntimeError):
        pass                            # it left first
