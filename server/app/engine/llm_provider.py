from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import aclosing
from typing import AsyncIterator

import httpx

from app.engine import model_probe, privacy, prompts, providers
from app.engine import trace
from app.models import ModelConfig

log = logging.getLogger(__name__)

# Payload fields a remote model may refuse outright with a 400 instead of
# ignoring them (OpenAI reasoning models — gpt-5, o1/o3/o4 — answer
# "'temperature' does not support 0.1, only the default (1)"). When that
# happens the field is dropped (or renamed) and the call retried.
DROPPABLE_PARAMS = (
    "temperature", "top_p", "frequency_penalty", "presence_penalty",
    "max_tokens", "max_completion_tokens",
    "top_k", "repeat_penalty", "repeat_last_n", "min_p", "num_ctx",
    # Reasoning directives: `reasoning_effort` on OpenAI-compatible gateways,
    # `thinking` on Anthropic. Which models accept them is not knowable in
    # advance (no API declares it), so a refusal has to degrade to "don't ask"
    # rather than fail the turn.
    "reasoning_effort", "thinking",
    # A constrained answer (app.engine.pii_detect): without it the answer is
    # parsed anyway, so a server that refuses it loses nothing.
    "response_format",
)

# What an endpoint refuses doesn't change between turns, and a provider
# instance only lives for one run, so remember the adaptations process-wide
# (keyed like the model_probe cache) to avoid paying a 400 round-trip per turn.
# param name -> replacement name, or None to drop it. The sentinel key "tools"
# records a rejected `tools` array: later runs then start in the text protocol
# (supports_tools=False) instead of re-paying the 400 AND losing their first
# iteration to a system prompt without the text-protocol instructions.
_PARAM_FIXES: dict[tuple[str, str], dict[str, str | None]] = {}

# Parameters an endpoint requires ALONGSIDE `tools` before it accepts them.
# OpenAI reasoning models refuse function tools on /v1/chat/completions unless
# reasoning_effort is 'none' — and the refusal names that fix, so taking it
# keeps native tool calling instead of falling through to the no-tools branch,
# which would silently downgrade a tool-capable model to the text protocol
# (observed with gpt-5.6-luna, 2026-08-11). Only applied to payloads that carry
# tools: the conflict is with the combination, and forcing reasoning off on
# plain calls would degrade them. Memoized process-wide like _PARAM_FIXES and
# for the same reason.
_TOOLS_PARAM_ADDS: dict[tuple[str, str], dict[str, str]] = {}

# Output caps this endpoint has told us about by REFUSING a request ("max_tokens:
# 100000 > 64000, which is the maximum ..."). Memoized like _PARAM_FIXES and for
# the same reason: without it every turn re-pays the 400 that discovers the
# ceiling. Separate dict because the values are numbers, not replacement names.
_MAX_TOKENS_CAPS: dict[tuple[str, str], int] = {}

# Endpoints whose chat template refuses two turns of the same role in a row
# (Gemma 3 / MedGemma: "Conversation roles must alternate user/assistant/...").
# The loop's control prompts follow the tool results, both on the user side, so
# such a model failed at the first nudge. Learned from the refusal and not
# applied to everyone: where the template accepts them, two turns stay two.
_ALTERNATING: set[tuple[str, str]] = set()

# "Not now" rather than "not like that": the endpoint is busy or briefly down.
# A cloud gateway answers 429 when it already has this model's quota in use, and
# Ollama's cloud proxy does exactly that ("too many concurrent requests") when
# another client of the same account is generating. Left unretried the turn dies
# mid-flight — observed 2026-11-11, when a catasto report answered a real mail
# with the half-collected tables it had at that moment. Seconds of backoff cost
# nothing next to losing the turn.
_TRANSIENT_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
_TRANSIENT_RETRIES = 4                  # 2 + 4 + 8 + 16 s

# What we ask for when nothing declares an output cap (unreachable Models API, a
# gateway that doesn't state one). Deliberately conservative: too HIGH is a 400,
# and this is the value a provider falls back to when it could not ask.
FALLBACK_MAX_OUTPUT = 8192

# The runaway backstop for LOCAL models, as a FRACTION of the probed window
# rather than one number for every model. A fixed 2048 was a sane guess when the
# window was 4k and a silent mutilation at 64k: on 2026-09-22 a scheduled report
# died because the HTML mail it was writing stopped mid-attribute, and llama.cpp
# with --jinja answers a half-written tool call with a 500, so the turn had no
# reply at all. A quarter of the window is the most the answer may claim: it is
# also the reserve subtracted from the room left for messages (_payload_overhead),
# and beyond that the model starts losing the conversation to make space for a
# reply it will not write. The floor keeps the old value for small windows; the
# ceiling is there because past ~8k tokens a single reply is a repetition loop,
# which is the thing this cap exists to stop.
_LOCAL_OUTPUT_DIVISOR = 4
_LOCAL_OUTPUT_MIN = 2048
_LOCAL_OUTPUT_MAX = 8192

# Anthropic names the model's real ceiling when it refuses: "max_tokens: 100000 >
# 64000, which is the maximum allowed number of output tokens for <model>".
_MAX_TOKENS_LIMIT_RE = re.compile(r"max_tokens:\s*(\d+)\s*>\s*(\d+)")

# Context windows learned by OVERFLOWING them. Memoized like _MAX_TOKENS_CAPS and
# for the same reason: the probe can be wrong (llama.cpp reports the per-slot
# n_ctx, but a payload also has to fit the answer beside it) and without this
# every turn re-pays the 400 that discovers the truth.
_CTX_CAPS: dict[tuple[str, str], int] = {}

# How badly _text_tokens under-counts THIS model's tokenizer, learned the same way
# and memoized beside it. A `pdftotext -layout` dump costs far more than 4 chars
# per token (measured 1.135 on a service-manual payload), and the estimate is
# what both the fit decision and the UI gauge are made of — an optimistic one
# means deciding "it fits" about a payload the server then refuses.
#
# MONOTONE (max of what we have seen) and clamped: under-counting is the failure
# mode, so a single anomalous refusal must not be able to shrink the budget to
# nothing, and a payload that was once 40% off must not permanently tax an
# all-ASCII one. 2.0 is the ceiling real content reaches (CJK, base64).
_TOKEN_RATIOS: dict[tuple[str, str], float] = {}
_RATIO_MAX = 2.0
# Where a model starts before anything has been learned about it. NOT 1.0: unlike
# _MAX_TOKENS_CAPS, which has no way to know a ceiling before being refused, the
# under-count here is a known property of the 4-chars heuristic on anything that
# is not plain English prose. Measured on this corpus (Italian questions over
# `pdftotext -layout` service manuals): 13303 estimated cost 19413 real, and
# 11692 cost 17106 — a factor of 1.46 both times, with 1.17 on a lighter payload.
#
# The floor matters because of a feedback loop: the ratio is learned FROM an
# overflow, and the whole point of the in-turn demotion is that overflows stop
# happening. At 1.0 the guard would stay ~30% optimistic forever on a process
# that never overflows — deciding "it fits" against a number it had no reason to
# believe. 1.15 is deliberately below every value observed: too high wastes
# context, and being wrong in that direction is not self-correcting.
_RATIO_FLOOR = 1.15


def _text_tokens(text: str) -> int:
    """The estimate of one text (see LLMProvider._estimate_tokens)."""
    return (len(text) + 3 * sum(map(text.count, "0123456789"))) // 4 + 1


# A context overflow NAMES both numbers, which is what makes it recoverable.
# llama.cpp: "request (17450 tokens) exceeds the available context size (16384
# tokens), try increasing it". OpenAI: "This model's maximum context length is
# 8192 tokens. However, your messages resulted in 8500 tokens".
_CTX_OVERFLOW_RES = (
    re.compile(r"request\s*\((\d+)\s*tokens?\)\s*exceeds?\s*the\s*available\s*"
               r"context\s*size\s*\((\d+)", re.I),
    re.compile(r"maximum\s*context\s*length\s*is\s*(\d+)\s*tokens?.{0,80}?"
               r"resulted\s*in\s*(\d+)\s*tokens?", re.I | re.S),
)


def _ctx_from_error(detail: str) -> tuple[int, int] | None:
    """(tokens the payload really cost, the window it has to fit) or None.

    The two orders are swapped between providers, so each pattern says which
    group is which by construction: llama.cpp states used first, OpenAI the
    limit first. A pair that doesn't actually overflow is discarded — acting on
    it would re-send an identical payload and burn an attempt.
    """
    for i, rx in enumerate(_CTX_OVERFLOW_RES):
        m = rx.search(detail)
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        used, limit = (a, b) if i == 0 else (b, a)
        if 0 < limit < used:
            return used, limit
    return None


# Appended wherever this module has to cut a tool result to fit the context. A
# severed page reads as a finished one otherwise — the same reason every cap in
# the library tools declares itself.
_TRUNCATION_NOTE = ("\n\n[... this tool result was cut to fit the context window. "
                    "Call the tool again for the rest if you need it.]")

#: Below this, cutting a tool result buys less context than the note costs
#: honesty: it would mark a complete result as partial. See _trim_tool_results.
_MIN_TRIM_CHARS = 400


def _clamp_from_error(detail: str, current: int) -> int | None:
    """The ceiling named in a max_tokens refusal, or None if none is stated.

    Only a value strictly BELOW what we asked for counts: anything else would
    have the retry loop re-send an identical payload and burn an attempt.
    """
    m = _MAX_TOKENS_LIMIT_RE.search(detail)
    if not m:
        return None
    cap = int(m.group(2))
    return cap if 0 < cap < current else None


def _accumulate(chunk: dict, text: str, reasoning: str, tools: dict) -> tuple[str, str]:
    """Rebuild the reply as it streams, for the API log only.

    Deliberately separate from the executor's own accumulation: this must never
    change what the caller sees, so it only reads the chunks going past.
    """
    try:
        delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
    except Exception:
        return text, reasoning
    if delta.get("content"):
        text += delta["content"]
    if delta.get("reasoning_content"):
        reasoning += delta["reasoning_content"]
    for tc in delta.get("tool_calls") or []:
        idx = tc.get("index", 0)
        cur = tools.setdefault(idx, {"id": tc.get("id"), "type": "function",
                                     "function": {"name": "", "arguments": ""}})
        fn = tc.get("function") or {}
        if fn.get("name"):
            cur["function"]["name"] = fn["name"]
        if fn.get("arguments"):
            cur["function"]["arguments"] += fn["arguments"]
    return text, reasoning


class LLMProvider:
    """One model call, whatever the provider.

    Everything here is the same for every provider: retries, the 400
    adaptations, fitting the context window, the trace. What a provider does
    differently lives in its own module of app.engine.providers (`backend`).
    """

    def __init__(self, model_config: ModelConfig):
        self.config = model_config
        self.backend = providers.get(model_config.provider)
        self._endpoint = self.backend.endpoint(model_config.base_url.rstrip("/"))
        # Vision inference on local models can be slow (image encode + prefill),
        # so use a generous read timeout. Configurable via model options.
        read_timeout = float(model_config.options.get("request_timeout", 600))
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(read_timeout, connect=10.0),
            headers=self.backend.headers(model_config.api_key),
        )
        # Native tool calling: None = ask the endpoint (tools are sent, and a 400
        # downgrades this process to the text protocol — see _adapt_payload).
        # An explicit ModelConfig.supports_tools skips the probe: False is the
        # escape hatch for a server that accepts `tools` but never emits a
        # tool_call, True for one that only reveals it mid-conversation.
        # llama.cpp used to be pinned to False here; it does support tool calls
        # (streaming included) with a tool-capable chat template, and the text
        # protocol costs the model a whole extra convention to follow.
        self.supports_tools: bool | None = model_config.supports_tools
        # Token budget for one request: resolved lazily on the first call (the
        # probe is async and cached process-wide, so this costs nothing after
        # the first turn). See model_probe.
        self._ctx_budget: int | None = None
        # Same for the output cap (Anthropic enforces one per request).
        self._max_out: int | None = None
        # Whether this call should REASON. Starts from the model's policy and
        # is overridden per call site: the executor pushes the chat turn's
        # checkbox down here, while the auto-router and the memory compactor
        # pin it to False — they read only `content`, so a chain of thought is
        # pure latency for them. None means "say nothing either way" and is
        # what every caller written before the switch existed means.
        self.reasoning: bool | None = model_config.reasoning
        # A JSON schema the answer must follow, sent to local servers only
        # (llama.cpp turns it into a grammar). None for every chat call.
        self.response_format: dict | None = None
        # (supported, kwarg) from the probe, resolved lazily like _max_out.
        self._reasoning: tuple[bool, str] | None = None
        # Payload fields this endpoint has already rejected (see _PARAM_FIXES).
        self._param_fixes = _PARAM_FIXES.setdefault(
            (model_config.base_url, model_config.model), {}
        )
        # Parameters this endpoint wants alongside `tools` (see _TOOLS_PARAM_ADDS).
        self._tools_param_adds = _TOOLS_PARAM_ADDS.setdefault(
            (model_config.base_url, model_config.model), {}
        )
        self._caps_key = (model_config.base_url, model_config.model)
        # An endpoint that already rejected `tools` won't accept them next run:
        # start in the text protocol so the executor injects its instructions
        # from the first iteration. Only in auto mode — an explicit config
        # value always wins.
        if self.supports_tools is None and "tools" in self._param_fixes:
            self.supports_tools = False
        # A provider that cannot be handed our tool schemas (the CLI), whatever
        # the config says: the text protocol is the only way a call gets out.
        if not self.backend.native_tools:
            self.supports_tools = False

    # Who is making the call, for the raw API log. Set by the caller — the
    # executor stamps agent+iteration, the auto-router "auto-route", the memory
    # compactor "memory". Default is honest rather than empty: an unlabelled
    # call in the log is a call nobody can attribute.
    trace_label: str = "llm"
    # The conversation's private values in the last call (app.engine.privacy):
    # masked in its messages or put back into its answer; empty when it went
    # out as it was. The chat greys them out and counts them.
    last_masked: tuple[str, ...] = ()
    last_mask_degraded: bool = False
    # Pictures the last call did not send because they could not be covered
    # (no tesseract, a picture out of reach): the chat says how many.
    last_pictures_withheld: int = 0

    @staticmethod
    def _sanitize_messages(messages: list[dict]) -> list[dict]:
        """Convert tool-related messages to plain text for models that
        don't support role:tool in conversation history.

        The rebuilt list must have the shape the TEXT protocol already uses in
        the executor: the CALL as an assistant message, the RESULT as the user
        message that follows. Folding both into one assistant message produced a
        run of consecutive assistant messages, and llama.cpp reads a trailing
        assistant message as a prefill to continue — it refuses two of them
        outright ("Cannot have 2 or more assistant messages at the end of the
        list", observed 2026-08-27) and, with only one, would have had the model
        continue its own tool-call transcript instead of answering.
        """
        sanitized: list[dict] = []
        i = 0
        while i < len(messages):
            m = messages[i]
            role = m.get("role")

            if role == "assistant" and m.get("tool_calls"):
                calls, results = [], []
                for tc in m["tool_calls"]:
                    func = tc.get("function", {})
                    name = func.get("name", "unknown")
                    args = func.get("arguments", "{}")
                    # Find matching tool result
                    result = ""
                    tc_id = tc.get("id", "")
                    j = i + 1
                    while j < len(messages) and messages[j].get("role") == "tool":
                        if messages[j].get("tool_call_id") == tc_id or not tc_id:
                            result = messages[j].get("content", "")
                            break
                        j += 1
                    # The marker is a prompts.py constant: the history matcher
                    # (is_scaffolding_message) keys on it, and a rewording here
                    # that missed the matcher would leak plumbing into history.
                    calls.append(f"{prompts.SANITIZED_TOOL_PREFIX} '{name}' with {args}]")
                    results.append(f"{name}: {result}" if result else f"{name}: (no output)")
                if m.get("content"):
                    calls.insert(0, str(m["content"]))
                sanitized.append({"role": "assistant", "content": "\n".join(calls)})
                sanitized.append({
                    "role": "user",
                    "content": prompts.TOOL_RESULTS_PREFIX + "\n" + "\n\n".join(results),
                })
                # Skip tool result messages that follow
                i += 1
                while i < len(messages) and messages[i].get("role") == "tool":
                    i += 1
                continue

            elif role == "tool":
                # Orphaned tool result (no preceding assistant call) — it is
                # still a RESULT, so it takes the user side of the protocol.
                sanitized.append({
                    "role": "user",
                    "content": prompts.TOOL_RESULTS_PREFIX + "\n" + str(m.get("content") or ""),
                })
            else:
                clean = {"role": role, "content": m.get("content", "")}
                if m.get("name"):
                    clean["name"] = m["name"]
                sanitized.append(clean)
            i += 1
        return LLMProvider._merge_consecutive(sanitized, ("assistant",))

    @staticmethod
    def _merge_consecutive(messages: list[dict], roles: tuple[str, ...]) -> list[dict]:
        """Collapse adjacent messages of the same role, for the given roles.

        Assistants always (_sanitize_messages): a backstop, its output already
        alternates. But the input list can arrive with two assistant turns in a
        row (a forced synthesis appended after a stopped turn), and llama.cpp
        refuses that outright at the end of the list — so this is cheaper than
        a 400 whose message names nothing the caller did. Users too only where
        the template demands it (_ALTERNATING).
        """
        merged: list[dict] = []
        for m in messages:
            prev = merged[-1] if merged else None
            if (prev and m.get("role") in roles and prev.get("role") == m["role"]
                    and not (prev.get("tool_calls") or m.get("tool_calls"))):
                merged[-1] = {**prev, "content": LLMProvider._join_content(
                    prev.get("content") or "", m.get("content") or "")}
                continue
            merged.append(m)
        return merged

    @staticmethod
    def _join_content(first: str | list, second: str | list) -> str | list:
        """Two message contents as one: text, or parts when either has pictures."""
        if isinstance(first, str) and isinstance(second, str):
            return (first + "\n\n" + second).strip()
        parts: list[dict] = []
        for content in (first, second):
            if isinstance(content, list):
                parts += content
            elif content:
                parts.append({"type": "text", "text": content})
        return parts

    @staticmethod
    def _estimate_tokens(content) -> int:
        """Rough token estimate: ~4 chars per token, and a token for each digit.
        Handles multimodal content lists (text parts + fixed cost per image).

        Digits apart because the tokenizers of the small local models (Qwen,
        Gemma) split a number into its digits. Measured with Qwen3.5 4B,
        2026-12-22: a sheet of names and amounts cost 1.98 times len/4,
        Italian prose 1.25, tool schemas 1.15; with the digits counted 1.18,
        1.16 and 1.13, all near _RATIO_FLOOR. Before, a sheet given half the
        free room took 83 % of it. A tokenizer that groups digits is
        over-counted: the safe side. file_read's cost() is the same rule."""
        if isinstance(content, list):
            total = 0
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    total += _text_tokens(part.get("text", ""))
                elif part.get("type") == "image_url":
                    total += 512  # rough placeholder cost for an image
            return total
        if not isinstance(content, str):
            return 0
        return _text_tokens(content)

    @classmethod
    def is_tool_scaffolding(cls, m: dict) -> bool:
        """True for a message that carries a TOOL RESULT rather than dialogue.

        Two shapes, because a result reaches the payload by two routes: role:tool
        (native protocol) and the user message that carries it in the text
        protocol — the executor's and _sanitize_messages' alike. Both are
        plumbing, and both are where a long turn's overflow actually lives.

        Deliberately NOT the assistant side. The only assistant scaffolding in a
        payload is the CALL transcript, which is short and must stay intact: a
        severed `[Called tool 'x' with {…` is malformed JSON in the history, and
        the models this protocol exists for imitate what they read.
        """
        role = m.get("role")
        if role == "tool":
            return True
        content = m.get("content")
        return (role == "user" and isinstance(content, str)
                and content.startswith(prompts.TOOL_RESULTS_PREFIX))

    def _trim_tool_results(self, messages: list[dict], budget: int,
                           total: int) -> tuple[list[dict], int]:
        """Shrink tool results, OLDEST first, until the estimate fits `budget`.

        Deliberately breaks the "tool results are never truncated" rule of the
        executor's sliding window, and only here: at this point the alternative
        is not a fuller context, it is a failed turn. Oldest first because the
        model is about to reason from the most RECENT result, and the last one
        is trimmed only if nothing else was enough. Every cut is DECLARED, or
        the model reads a severed page as a finished one.
        """
        result = list(messages)
        idx = [i for i, m in enumerate(result) if self.is_tool_scaffolding(m)]
        if not idx:
            return result, total
        # The newest result goes last in line, not out of it.
        for i in idx[:-1] + [idx[-1]]:
            if total <= budget:
                break
            content = result[i].get("content")
            if not isinstance(content, str):
                continue
            was = self._estimate_tokens(content)
            keep = max(0, min(was, budget - (total - was)))
            head = content[:keep * len(content) // was] if keep else ""
            # A cut that saves almost nothing still DECLARES itself, which reads
            # as "there was more" on a result that is in fact complete. Skip it
            # and let the next (older) message carry the reduction.
            if len(content) - len(head) < _MIN_TRIM_CHARS:
                continue
            trimmed = head + _TRUNCATION_NOTE
            result[i] = {**result[i], "content": trimmed}
            total += self._estimate_tokens(trimmed) - was
            log.warning("Trimmed a tool result from %d to %d chars to fit the context",
                        len(content), len(trimmed))
        return result, total

    def _truncate_messages(self, messages: list[dict], max_tokens: int,
                           reserve: int = 0) -> list[dict]:
        """Best-effort context guard: if the estimated total exceeds the budget,
        trim the tool results (oldest first), then the LAST user message (the
        other usual overflow source: pasted files). Earlier history is already
        capped by the executor's sliding window.

        `reserve` is what the payload costs BESIDE the messages — the tool
        definitions and the room the answer needs. Without it the guard measures
        the wrong thing: it passed a payload that the server then refused for
        104 tokens (observed 2026-08-27, a librarian reading five PDF pages).
        """
        max_tokens = max(512, max_tokens - reserve)
        total = sum(self._estimate_tokens(m.get("content") or "") for m in messages)
        if total <= max_tokens:
            return messages
        messages, total = self._trim_tool_results(messages, max_tokens, total)
        if total <= max_tokens:
            return messages

        # Reserve tokens for system prompt + response
        system_tokens = self._estimate_tokens(messages[0].get("content", "")) if messages else 0
        reserve = system_tokens + 512  # 512 tokens for response
        available = max_tokens - reserve
        if available < 200:
            available = 200

        result = list(messages)
        # Find and truncate the longest user message
        for i in range(len(result) - 1, -1, -1):
            if result[i].get("role") == "user":
                content = result[i].get("content", "")
                if not isinstance(content, str):
                    break  # multimodal content (images) — do not slice
                content_tokens = self._estimate_tokens(content)
                if content_tokens > available:
                    max_chars = available * len(content) // content_tokens
                    truncated = content[:max_chars]
                    # Cut at last sentence/paragraph boundary
                    for sep in ["\n\n", "\n", ". ", ", "]:
                        idx = truncated.rfind(sep)
                        if idx > max_chars // 2:
                            truncated = truncated[:idx + len(sep)]
                            break
                    result[i] = {**result[i], "content": truncated + "\n\n[... testo troncato per limiti del modello]"}
                    log.warning("Truncated user message from %d to %d chars (est. %d -> %d tokens)",
                                len(content), len(truncated), content_tokens, self._estimate_tokens(truncated))
                break
        return result

    async def _context_budget(self) -> int:
        """Token budget for one request, resolved once per provider instance.

        Ask the model server instead of trusting a hand-typed number: llama.cpp
        reports its per-slot n_ctx, Ollama the loaded/trained window. An
        explicit config value still wins (see model_probe.resolve).
        """
        if self._ctx_budget is None:
            self._ctx_budget = await model_probe.context_budget(
                self.config, client=self._client
            )
            log.debug("Context budget for '%s': %d tokens",
                      self.config.id, self._ctx_budget)
        return self._ctx_budget

    async def _max_output(self) -> int:
        """The per-request output cap, resolved once per provider instance.

        Same shape as _context_budget, one asymmetry: a cap discovered from a
        400 (_MAX_TOKENS_CAPS) beats everything, INCLUDING an explicit config
        value. The endpoint has stated its own ceiling; honouring a higher
        number typed in the form would just fail the turn again.
        """
        if self._max_out is None:
            budget = await model_probe.max_output_budget(
                self.config, client=self._client
            ) or FALLBACK_MAX_OUTPUT
            known = _MAX_TOKENS_CAPS.get(self._caps_key)
            self._max_out = min(budget, known) if known else budget
            log.debug("Output cap for '%s': %d tokens",
                      self.config.id, self._max_out)
        return self._max_out

    async def _reasoning_state(self) -> tuple[bool, str]:
        """Can this model's reasoning be switched, and with which argument?

        Resolved once per provider instance off the (cached) probe. When the
        answer is "not switchable" nothing is sent — which is exactly what
        happened before this existed, so an unknown model behaves as it always
        did instead of collecting a 400.
        """
        if self._reasoning is None:
            try:
                info = await model_probe.probe(self.config, client=self._client)
                st = model_probe.reasoning_support(self.config, info)
                self._reasoning = (bool(st["supported"]), st["kwarg"])
            except Exception:  # a probe must never break a turn
                self._reasoning = (False, model_probe.DEFAULT_REASONING_KWARG)
        return self._reasoning

    async def _settle_tool_support(self, after_load: bool = False) -> None:
        """Fall back to the text protocol when a local server's chat template
        cannot render `tools` (llama.cpp says so in /props): the server drops
        them and still answers 200, so the model never sees them and invents
        their results. Auto mode only, an explicit config value always wins.
        A remote API is not asked: it would cost a round-trip for an answer
        only a local probe gives.

        ``after_load``: a router model not loaded at turn start showed no
        template; the call that just loaded it lets the probe look again.
        """
        if self.supports_tools is not None or not self.backend.local:
            return
        try:
            info = await model_probe.probe(self.config, client=self._client)
            if after_load and info.get("loaded") is False:
                info = await model_probe.probe(self.config, client=self._client, force=True)
        except Exception:  # a probe must never break a turn
            return
        if info.get("tools") is False:
            self.supports_tools = False

    @staticmethod
    def _local_output_cap(max_ctx: int) -> int:
        """The runaway backstop for a local model, sized to its window.

        A pure function of the ALREADY-narrowed window, so it is the same
        whether the number came from the probe or from a refusal.
        """
        return max(_LOCAL_OUTPUT_MIN,
                   min(_LOCAL_OUTPUT_MAX, max_ctx // _LOCAL_OUTPUT_DIVISOR))

    @property
    def _uncapped_output(self) -> bool:
        """No local runaway backstop on the output: the model runs elsewhere."""
        return self.backend.uncapped_output(self.config.model)

    def _build_payload(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        temperature: float | None,
        stream: bool,
        max_ctx: int,
        reasoning_kwarg: str | None = None,
        max_out: int | None = None,
    ) -> dict:
        """The request, built in the OpenAI shape and handed to the provider's
        to_wire() last. `max_out` is the output cap of a provider that requires
        one (see _max_output); None leaves the local backstop in charge."""
        payload = {
            "model": self.config.model,
            "messages": messages,
            "stream": stream,
        }
        # Only include tools if model supports them
        if tools and self.supports_tools is not False:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if temperature is not None:
            payload["temperature"] = temperature
        elif self.config.options.get("temperature") is not None:
            payload["temperature"] = self.config.options["temperature"]

        # Sampling passthrough, only what this provider accepts: an API answers
        # 400 to a parameter it does not know.
        for key in self.backend.sampling:
            if key in self.config.options:
                payload[key] = self.config.options[key]

        # Arguments for the server's chat template. Local only (a remote
        # gateway renders the template itself and 400s on the field), and
        # forwarded verbatim because the keys belong to the template, not to
        # us — the escape hatch for anything this code does not model, such as
        # gpt-oss's string-valued `reasoning_effort`.
        template_args = self.config.options.get("chat_template_kwargs")
        if self.backend.local and isinstance(template_args, dict):
            payload["chat_template_kwargs"] = dict(template_args)
        if self.backend.local and self.response_format:
            payload["response_format"] = self.response_format

        self.backend.shape(payload, self.config)

        # The window this call actually gets. Narrowed here, above the output
        # cap, because the cap is derived FROM it: a ceiling learned from a 400
        # has to shrink the answer too, not just the messages.
        learned = _CTX_CAPS.get(self._caps_key)
        if learned:
            max_ctx = min(max_ctx, learned)

        # Cap a single response so a small LOCAL model can't run away into an
        # infinite repetition loop (a hard backstop even without a repeat
        # penalty). Scaled to the window — see _LOCAL_OUTPUT_DIVISOR — because
        # the same number cannot be both a backstop on a 4k model and enough
        # room on a 64k one. Remote providers don't need this crutch and some
        # reject a low cap or the `max_tokens` name outright, so it's only
        # applied when explicitly set for them. Overridable per model via
        # options; 0 disables.
        if max_out:
            max_tokens = max_out
        else:
            default_max = (None if self._uncapped_output
                           else self._local_output_cap(max_ctx))
            max_tokens = self.config.options.get("max_tokens", default_max)
        if max_tokens:
            payload["max_tokens"] = max_tokens

        # The thinking switch, said the way this provider says it. After the
        # sampler and the cap, which some wires derive it from or drop for it.
        # On the template it wins over the escape hatch above on its own key,
        # because it is the per-turn decision and that blob is a static
        # default. This matters beyond latency: Qwen3.5 reasons without limit
        # by default, so a turn whose entire output cap is spent reasoning
        # returns EMPTY content.
        if self.reasoning is not None and reasoning_kwarg:
            self.backend.apply_reasoning(payload, self.reasoning, reasoning_kwarg)

        # Re-apply what this endpoint demanded alongside `tools` — BEFORE the
        # fixes below, so a later "drop this param" verdict still wins.
        if "tools" in payload:
            for key, value in self._tools_param_adds.items():
                payload.setdefault(key, value)

        # Re-apply what this endpoint already told us it doesn't accept. The
        # "tools" sentinel is NOT a payload fix: it acts through supports_tools
        # above (and an explicit supports_tools=True must be able to override it).
        for key, replacement in self._param_fixes.items():
            if key != "tools" and key in payload:
                value = payload.pop(key)
                if replacement:
                    payload[replacement] = value

        # Fit the context window (probed, not guessed) — LAST, so the reserve
        # can be measured against the finished payload: the tool definitions are
        # part of the prompt, and the answer needs room beside it. Before the
        # translation, because the estimator reads the OpenAI shapes.
        payload["messages"] = self._truncate_messages(
            payload["messages"], max_ctx, reserve=self._payload_overhead(payload))
        # After the fit, which finds the tool results by how a message starts.
        if self._caps_key in _ALTERNATING:
            payload["messages"] = self._merge_consecutive(
                payload["messages"], ("user", "assistant"))
        return self.backend.to_wire(payload)

    def _payload_overhead(self, payload: dict) -> int:
        """What the payload costs beside the messages: tool schemas + answer room."""
        tools = payload.get("tools") or []
        overhead = self._estimate_tokens(json.dumps(tools)) if tools else 0
        overhead += (payload.get("max_tokens")
                     or payload.get("max_completion_tokens") or 0)
        return overhead + 64  # chat-template scaffolding per message

    # ------------------------------------------------------------------
    # How full is the context — ONE definition, three readers: the executor's
    # in-turn demotion, the last-resort trim below, and the UI gauge.
    # ------------------------------------------------------------------
    def token_ratio(self) -> float:
        """The correction for this model's tokenizer: learned if we have been
        refused once, else the conservative floor (see _RATIO_FLOOR)."""
        return _TOKEN_RATIOS.get(self._caps_key, _RATIO_FLOOR)

    def _learn_ratio(self, used: int, estimated: int) -> float:
        """Record what the endpoint says a payload we estimated at `estimated`
        actually cost, and return the ratio now in force.

        `estimated` MUST already include the tool schemas: `used` is the whole
        request, and dividing it by a messages-only estimate conflates the
        per-character under-count with the overhead — which is then subtracted a
        second time by the caller. On the measured turn that produced 1.39
        against a true 1.135, i.e. it threw away ~1900 tokens of usable window.
        """
        if estimated > 0 and used > 0:
            ratio = min(_RATIO_MAX, max(1.0, used / estimated))
            _TOKEN_RATIOS[self._caps_key] = max(
                _TOKEN_RATIOS.get(self._caps_key, _RATIO_FLOOR), ratio)
        return self.token_ratio()

    def estimate_payload_tokens(self, messages: list[dict],
                                tools: list[dict] | None = None) -> int:
        """Ratio-corrected estimate of what `messages` (+ `tools`) will cost."""
        est = sum(self._estimate_tokens(m.get("content") or "") for m in messages)
        if tools:
            est += self._estimate_tokens(json.dumps(tools))
        return int(est * self.token_ratio())

    async def context_state(self, messages: list[dict],
                            tools: list[dict] | None = None) -> dict:
        """``{window, used, reserve, fit, source, ratio}`` — how full we are.

        `window` applies the _CTX_CAPS clamp, which `_context_budget()` alone
        does NOT: that clamp lives in _build_payload, so a caller asking the
        probe directly would decide "we fit" against a window this provider is
        about to shrink — and the 400-then-trim dance would come straight back.

        `fit` is what the MESSAGES may cost, i.e. the window minus the tool
        schemas and the room the answer needs. Deciding against the raw window
        is the bug `reserve=` was added to fix.
        """
        # The executor asks this before building the system prompt, which is
        # where the text protocol's instructions go.
        await self._settle_tool_support()
        window = await self._context_budget()
        learned = _CTX_CAPS.get(self._caps_key)
        source = "served"
        if learned and learned < window:
            window, source = learned, "learned"
        max_out = self.config.options.get("max_tokens")
        if max_out is None:
            max_out = 0 if self._uncapped_output else 2048
        reserve = (self._estimate_tokens(json.dumps(tools)) if tools else 0)
        reserve += int(max_out or 0) + 64
        return {
            "window": window,
            "used": self.estimate_payload_tokens(messages, tools),
            "reserve": reserve,
            "fit": max(512, window - reserve),
            "source": source,
            "ratio": round(self.token_ratio(), 3),
        }

    async def _own_transport(self, messages: list[dict]) -> AsyncIterator[dict]:
        """One turn through a provider that is not an HTTP endpoint (the CLI).

        It takes a single text turn: no tool schemas, no sampler. So the history
        is put in the text protocol first (a history recorded with a
        native-tools model carries role:tool entries) and fitted to the window
        here, and the provider only carries it.
        """
        messages = self._truncate_messages(
            self._sanitize_messages(messages), await self._context_budget(),
            reserve=FALLBACK_MAX_OUTPUT)
        request, chunks = self.backend.open_stream(self.config, messages, self.reasoning)
        trace.call(self.trace_label, self._endpoint, request)
        seen_text, seen_reasoning = "", ""
        try:
            # aclosing: the stop button closes this generator mid-stream, and
            # the provider's must close with it (the CLI process is killed there).
            async with aclosing(chunks):
                async for chunk in chunks:
                    seen_text, seen_reasoning = _accumulate(
                        chunk, seen_text, seen_reasoning, {})
                    yield chunk
        except RuntimeError as e:
            trace.reply(self.trace_label, "", error=str(e))
            raise
        trace.reply(self.trace_label, seen_text, None, seen_reasoning)

    async def chat_completion_stream(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[dict]:
        """Every model call, whoever makes it. Masking (app.engine.privacy)
        happens HERE, once, before the split between HTTP and the CLI: so the
        trace records what actually left, and nothing upstream changes."""
        masked = await privacy.mask_call(self.config, messages, tools)
        self.last_masked = ()
        self.last_mask_degraded = False
        self.last_pictures_withheld = 0
        if masked is None:
            async with aclosing(self._stream(messages, tools, temperature)) as chunks:
                async for chunk in chunks:
                    yield chunk
            return
        messages, tools, unmasker, degraded, withheld = masked
        # A detector that did not answer: the call left with the rules and
        # the dictionary only, and the chat says so under the reply.
        self.last_mask_degraded = degraded
        self.last_pictures_withheld = withheld
        try:
            async with aclosing(self._stream(messages, tools, temperature)) as chunks:
                async for chunk in chunks:
                    yield unmasker.feed(chunk)
            tail = unmasker.flush()
            if tail is not None:
                yield tail
        finally:
            # A stopped answer still says what it hid and what it put back.
            self.last_masked = tuple(unmasker.values)

    async def _stream(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[dict]:
        if self.backend.open_stream is not None:
            async for chunk in self._own_transport(messages):
                yield chunk
            return
        reasoning_supported, reasoning_kwarg = await self._reasoning_state()
        payload = self._build_payload(
            messages, tools, temperature, stream=True,
            max_ctx=await self._context_budget(),
            reasoning_kwarg=reasoning_kwarg if reasoning_supported else None,
            max_out=await self._max_output() if self.backend.requires_max_tokens else None)

        # A 400 from an OpenAI-compatible endpoint usually means "this model
        # doesn't accept that field" rather than a real failure: adapt the
        # payload (drop the rejected param — or add one the endpoint demands
        # next to `tools` — then fall back to no tools) and retry until
        # nothing is left to adapt. Bound = every droppable param + the
        # reasoning_effort add + the no-tools fallback + merging same-role turns
        # (again after that fallback), plus the final attempt.
        # EVERY model call is traced here, whoever made it: this is the one
        # choke point, which is why the auto-routing classifier and the memory
        # compactor show up in the log without knowing anything about it.
        attempt = 0
        transient = 0
        # Only for the trace: what the window holds, estimated before the call,
        # and what the endpoint says the call cost, read off the stream.
        context = None
        if trace.enabled():
            try:
                context = await self.context_state(messages, tools)
            except Exception:  # a trace must never cost the call
                context = {}
        window = (context or {}).get("window", 0)
        for _ in range(len(DROPPABLE_PARAMS) + 5 + _TRANSIENT_RETRIES):
            attempt += 1
            label = (self.trace_label if attempt == 1
                     else f"{self.trace_label} retry {attempt}")
            trace.call(label, self._endpoint, payload, context)
            seen_text, seen_tools, seen_reasoning = "", {}, ""
            stats: dict = {}
            async with self._client.stream("POST", self._endpoint, json=payload) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    detail = self._error_message(body)
                    if resp.status_code in _TRANSIENT_STATUSES and transient < _TRANSIENT_RETRIES:
                        transient += 1
                        delay = min(2 ** transient, 16)
                        log.warning("Model '%s' is busy (HTTP %s) — retrying in %ss (%d/%d)",
                                    self.config.model, resp.status_code, delay,
                                    transient, _TRANSIENT_RETRIES)
                        trace.reply(label, "", error=f"HTTP {resp.status_code} "
                                                     f"({detail or 'busy'}) — retrying "
                                                     f"in {delay}s")
                        await asyncio.sleep(delay)
                        continue
                    if resp.status_code == 400 and self._adapt_payload(payload, detail):
                        log.warning("Model '%s' rejected the request (%s) — retrying adapted",
                                    self.config.model, detail or "no detail")
                        trace.reply(label, "", error=f"HTTP 400 ({detail or 'no detail'}) "
                                                     f"— payload adapted, retrying")
                        continue
                    # Nothing left to adapt (or 401/404/500...): surface the
                    # provider's own message when there is one — "credit
                    # balance is too low" beats a bare "400 Bad Request" in
                    # the chat UI (the executor shows str(exception)).
                    self._log_error_body(body, streaming=True)
                    trace.reply(label, "", error=f"HTTP {resp.status_code}: "
                                                 f"{detail or body[:400]!r}")
                    if detail:
                        raise RuntimeError(
                            f"LLM provider error (HTTP {resp.status_code}): {detail}")
                    resp.raise_for_status()

                if self.supports_tools is None and "tools" in payload:
                    # A downgrade here makes the executor redo the round with
                    # the text protocol (see its tools_downgrade_retried).
                    await self._settle_tool_support(after_load=True)
                    if self.supports_tools is None:
                        self.supports_tools = True
                # What the provider's translation keeps across one response.
                state: dict = {}
                # Read per attempt: a 400 may have renamed the field.
                cap = (payload.get("max_tokens")
                       or payload.get("max_completion_tokens"))
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if line.startswith("data: ") and line != "data: [DONE]":
                        try:
                            chunk = json.loads(line[6:])
                        except json.JSONDecodeError:
                            continue
                        if context is not None:
                            trace.collect_usage(chunk, stats)
                        for out in self.backend.chunks(chunk, state, cap):
                            seen_text, seen_reasoning = _accumulate(
                                out, seen_text, seen_reasoning, seen_tools)
                            yield out
                trace.reply(label, seen_text,
                            [seen_tools[k] for k in sorted(seen_tools)] or None,
                            seen_reasoning, stats=stats if context is not None else None,
                            window=window)
                return

        # Unreachable: each adaptation can fire at most once per payload.
        raise RuntimeError(f"Model '{self.config.model}' kept rejecting the request")

    def _adapt_payload(self, payload: dict, detail: str) -> bool:
        """Make a 400-rejected payload acceptable, if we can tell how.

        Returns True when the payload was changed and the call is worth
        retrying. Named fields go first (a rejected `temperature` is not a
        reason to give up tool calling), then params an endpoint demands next
        to `tools` (reasoning_effort), and the no-tools fallback last.
        """
        low = detail.lower()

        ctx = _ctx_from_error(detail)
        if ctx:
            # The refusal names the real window, so learn it and re-fit — the
            # same shape as the max_tokens cap above. This branch has to come
            # FIRST: a context overflow says nothing about tool support, but the
            # no-tools branch at the bottom catches every unexplained 400, so
            # without it one long payload downgraded a tool-capable model to the
            # text protocol process-wide, then failed anyway on the same
            # overflow — and reported llama.cpp's complaint about the rebuilt
            # message list instead of the real cause (observed 2026-08-27).
            used, limit = ctx
            _CTX_CAPS[self._caps_key] = limit
            self._ctx_budget = limit
            msgs = payload.get("messages") or []
            before = sum(self._estimate_tokens(m.get("content") or "") for m in msgs)
            # Learn how far off the estimate is, against the WHOLE payload — see
            # _learn_ratio: dividing `used` by a messages-only figure double-counts
            # the overhead and over-trims by ~14% of the window, for good.
            ratio = self._learn_ratio(
                used, before + self._estimate_tokens(json.dumps(payload.get("tools") or [])))
            budget = int((limit - self._payload_overhead(payload)) / ratio)
            payload["messages"] = self._truncate_messages(msgs, budget)
            after = sum(self._estimate_tokens(m.get("content") or "")
                        for m in payload["messages"])
            if after < before:
                log.warning("Model '%s' context is %d tokens (payload cost %d); "
                            "trimmed est. %d -> %d", self.config.id, limit, used,
                            before, after)
                return True
            # Nothing left to trim: surface the real error instead of trading it
            # for a misleading one.
            return False

        if "must alternate" in low:
            _ALTERNATING.add(self._caps_key)
            before = payload.get("messages") or []
            merged = self._merge_consecutive(before, ("user", "assistant"))
            if len(merged) < len(before):
                payload["messages"] = merged
                return True
            # Nothing to merge: role:tool turns are what breaks the alternation,
            # and the no-tools branch at the bottom rewrites those.

        for key in DROPPABLE_PARAMS:
            if key not in payload or key not in low:
                continue
            if key in self._tools_param_adds:
                # A parameter THIS endpoint was told to want next to `tools`
                # (reasoning_effort): the refusal is about the combination, and
                # the rung below — give up the tools — is the one for it.
                # Dropping it here would undo the rung above and loop, none ->
                # absent -> none, with a real 400 at every iteration.
                continue
            if key == "max_tokens" and self.backend.requires_max_tokens:
                # Required by this API: dropping it would only trade
                # this 400 for another. But the refusal NAMES the model's real
                # ceiling, so clamp to it and retry — a value that is too high
                # (typed into the form, or a probe that never ran) self-corrects
                # instead of failing the turn. Remembered process-wide so the
                # next turn starts at the ceiling.
                cap = _clamp_from_error(detail, payload["max_tokens"])
                if cap is None:
                    continue  # unparseable: surface the original error
                payload["max_tokens"] = cap
                _MAX_TOKENS_CAPS[self._caps_key] = cap
                self._max_out = cap
                log.warning("Model '%s' caps output at %d tokens; clamped",
                            self.config.id, cap)
                return True
            # Some models want the same value under a different name.
            replacement = ("max_completion_tokens"
                           if key == "max_tokens" and "max_completion_tokens" in low
                           else None)
            value = payload.pop(key)
            if replacement:
                payload[replacement] = value
            self._param_fixes[key] = replacement
            return True

        if ("tools" in payload and "reasoning_effort" in low
                and payload.get("reasoning_effort") != "none"):
            # "Function tools with reasoning_effort are not supported ... set
            # reasoning_effort to 'none'": the refusal names its own fix, and
            # taking it keeps native tool calling. The != "none" guard stops
            # this from re-sending an identical payload if the endpoint rejects
            # the combination anyway — the next 400 then falls through to the
            # no-tools branch below.
            payload["reasoning_effort"] = "none"
            self._tools_param_adds["reasoning_effort"] = "none"
            return True

        if "tools" in payload:
            # Retry without tools, with tool messages sanitized out of the
            # conversation (models that reject `tools` also reject role:tool).
            # Remembered process-wide so later runs start in text mode.
            self.supports_tools = False
            self._param_fixes["tools"] = None
            payload.pop("tools", None)
            payload.pop("tool_choice", None)
            if not self.backend.translates:
                # A translated payload carries its own message shape; the
                # sanitizer only understands the OpenAI one (and Anthropic,
                # the translating provider, never rejects native tools anyway).
                payload["messages"] = self._sanitize_messages(payload["messages"])
            return True

        return False

    @staticmethod
    def _error_message(body: bytes) -> str:
        """The provider's human-readable error message, if the body carries one."""
        try:
            err_body = json.loads(body)
            return err_body.get("error", {}).get("message", "") or str(err_body)
        except Exception:
            return body[:200].decode(errors="replace") if body else ""

    @classmethod
    def _log_error_body(cls, body: bytes, streaming: bool = False) -> None:
        """Log the provider's error message, if the body carries one."""
        err_msg = cls._error_message(body)
        if err_msg:
            log.error("LLM %serror detail: %s", "stream " if streaming else "", err_msg)

    def explain_error(self, e: Exception) -> str:
        """Turn a transport exception into a sentence that names the fix.

        The raw httpx text is "All connection attempts failed" — no provider, no
        URL, nothing to act on — and it travels untouched from the executor to
        the chat bubble, the Telegram reply and the autonomy log. This is the
        only class that knows which backend it was talking to and where, so it
        is the only place that can say so.

        The original message is always appended: httpcore raises ConnectError
        for TLS and DNS failures too, so "is it running?" must never be the
        whole answer. Anything that is not a transport error keeps today's text.
        """
        try:
            base = (self.config.base_url or "").rstrip("/")
            detail = str(e) or type(e).__name__
            if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                return f"{self.backend.unreachable_hint(base)} ({detail})"
            if isinstance(e, httpx.ReadTimeout):
                # The opposite advice: the model is there, it is just slow.
                timeout = self.config.options.get("request_timeout", 600)
                return (f"'{self.config.model}' at {base} did not answer within "
                        f"{timeout}s. Raise request_timeout in the model's "
                        f"options, or use a smaller model. ({detail})")
            return detail
        except Exception:  # pragma: no cover — runs inside an except block
            return str(e) or type(e).__name__

    async def close(self):
        await self._client.aclose()
