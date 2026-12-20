"""Pick a model that actually answers, when the configured default doesn't.

A fresh install seeds ``default_model_id: "llama-cpp"`` pointing at
``localhost:8080``, and all seven seed agents inherit it. The most common
starting point — Ollama installed, a model pulled — therefore failed on the
very first message, with a bare ``All connection attempts failed``. This module
is what turns that into an answer.

Three rules hold the design together:

- **Nothing is ever written.** ``settings.json`` keeps the user's choice, so the
  moment their backend comes back the fallback stops happening on its own. The
  alternative (rewrite the setting on first boot) races the backend at boot —
  ``install.sh`` writes no ``After=ollama.service`` — and can never self-correct.
- **A remote default is never second-guessed.** ``model_probe`` reports an
  OpenAI-compatible gateway that doesn't serve ``/v1/models`` as unreachable, so
  probing a working remote model would silently divert the turn to a local one.
  Fallback applies only when the default is local (or gone).
- **Never fall back TO a model with an ``api_key``.** Quietly moving a turn off
  a local model and onto a paid API is a cost and privacy surprise nobody asked
  for — the opposite of what an offline-first assistant should do when its
  backend hiccups.

The result is memoised because ``call_agent`` builds one executor per
delegation: without it a single ``master`` turn would re-scan ``/api/tags``
once per sub-agent. A degraded answer is held for ``MISS_TTL`` only, so "start
Ollama, send another message" works instead of waiting out the full window.

``resolve_model_for_agent`` places that default in its precedence: the default,
then the agent's own model, then the model picked in the chat.
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from typing import TYPE_CHECKING

from app import config
from app.engine import model_probe, providers
from app.models import CHAT_KIND, Agent, ModelConfig

if TYPE_CHECKING:
    from app.engine.executor import Stores

log = logging.getLogger(__name__)

# A healthy answer is as stable as the probe behind it; a degraded one must
# expire fast, because the user is probably fixing it right now.
HIT_TTL = model_probe.CACHE_TTL  # 300s
MISS_TTL = 10.0
TAGS_TIMEOUT = 2.0

# id of the ephemeral config built for a pulled-but-unregistered Ollama model.
# Never saved, so it cannot collide with a stored model of the same name.
AUTO_ID = "auto"

# key -> (expiry, model_id | None, ephemeral dict | None, note, error)
_MEMO: dict[tuple, tuple] = {}
_LOCK = asyncio.Lock()


def invalidate() -> None:
    """Forget every memoised decision (settings or models changed)."""
    _MEMO.clear()


async def _ollama_tags(base_url: str) -> list[dict]:
    """Models actually pulled on the Ollama server. Never raises."""
    try:
        async with httpx.AsyncClient(timeout=TAGS_TIMEOUT) as client:
            resp = await client.get(base_url.rstrip("/") + "/api/tags")
            resp.raise_for_status()
            return resp.json().get("models") or []
    except Exception as e:
        log.debug("Ollama tag list unavailable at %s: %s", base_url, e)
        return []


def _tag_rank(entry: dict) -> tuple:
    """Tool-capable first, then alphabetical.

    This is a tool-calling agent platform: a model without native tool calling
    is driven through the slower text protocol, so it is the worse automatic
    pick. Older Ollama builds omit `capabilities` — assume usable rather than
    disqualify every model on an old server.
    """
    caps = entry.get("capabilities")
    name = entry.get("model") or entry.get("name") or ""
    if caps is None:
        return (1, name)
    return (0 if "tools" in caps else 2, name)


def _auto_config(tag: str, base_url: str) -> ModelConfig:
    return ModelConfig(
        id=AUTO_ID,
        name=f"{tag} (auto-detected)",
        provider="ollama",
        model=tag,
        base_url=base_url,
    )


async def _reachable(cfg: ModelConfig, force: bool) -> bool:
    info = await model_probe.probe(cfg, force=force)
    return bool(info.get("reachable"))


async def _find_fallback(
    models_store, force: bool
) -> tuple[ModelConfig | None, list[str]]:
    """First reachable local model, and the URLs we tried (for the error)."""
    ollama_url = config.settings.ollama_base_url
    llamacpp_url = config.settings.llamacpp_base_url
    tried: list[str] = []

    # 1. A registered local model that answers. Sorted for determinism: the same
    #    machine must not pick a different model on every restart.
    candidates = [
        ModelConfig(**d)
        for d in sorted(models_store.list_all(), key=lambda d: d.get("id") or "")
        if providers.get(d.get("provider")).local and not d.get("api_key")
        # An image generator is in the same store but answers a different
        # question; electing one as the default chat model would fail on the
        # user's first message with a 404 from a /v1/chat/completions that was
        # never there. CHAT_KIND is also what an absent `kind` reads as.
        and ModelConfig(**d).kind == CHAT_KIND
    ]
    if candidates:
        results = await asyncio.gather(
            *(_reachable(c, force) for c in candidates), return_exceptions=True
        )
        for cfg, ok in zip(candidates, results):
            if ok is True:
                return cfg, tried
        tried += sorted({(c.base_url or "").rstrip("/") for c in candidates})

    # 2. A model pulled into Ollama that nobody registered. This is the case
    #    that makes a fresh install work: the seeds name gemma4/qwen3, and the
    #    user has whatever they happened to pull.
    tags = await _ollama_tags(ollama_url)
    if tags:
        best = sorted(tags, key=_tag_rank)[0]
        tag = best.get("model") or best.get("name")
        if tag:
            return _auto_config(tag, ollama_url), tried
    if ollama_url.rstrip("/") not in tried:
        tried.append(ollama_url.rstrip("/"))

    # 3. A llama.cpp server with no registered model pointing at it. llama.cpp
    #    ignores the model name (one model per instance), so any name works.
    fallback = ModelConfig(id=AUTO_ID, name="llama.cpp (auto-detected)",
                           provider="llamacpp", model="default",
                           base_url=llamacpp_url)
    if await _reachable(fallback, force):
        return fallback, tried
    if llamacpp_url.rstrip("/") not in tried:
        tried.append(llamacpp_url.rstrip("/"))

    return None, tried


def _no_backend_error(tried: list[str]) -> str:
    return (
        "No LLM backend is answering (tried: "
        + ", ".join(tried or ["nothing configured"])
        + "). Start Ollama ('ollama serve' then 'ollama pull qwen3:4b') or a "
          "llama.cpp server, or add a remote model under Models."
    )


async def resolve_default(
    models_store, configured_id: str | None
) -> tuple[ModelConfig, str | None]:
    """The model to run this turn on, plus a note when it is not the configured one.

    Raises ``ValueError`` when nothing at all is reachable; both chat routers
    already turn that into a 404 whose body the UI renders as a sentence.
    """
    key = (configured_id or "", config.settings.ollama_base_url,
           config.settings.llamacpp_base_url)

    async with _LOCK:
        hit = _MEMO.get(key)
        now = time.monotonic()
        force = False
        if hit:
            expiry, model_id, ephemeral, note, error = hit
            if now < expiry:
                if error:
                    raise ValueError(error)
                if ephemeral:
                    return ModelConfig(**ephemeral), note
                data = models_store.get(model_id)
                if data:
                    return ModelConfig(**data), note
                # The model was deleted while memoised: fall through and redo.
            # A stale degraded answer means the user may have just fixed things,
            # so bypass model_probe's own 300s cache on the retry.
            force = bool(note or error)

        cfg, note, error = await _decide(models_store, configured_id, force)
        ttl = HIT_TTL if (cfg is not None and not note) else MISS_TTL
        _MEMO[key] = (
            time.monotonic() + ttl,
            cfg.id if cfg is not None else None,
            cfg.model_dump() if (cfg is not None and cfg.id == AUTO_ID) else None,
            note,
            error,
        )
        if error:
            raise ValueError(error)
        return cfg, note


async def _decide(
    models_store, configured_id: str | None, force: bool
) -> tuple[ModelConfig | None, str | None, str | None]:
    """(config, note, error) — the uncached decision."""
    configured: ModelConfig | None = None
    if configured_id:
        data = models_store.get(configured_id)
        if data:
            configured = ModelConfig(**data)

    if configured is not None and configured.kind != CHAT_KIND:
        # Configured explicitly, but it is an image generator or an embedder:
        # say so instead of falling back silently onto some other model, which
        # would look like the setting had simply been ignored.
        return None, None, (
            f"'{configured.name}' is registered as a {configured.kind} model and "
            "cannot answer a chat. Pick a chat model as the default in Settings "
            "— image generators and embedders are chosen separately, each for "
            "its own purpose."
        )

    if configured is not None:
        # A remote default is taken at its word: see the module docstring.
        if not providers.get(configured.provider).local:
            return configured, None, None
        if await _reachable(configured, force):
            return configured, None, None

    fallback, tried = await _find_fallback(models_store, force)
    if fallback is None:
        if configured is not None:
            return None, None, (
                f"'{configured.name}' is not answering at {configured.base_url}, "
                f"and no other backend is reachable. Start it, or choose a "
                f"different default model in Settings."
            )
        return None, None, _no_backend_error(tried)

    if configured is not None:
        note = (f"{configured.name} is not answering at {configured.base_url} — "
                f"answering with {fallback.name} instead. "
                f"Pick a default in Settings to make this permanent.")
    elif configured_id:
        note = (f"The default model '{configured_id}' no longer exists — "
                f"answering with {fallback.name} instead. "
                f"Choose a default in Settings.")
    else:
        note = (f"No default model is configured — answering with "
                f"{fallback.name}. Choose one in Settings to make it permanent.")
    log.warning("Default model fallback: %s", note)
    return fallback, note, None


def _refuse_image_model(cfg: ModelConfig, where: str) -> None:
    """A model that is not kind=chat (an image generator, an embedder) can't
    serve a chat turn; say so before the first /v1/chat/completions comes back
    as a 404. The UI hides them from both pickers, but the id also travels in
    the request body and in agent files edited by hand; resolve_default has
    the same guard for the default."""
    if cfg.kind != CHAT_KIND:
        raise ValueError(
            f"'{cfg.name}' ({where}) is registered as a {cfg.kind} model and "
            "cannot answer a chat. Pick a chat model; image generators and "
            "embedders are chosen for their own purpose under Settings -> Models."
        )


async def resolve_model_for_agent(
    agent: Agent, stores: Stores, model_override: str | None = None,
    over_pin: bool = True,
) -> tuple[ModelConfig, str | None]:
    """Which model answers for this agent, and what to warn the user about.

    Its own function because the answer is asked for OUTSIDE a turn too: the
    chat has to know whether the model it is about to talk to can be told not
    to reason, and a second copy of this precedence would be a second set of
    rules to keep in step.
    """
    # Resolve the model. The sentinel "default" (or an unset model_id) means
    # "use the default model configured in Settings". Read config.settings
    # live — it's reassigned when settings are updated.
    #
    # Precedence: the system default, then the agent's own model, then
    # ``model_override`` (the web UI's chat selector), which wins over both
    # for the agent the user is talking to: a pick in the chat is the most
    # specific choice there is. ``over_pin=False`` is for an agent reached by
    # delegation (a sub-agent, a background job's worker): the chat's pick
    # still replaces its DEFAULT, but a specialist pinned to its own model
    # (vision, a bigger cloud model) keeps it, since the user picked a model
    # for the chat, not for every agent behind it. The override is loaded
    # directly, no resolve_default fallback and no notice: it is an explicit
    # pick, and silently swapping an explicit pick is exactly what the
    # notice machinery exists to prevent.
    #
    # An agent on the default otherwise goes through resolve_default, which
    # falls back to a reachable local model when the configured one is down
    # or gone — otherwise a fresh install (default: llama.cpp on :8080)
    # fails on the first message even with Ollama running. It never writes
    # settings, so the user's choice comes back the moment their backend
    # does.
    model_id = agent.model_id
    notice: str | None = None
    if model_override and (over_pin or model_id in ("", "default")):
        model_data = stores.models.get(model_override)
        if model_data is None:
            known = ", ".join(sorted(
                d.get("id", "") for d in stores.models.list_all())) or "none"
            raise ValueError(
                f"Model '{model_override}' (picked for this chat) no longer "
                f"exists. Pick another model, or set the chat back to the "
                f"default (available: {known})."
            )
        model_config = ModelConfig(**model_data)
        _refuse_image_model(model_config, "picked for this chat")
    elif model_id in ("", "default"):
        model_config, notice = await resolve_default(
            stores.models, config.settings.default_model_id)
    else:
        model_data = stores.models.get(model_id)
        if model_data is None:
            known = ", ".join(sorted(
                d.get("id", "") for d in stores.models.list_all())) or "none"
            raise ValueError(
                f"Model '{model_id}' no longer exists. Point this agent at "
                f"an existing model, or set it back to the default "
                f"(available: {known})."
            )
        model_config = ModelConfig(**model_data)
        _refuse_image_model(model_config, f"pinned on agent '{agent.id}'")
    return model_config, notice
