"""Voice-satellite connector — a small speaker/mic device (PC, Raspberry) on
the LAN, running the standalone client in the repo's ``satellite/`` folder.

A Device channel with a voice (``channels/remote_device.py``): the tools, the
Test button and the HTTP calls are the Device's. What this adds is the speech.
Inbound speech arrives on the plugin's ``POST /api/connectors/inbound/{binding_id}``
route (audio is transcribed server-side, then ``ask()`` below runs the turn)
and the agent's reply travels back **in the same HTTP response** — a voice
exchange must not race a push. Outbound (``send()``, what notify_user ends up
calling) POSTs to the device's ``/say`` endpoint, which speaks the text.
Every direction shares one credential: the binding token.
"""
from __future__ import annotations

import logging

from app.storage.sessions import now_iso
from myagent_connectors.channels.remote_device import DeviceConnector

log = logging.getLogger("connectors.satellite")


class SatelliteConnector(DeviceConnector):
    type = "satellite"

    def serves(self, agent) -> bool:
        """A satellite is the user's own machine, like the chat page: its
        tools go to every agent with device tools (``Agent.device_tools``)."""
        return agent.device_tools

    # -------------------------------------------------------------- outbound
    async def send(self, chat_id, text: str) -> bool:
        """Speak ``text`` on the device (notify_user's delivery path).

        ``chat_id`` is part of the BaseConnector contract but the device IS
        the chat — one satellite, one conversation (chat_id ≡ binding id, see
        ``ask()``) — so it plays no routing role here."""
        try:
            await self._device_call("POST", "/say", {"text": text})
        except Exception as e:
            # Already redacted by _device_call; best-effort by contract, so a
            # failure is recorded in the status, never raised.
            self.status.errors += 1
            self.status.detail = str(e)
            log.warning("say failed (%s): %s", self.binding.id, self.status.detail)
            return False
        self.status.errors = 0
        self.status.messages += 1
        self.status.last_update = now_iso()
        return True

    # ------------------------------------------------- remote configuration
    # A voice device has settings only it can know are wrong — the silence
    # threshold against this room, which voice, which language is spoken here —
    # and they used to be reachable only by ssh'ing to the device and editing
    # config.json. These three methods put that file behind the binding form.
    # They are a second door onto it, not a replacement: the device reads the
    # same file at startup and runs on it with no server in sight.
    async def device_config(self) -> dict:
        """The device's current settings (GET /config). The device never
        returns the shared key, so nothing here needs masking."""
        return await self._device_call("GET", "/config")

    async def device_config_update(self, patch: dict) -> dict:
        """Write settings to the device (PUT /config). Only what the device
        declares writable is applied — it enforces that, not us: the pairing
        fields are refused there, where the file is."""
        return await self._device_call("PUT", "/config", patch)

    async def install_voice(self, name: str, use: bool = True) -> dict:
        """Ask the device to download a Piper voice. Returns as soon as the
        download STARTS (a voice is tens of MB): the caller polls
        ``device_config()['voice_install']`` for the outcome."""
        return await self._device_call("POST", "/voices/install",
                                      {"name": name, "use": use})

    # --------------------------------------------------------------- inbound
    async def ask(self, text: str, sender_name: str = "",
                  transcribed: bool = False) -> str:
        """One spoken exchange: run the agent turn and RETURN the reply — the
        device is waiting on it in the inbound HTTP response.

        ``transcribed`` distinguishes the device's two inputs — /listen (speech,
        True) from the page's text box (typed, False): only a transcript may
        carry recognition errors worth a "please repeat".

        chat_id ≡ binding id: the device has exactly one conversation, and an
        address-book contact reaches it with ``handles["satellite"] = binding
        id``, so notify_user's session append (``session_id_for(handle)``)
        lands in this same session. ``sender_id`` is the binding id too, which
        makes the provenance line resolve to that contact's name when one
        exists ("[Cucina via Satellite]")."""
        chat_key = self.binding.id
        if chat_key in self._busy:
            # Spoken back by the device — same wording the other channels use.
            return "⏳ Still working on your previous message…"
        self._busy.add(chat_key)
        try:
            # The built-in commands too (/reset, /help): they are the same
            # conversation, and the device's Reset button sends "/reset" here
            # exactly as a Telegram user types it. Inside the busy guard so a
            # reset cannot land in the middle of a turn it would half-erase.
            handled = await self._handle_command(chat_key, text)
            if handled is not None:
                return handled
            sid = self.session_id_for(chat_key)
            # Delivered files are deliberately dropped: this is a speaker —
            # the spoken reply already names them, and the channel session
            # keeps them visible from the web UI. (send_file stays at the
            # base's "not supported" default for the same reason.)
            reply, _resources = await self.client.chat(
                self.binding.agent_id, text, sid,
                source=self.type,
                sender_id=chat_key,
                sender_name=sender_name or self.binding.name,
                transcribed=transcribed, spoken=True,
                origin={"binding_id": self.binding.id, "chat_id": chat_key})
        finally:
            self._busy.discard(chat_key)
        self.status.messages += 1
        self.status.last_update = now_iso()
        return reply or ""
