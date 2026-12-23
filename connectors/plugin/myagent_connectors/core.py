"""The seam between a connector and the agent engine.

This replaces the HTTP client the connectors used when they were a separate
server. It keeps the same shape on purpose — the connectors hold it as
``self.client`` and call ``chat`` / ``reset_session`` — so the channel code did
not have to change when the transport went away.

Calling the engine directly rather than looping back over HTTP: a loopback
request would have to carry MYAGENT_API_KEY to get past our own middleware (a
secret the process already *is*), and would add a socket, a JSON round-trip and
a second timeout for no isolation in return.
"""
from __future__ import annotations

import asyncio
import logging

from app import config as app_config
from app import speech
from app.engine.agent_router import AUTO, resolve_auto
from app.engine.channel_turn import run_channel_turn
try:
    from app.engine.jobs import reply_address
except ImportError:   # core and plugin are installed separately
    reply_address = None
try:
    from app.engine.channel_turn import channel_skills
except ImportError:   # a core without skills a person starts with /name
    channel_skills = None
from app.engine.default_model import resolve_default
from app.engine.executor import AgentExecutor, resolve_model_for_agent
from app.models import CHAT_KIND, Agent, ChatRequest, ModelConfig

from myagent_connectors import config

log = logging.getLogger("connectors.core")


def collect_resources(trace) -> list[dict]:
    """Files the turn delivered through the resource channel — walked
    RECURSIVELY through sub-agent traces, so a page master delegated to
    another agent still reaches the Telegram user. Mirrors the UI's
    collectDelivered (ui/lib/chat-turn.js); dedup by path, document order.
    Reads `resources` only: a step's `sources` are citations the web chat
    lists, never files to send. A VIEW (`view`: the current look of a screen)
    keeps its newest frame only, like the web chat: a Telegram user does not
    want twenty pictures of one desktop either."""
    out: list[dict] = []
    seen: set = set()
    slot_at: dict[str, int] = {}

    def walk(steps):
        for s in steps or []:
            for r in (s.get("resources") or []):
                path = r.get("path") if isinstance(r, dict) else None
                if not path or path in seen:
                    continue
                seen.add(path)
                slot = r.get("view")
                if slot and slot in slot_at:
                    out[slot_at[slot]] = r
                else:
                    if slot:
                        slot_at[slot] = len(out)
                    out.append(r)
            sub = s.get("sub_trace")
            if isinstance(sub, dict):
                walk(sub.get("steps"))

    if isinstance(trace, dict):
        walk(trace.get("steps"))
    return out


class CoreClient:
    """Drives agent turns on channel-scoped sessions.

    ``state`` is the FastAPI ``app.state``: read at call time, never cached, so
    it does not matter that the plugin is registered before some services are
    put there.
    """

    def __init__(self, state, semaphore: asyncio.Semaphore | None = None):
        self._state = state
        # Shared across every binding: the point is to bound total load on the
        # model, not per-bot fairness.
        self._turns = semaphore or asyncio.Semaphore(config.MAX_CONCURRENT_TURNS)

    async def chat(self, agent_id: str, message: str, session_id: str,
                   attachments: list[dict] | None = None,
                   source: str | None = None,
                   sender_id: str = "", sender_username: str = "",
                   sender_name: str = "",
                   transcribed: bool = False,
                   spoken: bool = False,
                   origin: dict | None = None) -> tuple[str, list[dict]]:
        """Run one agent turn; return ``(reply text, delivered resources)``.

        The resources are the files the turn flagged for the user (the
        resource channel, ``app/tools/resources.py``): the transport decides
        what to do with them — Telegram sends them as photos/documents, a
        voice satellite has nothing to show and skips them (they stay visible
        in the channel session from the web UI).

        ``sender_*`` is whatever the transport knows about who wrote (id,
        @username, display name); it is resolved against the address book here
        — the one place that has both the transport data and the services —
        into the ``ChatRequest.sender`` provenance line the model sees.

        ``transcribed`` says the message arrived as SPEECH and is a machine
        transcription (satellite /listen, Telegram voice note): the executor
        adds a turn-scoped system note so a garbled transcript earns a short
        "please repeat" instead of a best guess. ``spoken`` says the reply
        will be read aloud (a voice satellite): the executor tells the model.

        Raises on failure (a bad agent id, a model that is down, a turn that
        exceeds CHAT_TIMEOUT); the caller turns that into a message to the user.

        ``origin`` ({"binding_id", "chat_id"}) is where the report of a
        background job launched in this turn is delivered: the session id alone
        does not say which bot and which chat it belongs to.
        """
        state = self._state
        sender = ""
        # getattr, not an import: services.py imports this module, and the
        # attribute is only there once register() completed.
        svc = getattr(state, "connectors", None)
        if svc is not None and (sender_id or sender_username or sender_name):
            try:
                sender = svc.sender_display(source or "", sender_id,
                                            sender_username, sender_name)
            except Exception as e:
                log.warning("sender lookup failed: %s", e)  # provenance is best-effort
        req = ChatRequest(
            agent_id=agent_id,
            message=message,
            session_id=session_id,
            attachments=attachments or [],
            source=source,
            sender=sender or None,
            transcribed=transcribed,
            spoken=spoken,
        )
        override = self.model_override(session_id)
        if override and state.stores.models.get(override) is None:
            # Deleted since it was picked. The web chat refuses such a turn with
            # a readable error, but here the person would only ever see the
            # generic failure, with no way to learn why: drop the pick instead,
            # so the chat answers again and /model shows the default.
            log.warning("%s: model '%s' chosen with /model no longer exists, "
                        "back to the default", session_id, override)
            await self.set_model_override(session_id, agent_id, None)
            override = ""
        async with self._turns:
            if agent_id == AUTO:
                # A binding on "auto": pick the agent per message, with the
                # channel session's last-used agent as hint and fallback. Read
                # outside the session lock — only agent_id is consulted, and
                # run_channel_turn re-reads under the lock anyway.
                session = await asyncio.to_thread(
                    state.named_sessions.get, session_id, agent_id)
                agent_id, note = await resolve_auto(
                    agent_id, message, session, state.stores, state.tool_registry,
                    model_override=override or None)
                req.agent_id = agent_id
                req.agent_auto = True
                if note:
                    log.info("%s: %s", session_id, note)
            executor = await AgentExecutor.create_for_agent(
                agent_id, state.tool_registry, state.stores,
                model_override=override or None, spoken=spoken)
            # A core older than background jobs has no reply address.
            extra = ({"reply_to": reply_address("named", session_id, origin)}
                     if reply_address is not None else {})
            response = await asyncio.wait_for(
                run_channel_turn(req, state.named_sessions, executor, **extra),
                timeout=config.CHAT_TIMEOUT,
            )
        return response.reply, collect_resources(response.trace)

    async def transcribe(self, content: bytes, name: str,
                         language: str | None = None) -> str:
        """Transcribe a voice message: the server's one speech-to-text path
        (``app.speech``), which the chat's microphone uses too. "" when no
        speech was recognized."""
        return await speech.transcribe(self._state.tool_registry, content, name,
                                       language)

    def last_activity(self, session_id: str) -> str:
        """When a channel session last moved (``updated_at``), "" if it does not
        exist. Turns and notifications both count: either way that is where the
        conversation is. Lets the recipient lookup prefer the bot a person
        already talks to."""
        named = getattr(self._state, "named_sessions", None)
        if named is None or not session_id or not named.exists(session_id):
            return ""
        return named.get(session_id).get("updated_at") or ""

    # ------------------------------------------------------ model override
    # The channel twin of the web chat's model selector, driven by /model. It
    # lives on the channel SESSION under the key the web chat uses, so it is
    # temporary in the same way: /reset starts a fresh session and the chat is
    # back on the default. Like the web pick, it wins over the agent's own
    # model too (resolve_model_for_agent: default < agent's model < pick).

    def skills(self, agent_id: str) -> list:
        """The skills a person may start with /name from a bot bound to
        ``agent_id``: those its turn would run. For the bot's command menu."""
        if channel_skills is None:
            return []
        return channel_skills(self._state.stores, self._state.tool_registry, agent_id)

    def chat_models(self) -> list[ModelConfig]:
        """The models a chat may be switched to, in a stable order (the
        numbers /model prints are positions in this list)."""
        out = []
        for data in self._state.stores.models.list_all():
            try:
                cfg = ModelConfig(**data)
            except Exception:
                continue
            if cfg.kind == CHAT_KIND:
                out.append(cfg)
        return out

    def model_override(self, session_id: str) -> str:
        named = self._state.named_sessions
        if not named.exists(session_id):
            return ""
        return named.get(session_id).get("model_override") or ""

    async def set_model_override(self, session_id: str, agent_id: str,
                                 model_id: str | None) -> None:
        """Pin ``model_id`` on this chat, or clear the pin (None). Under the
        session lock: a turn in flight would otherwise save over it."""
        named = self._state.named_sessions
        async with named.lock(session_id):
            if not model_id and not named.exists(session_id):
                return  # nothing to clear, and no empty session file to create
            session = await asyncio.to_thread(named.get, session_id, agent_id)
            if model_id:
                session["model_override"] = model_id
            else:
                session.pop("model_override", None)
            await asyncio.to_thread(named.save, session_id, session)

    async def effective_model(self, agent_id: str,
                              session_id: str) -> tuple[ModelConfig | None, bool]:
        """Which model answers the next message here, and whether the agent
        fixes a model of its own (what answers when there is no /model pick).

        A binding on "auto" picks the agent per message: the chat's last-used
        agent is the best guess, the plain default model the fallback."""
        state = self._state
        override = self.model_override(session_id) or None
        if agent_id == AUTO and state.named_sessions.exists(session_id):
            agent_id = state.named_sessions.get(session_id).get("agent_id") or ""
        agent_data = state.stores.agents.get(agent_id) if agent_id else None
        try:
            if agent_data is not None:
                agent = Agent(**agent_data)
                cfg, _ = await resolve_model_for_agent(agent, state.stores, override)
                return cfg, agent.model_id not in ("", "default")
            if override and (data := state.stores.models.get(override)):
                return ModelConfig(**data), False
            cfg, _ = await resolve_default(
                state.stores.models, app_config.settings.default_model_id)
            return cfg, False
        except Exception as e:  # no reachable model, a deleted pick...
            log.info("%s: effective model unknown: %s", session_id, e)
            return None, False

    async def reset_session(self, session_id: str) -> bool:
        """Clear a channel conversation, parking the old log in the web history
        (same thing DELETE /api/chat/sessions/{id} does)."""
        try:
            await self._state.named_sessions.archive_and_reset(session_id)
        except Exception as e:
            log.warning("reset of session %s failed: %s", session_id, e)
            return False
        return True
