"""Live introspection of a model server: what it is actually serving, right now.

The stored :class:`~app.models.ModelConfig` is not the whole truth. llama.cpp
ignores the configured ``model`` name (one model per instance), and *nobody*
reports the context window in the OpenAI ``/v1/models`` shape — yet the context
window is what decides how much conversation we may send. Instead of asking the
user to type that number into the model form, we ask the server. What each
server is asked, and how its answer becomes a window, is in the provider's own
module (app.engine.providers): this one caches and resolves.

Results are cached per (provider, base_url, model) with a short TTL: they are
live data — restarting llama.cpp with a different ``-c`` changes them — but a
chat turn must not pay a round-trip on every LLM call.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

import httpx

from app.engine import providers
from app.engine.providers.base import PROBE_TIMEOUT, first_int
from app.engine.providers.llamacpp import REASONING_KWARGS

log = logging.getLogger(__name__)

# Probe answers are live data, so the cache is short-lived; it exists to keep
# the per-turn cost at zero, not to remember forever.
CACHE_TTL = 300.0
# A FAILED probe expires much sooner. "Unreachable" is the one answer that goes
# stale on its own: restarting llama-server (or MyAgent starting before it) is
# routine, and with a single TTL the model form kept saying "server unreachable"
# for five minutes after the server was back, with the manual refresh button the
# only way out. Short enough to follow a restart, long enough that a genuinely
# down server costs one 6 s timeout every half minute instead of one per call.
CACHE_TTL_UNREACHABLE = 30.0

# Ceiling applied to a PROBED output cap (see max_output_budget). Current Claude
# models declare 64K-128K of max output; using all of it as our default
# max_tokens would let one degenerate loop bill 16x what the old hardcoded 8192
# could. 32768 leaves ample room for thinking plus a large file in one tool call
# — the case that was truncating — while keeping the worst case bounded. An
# explicit `max_tokens` in the model options bypasses this entirely.
MAX_OUTPUT_CEILING = int(os.environ.get("MYAGENT_MAX_OUTPUT_CEILING") or 32768)

# The reasoning switch assumed for a model declared to reason
# (supports_reasoning) on a server we could not inspect. Only a chat template
# reads its name; every other wire takes it as a plain "supported".
DEFAULT_REASONING_KWARG = REASONING_KWARGS[0]

_CACHE: dict[str, tuple[float, dict]] = {}
_LOCKS: dict[str, asyncio.Lock] = {}


def _as_dict(cfg) -> dict:
    """Accept either a stored dict (routers) or a ModelConfig (engine)."""
    return cfg if isinstance(cfg, dict) else cfg.model_dump()


def _backend(c: dict):
    # No provider at all reads as the ModelConfig default.
    return providers.get(c.get("provider") or "ollama")


def _cache_key(c: dict) -> str:
    # Keyed by what determines the answer, not by model id: two configs pointing
    # at the same llama.cpp instance share one probe.
    return "|".join([
        c.get("provider") or "",
        (c.get("base_url") or "").rstrip("/"),
        c.get("model") or "",
    ])


# ---------------------------------------------------------------- probing


def _ttl(info: dict) -> float:
    """How long this cached answer stays good — see CACHE_TTL_UNREACHABLE.
    A router model that is not loaded gets the short TTL too: its answer is
    partial (no chat template, so no reasoning switch) and the next chat turn
    loads it."""
    if not info.get("reachable") or info.get("loaded") is False:
        return CACHE_TTL_UNREACHABLE
    return CACHE_TTL


async def probe(cfg, *, client: httpx.AsyncClient | None = None, force: bool = False) -> dict:
    """Ask the model server what it is serving. Never raises.

    Returns ``{reachable, served_model, capabilities, n_ctx, n_ctx_max,
    max_output}`` where ``n_ctx`` is the window actually being served (when
    knowable), ``n_ctx_max`` the model's declared maximum INPUT window, and
    ``max_output`` its declared maximum OUTPUT — a separate, much smaller
    number that only the Anthropic Models API currently states.
    """
    c = _as_dict(cfg)
    key = _cache_key(c)
    now = time.monotonic()
    if not force:
        hit = _CACHE.get(key)
        if hit and (now - hit[0]) < _ttl(hit[1]):
            return hit[1]

    lock = _LOCKS.get(key)
    if lock is None:  # avoid allocating a Lock on every cache hit
        lock = _LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        # A concurrent turn may have filled the cache while we waited on the lock.
        hit = _CACHE.get(key)
        if hit and not force and (time.monotonic() - hit[0]) < _ttl(hit[1]):
            return hit[1]
        info = await _probe_now(c, client)
        _CACHE[key] = (time.monotonic(), info)
        return info


def invalidate(cfg=None) -> None:
    """Drop cached probes — one config's, or all of them (on save/delete).
    The per-key locks go too, or the dict grows one entry per (provider,
    base_url, model) ever probed; a prober still holding a dropped lock keeps
    its own reference, so the worst case is two concurrent probes racing to
    fill the same cache slot (benign)."""
    if cfg is None:
        _CACHE.clear()
        _LOCKS.clear()
        return
    key = _cache_key(_as_dict(cfg))
    _CACHE.pop(key, None)
    _LOCKS.pop(key, None)


async def _probe_now(c: dict, client: httpx.AsyncClient | None) -> dict:
    out = {
        "reachable": False,
        "served_model": c.get("model") or None,
        "capabilities": [],
        "n_ctx": None,
        "n_ctx_max": None,
        "max_output": None,
        "reasoning": None,
        "reasoning_kwarg": None,
        # Whether the chat template renders `tools` (llama.cpp only). None =
        # not known: the provider then tries native tool calling.
        "tools": None,
    }
    backend = _backend(c)
    base = (c.get("base_url") or "").rstrip("/")
    # A command is not a server: the provider checks what it can without HTTP,
    # and an empty one means its default.
    if not base and not backend.command:
        return out

    own_client = None
    if client is None and not backend.command:
        own_client = httpx.AsyncClient(timeout=PROBE_TIMEOUT,
                                       headers=backend.headers(c.get("api_key") or ""))
        client = own_client
    try:
        await backend.probe(client, base, c, out)
    except Exception as e:
        # Unreachable server / odd payload: keep reachable=False and let the
        # caller fall back. A probe must never break a chat turn.
        log.debug("Model probe failed (%s %s): %s", c.get("provider"), base, e)
    finally:
        if own_client is not None:
            await own_client.aclose()
    return out


def reasoning_support(cfg, info: dict) -> dict:
    """Can this model's reasoning be switched, and with which argument?

    ``supported`` is what decides whether the chat shows a reasoning checkbox,
    so an explicit ``supports_reasoning`` on the config always wins: it is the
    only way to declare it for a remote provider, which never tells us. Absent
    that, the probe answers — and when the probe could not reach the server we
    say False rather than guessing, because a switch we cannot honour is a lie.
    """
    c = _as_dict(cfg)
    explicit = c.get("supports_reasoning")
    probed = info.get("reasoning")
    supported = bool(probed) if explicit is None else bool(explicit)
    if explicit is None and probed is None and info.get("loaded") is False:
        # A router model not loaded yet has shown no template. Assume the
        # switch: a "reasoning off" lost on the turn that loads the model
        # leaves a thinking model to spend its whole output cap reasoning, and
        # llama.cpp ignores a kwarg the template never reads.
        supported = True
    return {
        "supported": supported,
        # Only meaningful for the local providers, whose wire shape is the
        # template's own kwarg; the fallback covers an explicit
        # supports_reasoning on a server we could not inspect.
        "kwarg": info.get("reasoning_kwarg") or DEFAULT_REASONING_KWARG,
    }


# ---------------------------------------------------------------- resolving


def resolve(cfg, info: dict) -> dict:
    """Decide the token budget for one request, and report where it came from.

    ``source`` is one of ``explicit`` (the config's context_window),
    ``served`` (what the server reports it is running), ``model_max`` (the
    model's declared maximum) or ``default`` (per-provider fallback).
    """
    c = _as_dict(cfg)
    n, source = _backend(c).context_window(
        first_int(c.get("context_window")) or 0,
        first_int(info.get("n_ctx")) or 0,
        first_int(info.get("n_ctx_max")) or 0,
        c.get("model"))
    return {"context_window": int(n), "source": source}


async def max_output_budget(cfg, *, client: httpx.AsyncClient | None = None) -> int | None:
    """The per-request OUTPUT cap, asked for rather than guessed. Never raises.

    Returns None when nothing declares one, so the caller keeps its own
    conservative fallback: a value that is too HIGH is a 400 from the Messages
    API, not a degraded answer, so silence must not become optimism.

    An explicit ``options["max_tokens"]`` always wins and skips the probe — it
    is the escape hatch for asking a model for its full declared output, above
    MAX_OUTPUT_CEILING.
    """
    c = _as_dict(cfg)
    explicit = first_int((c.get("options") or {}).get("max_tokens"))
    if explicit:
        return explicit
    probed = first_int((await probe(cfg, client=client)).get("max_output"))
    return min(probed, MAX_OUTPUT_CEILING) if probed else None


async def context_budget(cfg, *, client: httpx.AsyncClient | None = None) -> int:
    """Token budget for one request. Never raises: a failed probe falls back."""
    c = _as_dict(cfg)
    # An explicit value already settles it for a remote provider, so don't spend
    # a round-trip on someone else's API. Local servers are on localhost and
    # llama.cpp has to be asked anyway (its fixed window clamps the value).
    if _backend(c).remote:
        explicit = first_int(c.get("context_window"))
        if explicit:
            return explicit
    info = await probe(cfg, client=client)
    return resolve(cfg, info)["context_window"]
