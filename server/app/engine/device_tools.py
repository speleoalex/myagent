"""Tools that run on the user's device.

A device declares the tools it can run, and the turn adds them to the model's.
A device tool means "there, on that device": the screen, the position, the
camera, a command. The server never learns what one does. It knows three
messages: the device declares, the server calls, the device answers.

Two kinds of device. The chat page declares its tools with the message that
opens a turn, and only that turn gets them, if the agent has device tools. A
device of the connectors plugin is always reachable, so its tools go to every
turn of the agents its channel serves (``remote_devices``): a satellite serves
the agents with device tools, a Device channel the agents it names. A tool
declared ``attended`` is left out of the unattended turns (a wake, and the
sub-agents and jobs it starts): one that acts on a screen does it only while
somebody is watching.

How a call travels belongs to whoever builds the ``DeviceTools``, which is
handed the function that carries it. ``DeviceCalls`` is that function for the
web chat: an event on the turn's stream, answered by a POST. For a device of
the connectors plugin it is an HTTP call to the device.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import uuid
from typing import Awaitable, Callable, Iterable

from app.mcp.naming import clean_text, sanitize_schema, truncate_description
from app.storage.attachments import store_resource, store_view
from app.tools import resources as resource_channel

log = logging.getLogger(__name__)

# The tools answer on their own (consent was given when the user switched them
# on), so a minute covers the slowest one: a first GPS fix.
CALL_TIMEOUT = 60.0
# Guards against a device gone wrong, not design limits.
RESULT_LIMIT = 4000
IMAGE_LIMIT = 8 * 1024 * 1024
_IMAGE_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

Carrier = Callable[[str, dict], Awaitable[dict]]


class DeviceTools:
    """The device of one turn: what it declared and the way to call it."""

    def __init__(self, declared: list[dict], carry: Carrier, replaces: Iterable[str] = ()):
        # Third-party text on its way to the prompt: the same cleaning an MCP
        # server's definitions get.
        self._definitions = [{
            "id": tool["name"],
            "name": tool["name"],
            "description": truncate_description(tool.get("description")),
            "parameters": sanitize_schema(tool.get("parameters")),
            "returns": tool.get("returns"),
            "attended": bool(tool.get("attended")),
        } for tool in declared]
        # A tool whose picture is a VIEW (the current look of a screen, not a
        # result): its frames supersede each other in the chat, so it emits a
        # view marker and the turn keeps only the newest one.
        self._views = {tool["name"] for tool in declared if tool.get("view")}
        self._carry = carry
        self.replaces = frozenset(replaces)

    def definitions(self) -> list[dict]:
        return list(self._definitions)

    async def call(self, name: str, arguments: dict) -> str:
        """Run one tool on the device. Never raises, like ToolRegistry.execute:
        the turn feeds the string back to the model as it is."""
        try:
            answer = await self._carry(name, arguments)
        except asyncio.TimeoutError:
            return "ERROR: no answer"
        except Exception as e:
            log.warning("device tool '%s' failed: %s", name, e)
            return "ERROR: the device could not be reached"
        return _result_text(name, answer, name in self._views)


class DeviceCalls:
    """The web chat's carrier: calls waiting for a browser's answer."""

    def __init__(self):
        self._waiting: dict[str, asyncio.Future] = {}

    async def ask(self, emit: Callable[[dict], None], device_id: str,
                  tool: str, arguments: dict) -> dict:
        """Put the call on the turn's stream and wait for the POST."""
        call_id = uuid.uuid4().hex
        answer = asyncio.get_running_loop().create_future()
        self._waiting[call_id] = answer
        event = {"type": "device_call", "data": {
            "id": call_id, "device": device_id, "tool": tool,
            "arguments": arguments, "open": True}}
        emit(event)
        try:
            return await asyncio.wait_for(answer, CALL_TIMEOUT)
        finally:
            self._waiting.pop(call_id, None)
            # The run keeps its events to replay them to a client that
            # reconnects: that client must not answer a call already closed.
            event["data"]["open"] = False

    def answer(self, call_id: str, payload: dict) -> bool:
        """Deliver a device's answer. False when nobody is waiting for it."""
        waiting = self._waiting.get(call_id)
        if waiting is None or waiting.done():
            return False
        waiting.set_result(payload)
        return True


async def remote_devices(state, agent) -> list[DeviceTools]:
    """The always-reachable devices (the connectors plugin's) that offer their
    tools to ``agent``. Who gets them is the channel's rule, decided before
    the device is asked: an offline device delays only the agents it serves.

    Empty without the plugin, and never raises: it runs while a turn's tools
    are being built. Read at call time, because the plugin registers itself
    into app state after the core."""
    services = getattr(state, "connectors", None)
    provider = getattr(services, "devices", None)
    if provider is None:
        return []
    try:
        return await provider(agent)
    except Exception as e:
        log.warning("could not list the remote devices: %s", e)
        return []


def _result_text(tool: str, answer: dict, view: bool = False) -> str:
    """What the model reads: the outcome first, then the datum."""
    error = clean_text(answer.get("error"), 200)
    if error:
        return f"ERROR: {error}"
    # "[[" opens a resource marker: a device must not be able to write one.
    text = clean_text(answer.get("result"), RESULT_LIMIT).replace("[[", "[ [")
    if answer.get("image"):
        return _image_result(tool, answer["image"], text or "OK", view)
    return text or "OK"


def _image_result(tool: str, data_uri: str, outcome: str, view: bool = False) -> str:
    """Store the picture and hand it to the resource channel: the user sees
    what the device sent, the turn shows it to the model, after ``outcome``
    (the device's own, as for a text answer: a desktop's typing that shows
    nowhere is no OK).

    ``view``: the picture is the current look of the device (its screen), and
    the next one replaces it — a view marker, which the chat shows once and
    the turn keeps the newest of."""
    header, _, encoded = data_uri.partition(",")
    mime = header[5:].split(";", 1)[0] if header.startswith("data:") else ""
    if mime not in _IMAGE_EXT or len(encoded) > IMAGE_LIMIT * 4 // 3:
        return "ERROR: the device sent no usable image"
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return "ERROR: the device sent no usable image"
    path = (store_view if view else store_resource)(raw, tool + _IMAGE_EXT[mime], "image")
    if not path:
        return "ERROR: the image could not be stored"
    stamp = resource_channel.view_marker(path, mime, tool) if view else resource_channel.marker(path, mime, tool)
    return outcome + "\n" + stamp
