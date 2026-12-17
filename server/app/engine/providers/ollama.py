"""Ollama: a server the user runs, spoken to on its OpenAI-compatible /v1.

Probe: POST /api/show gives capabilities and model_info["<arch>.context_length"],
the model's TRAINED maximum (an upper bound, not what is served); GET /api/ps
gives the context_length of the LOADED instance, the only value actually served.
"""
from __future__ import annotations

import os

from app.engine.providers.base import (
    LOCAL_SAMPLING, PROBE_TIMEOUT, STANDARD_SAMPLING, Provider, first_int,
)

# What Ollama serves when we don't ask for anything (its own default, settable
# server-side via OLLAMA_CONTEXT_LENGTH, which we cannot read remotely, hence
# the override).
DEFAULT_CTX = int(os.environ.get("MYAGENT_OLLAMA_DEFAULT_CTX") or 4096)


def is_cloud(model: str | None) -> bool:
    """An Ollama model served by ollama.com rather than this machine. /api/show
    does not say so; the name does, by convention: the tag is ``cloud``
    (``deepseek-v4.1-flash:cloud``) or ends in ``-cloud`` (``gpt-oss:120b-cloud``)."""
    tag = (model or "").rpartition(":")[2].lower() if ":" in (model or "") else ""
    return tag == "cloud" or tag.endswith("-cloud")


def _trained_ctx(model_info: dict) -> int | None:
    """Pull "<arch>.context_length" out of /api/show's model_info blob."""
    arch = model_info.get("general.architecture")
    if arch:
        n = first_int(model_info.get(f"{arch}.context_length"))
        if n:
            return n
    for k, v in model_info.items():
        if k.endswith(".context_length"):
            n = first_int(v)
            if n:
                return n
    return None


class Ollama(Provider):
    name = "ollama"
    label = "Ollama"
    default_url = "http://localhost:11434"
    local = True
    sampling = STANDARD_SAMPLING + LOCAL_SAMPLING

    # Reasoning keeps the base reasoning_effort: Ollama's /v1 ignores
    # chat_template_kwargs without a word, so a template switch would switch
    # nothing (measured on 0.40: 22 output tokens with the kwarg, 2 with
    # reasoning_effort), and a thinking model already thinks when not told.

    def in_cloud(self, model):
        # Ollama on localhost still runs a ':cloud' model on ollama.com.
        return True if is_cloud(model) else None

    def uncapped_output(self, model):
        """A ``:cloud`` model goes through the local daemon but runs on
        ollama.com, and the local backstop cut a reasoning model off
        mid-thought: 8192 tokens of thinking, no reply and no tool call, the
        turn ended on the note alone (deepseek-v4.1-flash:cloud on the Orin,
        2026-12-05)."""
        return is_cloud(model)

    def shape(self, payload, cfg):
        # Ollama allocates the KV cache for whatever num_ctx we ask for, so an
        # explicit context_window has to be requested to take effect.
        if cfg.context_window:
            payload["num_ctx"] = cfg.context_window

    async def probe(self, client, base, c, out):
        model = c.get("model") or ""
        resp = await client.post(base + "/api/show", json={"model": model},
                                 timeout=PROBE_TIMEOUT)
        resp.raise_for_status()
        d = resp.json()
        out["capabilities"] = d.get("capabilities") or []
        # Ollama is the one server that says it outright.
        out["reasoning"] = "thinking" in out["capabilities"]
        out["n_ctx_max"] = _trained_ctx(d.get("model_info") or {})
        out["reachable"] = True

        # /api/ps lists only models currently in memory, so a miss is normal,
        # but a hit reports the window the instance is really running.
        try:
            ps = (await client.get(base + "/api/ps", timeout=PROBE_TIMEOUT)).json()
            for e in ps.get("models") or []:
                if not isinstance(e, dict):
                    continue
                if model in (e.get("model"), e.get("name")):
                    out["n_ctx"] = first_int(e.get("context_length"))
                    break
        except Exception:
            pass

    def context_window(self, explicit, served, maximum, model):
        # Ollama allocates the KV cache for whatever num_ctx we request (capped
        # by the trained window), so an explicit value IS the served window.
        # Without one we deliberately do NOT request the full trained window —
        # that would multiply VRAM use on a machine that was fine before — and
        # stay at whatever Ollama serves on its own.
        if explicit:
            return (min(explicit, maximum) if maximum else explicit,
                    "model_max" if maximum and explicit > maximum else "explicit")
        if served:
            return served, "served"
        # A CLOUD model runs on ollama.com: nothing is allocated here, so the
        # VRAM reason above does not apply, and /api/ps never lists it, so
        # "served" is never known. Without this it fell to the 4096 default — a
        # 1M-token model budgeted at 4k (seen on the Orin, 2026-11-25, once its
        # explicit value was cleared).
        if maximum and is_cloud(model):
            return maximum, "model_max"
        return (min(DEFAULT_CTX, maximum) if maximum else DEFAULT_CTX), "default"

    def unreachable_hint(self, base):
        return (f"Ollama is not answering at {base} — start it with "
                f"'ollama serve', or pick another model in Settings.")


PROVIDER = Ollama()
