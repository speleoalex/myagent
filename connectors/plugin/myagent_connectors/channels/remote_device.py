"""A device on the network that offers its own tools to agents.

The Device channel is this class and nothing else; the voice satellite is the
same device with a voice added (``channels/satellite``), the Desktop channel
the same device reached over VNC (``channels/desktop``). It lives here, not
in a channel folder, because channels are loaded from their folders under
names of their own: one could not import another.

WE call the device: ``GET /tools`` lists what it offers, ``POST /tool`` runs
one, ``GET /health`` answers the form's Test button. Every request carries
the binding token as a Bearer key, and that key is the device's only
credential.

There is no poll loop, so ``start()`` returns immediately (the manager's
runner task simply finishes); the connector stays registered and reachable
through ``manager.get_connector()``.
"""
from __future__ import annotations

import logging
import re
import time

import httpx

from app.engine.device_tools import DeviceTools
from myagent_connectors.channels.base import BaseConnector, Unreachable, redact

log = logging.getLogger("connectors.device")

# The device is on the LAN: it answers within a couple of seconds or not at all.
HTTP_TIMEOUT = 10.0
# Every turn of an agent the device serves asks for the list, so it is kept
# this long. A device that does not answer within LIST_TIMEOUT offers nothing
# for that long: an offline device delays a turn once a minute at most.
TOOLS_TTL = 60.0
LIST_TIMEOUT = 3.0
# A satellite bounds a tool at 60 s (satellite.py TOOL_TIMEOUT).
TOOL_TIMEOUT = 75.0
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class DeviceConnector(BaseConnector):
    type = "device"
    # The last answer of GET /tools and when it came (rebound, never mutated).
    _tools: list = []
    _tools_at = float("-inf")

    # ------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        # No blocking health probe: the device may be off, and at boot the
        # network may not be up yet (same reasoning as Telegram's retry).
        self.status.state = "running"
        self.status.detail = self.binding.url or "no device URL"

    async def stop(self) -> None:
        self.status.state = "stopped"

    # ---------------------------------------------------------- device tools
    def serves(self, agent) -> bool:
        """Whether ``agent`` gets this device's tools: the agents the channel
        names (``Binding.agents``)."""
        return agent.id in self.binding.agents

    async def device(self, agent) -> DeviceTools | None:
        """The device's tools for ``agent``, named after the binding
        (``vaio_screenshot``): the model has to know WHICH machine it is
        looking at, and two devices must not collide. Asked of the device only
        for an agent it serves, so an offline device delays no one else."""
        if not self.serves(agent):
            return None
        offered = await self._offered_tools()
        prefix = re.sub(r"[^a-z0-9_]", "_", self.binding.id.lower())
        if not prefix[:1].isalpha():
            prefix = "device_" + prefix
        where = self.binding.name or self.binding.id
        declared = [dict(tool, name=f"{prefix}_{tool['name']}",
                         description=f"On {where}: {tool.get('description') or ''}")
                    for tool in offered
                    if isinstance(tool, dict) and _TOOL_NAME.match(f"{prefix}_{tool.get('name')}")]
        if not declared:
            return None

        async def carry(name: str, arguments: dict) -> dict:
            return await self._run_tool(name[len(prefix) + 1:], arguments)

        return DeviceTools(declared, carry)

    async def _run_tool(self, name: str, arguments: dict) -> dict:
        """Run one of the device's tools, under its own name. The transport is
        all a subclass changes (the Desktop channel speaks VNC): who gets the
        tools and how they are named stay here."""
        return await self._device_call(
            "POST", "/tool", {"name": name, "arguments": arguments}, timeout=TOOL_TIMEOUT)

    async def _offered_tools(self) -> list:
        if not self.binding.url:
            return []
        if time.monotonic() - self._tools_at < TOOLS_TTL:
            return self._tools
        try:
            tools = (await self._device_call("GET", "/tools", timeout=LIST_TIMEOUT)).get("tools")
        except Exception as e:
            # Off, asleep, or a satellite older than device tools (404).
            log.info("no device tools from %s: %s", self.binding.id, e)
            tools = []
        self._tools = tools if isinstance(tools, list) else []
        self._tools_at = time.monotonic()
        return self._tools

    # ------------------------------------------------------------------ HTTP
    async def verify(self) -> dict:
        """Probe the device's /health — what the UI's test button calls."""
        data = await self._device_call("GET", "/health")
        return {"name": data.get("name", "")}

    def _unreachable(self, e: Exception) -> Unreachable:
        """A device on a LAN is off, moved or asleep more often than it is
        misconfigured, so the message leads with the address that was tried —
        httpx's own text ("All connection attempts failed") names neither the
        host nor the port."""
        detail = redact(str(e), self.binding.token) or type(e).__name__
        return Unreachable(f"cannot reach the device at {self.binding.url}: "
                           f"{detail}")

    async def _device_call(self, method: str, path: str,
                           payload: dict | None = None,
                           timeout: float = HTTP_TIMEOUT) -> dict:
        """One place for the device HTTP calls, so every one of them fails the
        same legible way. Raises RuntimeError with the device's own message —
        the caller is a router that turns it into a 400 for a form to show."""
        if not self.binding.url:
            raise RuntimeError("no device URL configured")
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.request(
                    method, self.binding.url.rstrip("/") + path, json=payload,
                    headers={"Authorization": f"Bearer {self.binding.token}"})
        except httpx.TransportError as e:
            raise self._unreachable(e)
        except Exception as e:
            # The URL carries no secret, but the Authorization header does and
            # httpx errors can quote the request: redact defensively.
            raise RuntimeError(redact(str(e), self.binding.token))
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            detail = (data or {}).get("detail") or f"HTTP {r.status_code}"
            raise RuntimeError(f"{path} answered {r.status_code}: {detail}")
        return data or {}
