"""llama.cpp (llama-server): a server the user runs, on the OpenAI-compatible wire.

Probe:
    GET /props      default_generation_settings.n_ctx is the PER-SLOT window
                    (``-c`` divided by ``--parallel``), the real budget of one
                    request; chat_template_caps.supports_tools says whether
                    `tools` reach the model; the template betrays reasoning.
    GET /v1/models  in ROUTER mode (several models, loaded on demand) the
                    configured name picks the entry: its preset's ``-c`` is the
                    window even while unloaded, and /props?model= is asked only
                    once loaded, with autoload off.
"""
from __future__ import annotations

import re

from app.engine.providers.base import (
    LOCAL_SAMPLING, PROBE_TIMEOUT, STANDARD_SAMPLING, Provider, first_int,
)

FALLBACK_CTX = 4096

# The chat-template argument that switches a THINKING model's chain of thought
# on and off, by family. There is no standard: llama.cpp exposes no capability
# flag for reasoning (its /v1/models capabilities list stops at completion and
# multimodal, and chat_template_caps has no thinking key), so the only honest
# signal is the template ITSELF — whichever of these names it tests is the name
# we must send back in chat_template_kwargs.
#
# Only BOOLEAN switches belong here. gpt-oss's `reasoning_effort` is a string
# with no off value: a model that always reasons has nothing to toggle, and
# offering a switch that cannot switch is worse than offering none.
#
# Order matters: "thinking" is a substring of "enable_thinking", so the longer
# name is tried first (the word-boundary guard makes this belt and braces).
REASONING_KWARGS = (
    "enable_thinking",   # Qwen3 / Qwen3.5, GLM-4.5
    "thinking",          # DeepSeek-V3.1, IBM Granite
)


def template_reasoning_kwarg(template: str) -> str | None:
    """Which reasoning switch this Jinja chat template reads, if any."""
    if not template:
        return None
    for name in REASONING_KWARGS:
        if re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % name, template):
            return name
    return None


def _arg_int(args: list, flag: str) -> int | None:
    """Value of ``flag`` in a command line the router reports (long names)."""
    try:
        return first_int(int(args[args.index(flag) + 1]))
    except (ValueError, IndexError):
        return None


async def _props(client, base: str, params: dict | None, out: dict) -> None:
    """/props reports the PER-SLOT window (-c / --parallel), which is exactly
    what a single request can use, and the chat template, so reasoning
    detection costs no extra round-trip."""
    try:
        resp = await client.get(base + "/props", params=params, timeout=PROBE_TIMEOUT)
        resp.raise_for_status()
        props = resp.json()
    except Exception:
        return
    gen = props.get("default_generation_settings") or {}
    out["n_ctx"] = first_int(gen.get("n_ctx")) or out["n_ctx"]
    kwarg = template_reasoning_kwarg(props.get("chat_template") or "")
    out["reasoning"] = kwarg is not None
    out["reasoning_kwarg"] = kwarg
    if kwarg and "thinking" not in out["capabilities"]:
        # Report it the way Ollama does, so one badge covers both.
        out["capabilities"] = list(out["capabilities"]) + ["thinking"]
    # A template without tool support makes llama.cpp DROP `tools` and still
    # answer 200: the model never sees them and invents their results.
    tools = (props.get("chat_template_caps") or {}).get("supports_tools")
    if isinstance(tools, bool):
        out["tools"] = tools
        if tools and "tools" not in out["capabilities"]:
            out["capabilities"] = list(out["capabilities"]) + ["tools"]


async def _router(client, base: str, wanted: str, entries: list[dict], out: dict) -> None:
    """The configured name picks the model here, and the probe must never load
    one: a load evicts the model in use, so opening the Models page would stall
    a running chat. An unloaded model answers from its preset alone."""
    entry = next((e for e in entries
                  if wanted and (e.get("id") == wanted or wanted in (e.get("aliases") or []))),
                 None)
    if entry is None:
        # The router refuses a name it does not list: nothing is served.
        out["served_model"] = None
        return
    out["served_model"] = entry.get("id")
    inputs = (entry.get("architecture") or {}).get("input_modalities") or []
    out["capabilities"] = ["completion"] + (
        ["multimodal"] if any(m in inputs for m in ("image", "audio")) else [])
    out["n_ctx_max"] = first_int(entry.get("context_length"))
    status = entry.get("status") or {}
    out["loaded"] = status.get("value") == "loaded"
    # The preset's own -c is what the model will get once loaded. Absent, the
    # server sizes the context to the free memory at load time: not knowable now.
    args = status.get("args") or []
    ctx = _arg_int(args, "--ctx-size")
    if ctx:
        out["n_ctx"] = ctx // (_arg_int(args, "--parallel") or 1)
    if out["loaded"]:
        await _props(client, base, {"model": entry["id"], "autoload": "false"}, out)


class LlamaCpp(Provider):
    name = "llamacpp"
    label = "llama.cpp"
    default_url = "http://localhost:8080"
    local = True
    default_model = "default"
    sampling = STANDARD_SAMPLING + LOCAL_SAMPLING

    def apply_reasoning(self, payload, on, kwarg):
        """The template's own switch. It alone is not enough: it only withholds
        the cue, and a model trained to think opens the thought channel anyway.
        MedGemma 2 (gemma4) with tools spent its whole 4096-token cap thinking
        with enable_thinking=false, no reply after 8 minutes. A zero
        `reasoning_budget_tokens` makes llama.cpp's sampler force the
        end-of-thought tag as soon as the start tag appears (209 tokens, the
        right tool call; 2026-12-10). Builds older than that field ignore it."""
        payload.setdefault("chat_template_kwargs", {})
        payload["chat_template_kwargs"][kwarg] = on
        if not on:
            payload["reasoning_budget_tokens"] = 0

    async def probe(self, client, base, c, out):
        entries = await self.model_entries(client, base)
        out["reachable"] = True
        wanted = (c.get("model") or "").strip()
        # A ROUTER (--models-preset / --models-dir) lists every model it can
        # load, each with a load `status`; a plain server has no such field.
        if any(isinstance(e.get("status"), dict) for e in entries):
            await _router(client, base, wanted, entries, out)
            return
        # A plain server runs one model, whatever the configured name says.
        self.read_entries(entries, wanted, True, out)
        await _props(client, base, None, out)

    def context_window(self, explicit, served, maximum, model):
        # The window is fixed when the server starts (-c) and the payload can't
        # change it: the probe is authoritative, and an explicit value can only
        # LOWER our budget — asking for more than the server allocated just
        # overflows the slot.
        if served and explicit:
            return min(explicit, served), "explicit" if explicit <= served else "served"
        if served:
            return served, "served"
        return explicit or FALLBACK_CTX, "explicit" if explicit else "default"

    def unreachable_hint(self, base):
        return (f"The llama.cpp server is not answering at {base} — start it "
                f"with 'llama-server -m <model.gguf> --port 8080 --jinja', or "
                f"pick another model in Settings.")


PROVIDER = LlamaCpp()
