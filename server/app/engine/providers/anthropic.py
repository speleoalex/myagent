"""Anthropic Messages API: a translating provider.

The rest of the app speaks OpenAI chat completions end to end, so requests are
translated on the way out (``to_wire``) and SSE events back into
``{"choices":[{"delta":...}]}`` chunks on the way in (``chunks``): executor,
ReasoningSplitter and memory compactor never see the difference.

Probe: GET /v1/models/{id} declares max_input_tokens (the context window) AND
max_tokens, the per-request OUTPUT cap the Messages API 400s on. It is the only
provider here that states one.
"""
from __future__ import annotations

import json
import logging

from app.engine.providers.base import PROBE_TIMEOUT, Provider, first_int, output_note

log = logging.getLogger(__name__)

API_VERSION = "2023-06-01"

# Smallest thinking budget the API accepts (it 400s below this), and therefore
# the floor of the budget carved out of max_tokens.
MIN_THINKING = 1024


def tool(definition: dict) -> dict:
    """OpenAI function definition -> Anthropic tool definition."""
    func = definition.get("function", definition)
    return {
        "name": func.get("name", ""),
        "description": func.get("description", ""),
        "input_schema": func.get("parameters") or {"type": "object", "properties": {}},
    }


def user_blocks(content) -> list[dict]:
    """OpenAI user content (string or multimodal parts) -> content blocks."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content.strip() else []
    blocks: list[dict] = []
    if not isinstance(content, list):
        return blocks
    for part in content:
        if not isinstance(part, dict):
            continue
        ptype = part.get("type")
        if ptype == "text":
            text = part.get("text", "")
            if text.strip():
                blocks.append({"type": "text", "text": text})
        elif ptype == "image_url":
            url = (part.get("image_url") or {}).get("url", "")
            if url.startswith("data:"):
                # data:<media_type>;base64,<data>
                header, _, data = url.partition(",")
                media_type = header[5:].split(";", 1)[0] or "image/png"
                blocks.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": data},
                })
            elif url:
                blocks.append({"type": "image", "source": {"type": "url", "url": url}})
        else:
            # e.g. input_audio: the Messages API has no audio input.
            log.warning("Anthropic provider: dropping unsupported content part type %r", ptype)
    return blocks


def system_text(messages: list[dict]) -> str:
    """The system entries, hoisted out of an OpenAI-style history."""
    return "\n\n".join(
        m["content"] for m in messages
        if m.get("role") == "system" and isinstance(m.get("content"), str)
    )


def messages(history: list[dict]) -> list[dict]:
    """OpenAI-style history -> Anthropic messages.

    system entries are hoisted by the caller; assistant tool_calls become
    tool_use blocks and role:"tool" results become tool_result blocks in a user
    message. Same-role neighbours are merged (tool results MUST land in one user
    turn for parallel calls, and it keeps the strict user-first alternation
    happy)."""
    out: list[dict] = []

    def append(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for m in history:
        role = m.get("role")
        if role == "system":
            continue
        if role == "tool":
            append("user", [{
                "type": "tool_result",
                "tool_use_id": m.get("tool_call_id", ""),
                "content": str(m.get("content") or ""),
            }])
        elif role == "assistant":
            blocks = []
            content = m.get("content")
            if isinstance(content, str) and content.strip():
                # Never emit an empty text block: the API rejects it.
                blocks.append({"type": "text", "text": content})
            for tc in m.get("tool_calls") or []:
                func = tc.get("function", {})
                try:
                    args = json.loads(func.get("arguments") or "{}")
                except (json.JSONDecodeError, TypeError):
                    args = {}
                if not isinstance(args, dict):
                    args = {}
                blocks.append({
                    "type": "tool_use",
                    "id": tc.get("id", ""),
                    "name": func.get("name", ""),
                    "input": args,
                })
            append("assistant", blocks)
        else:
            append("user", user_blocks(m.get("content")))
    return out


def chunks(event: dict, tool_idx: dict[int, int], cap: int | None = None) -> list[dict]:
    """One Anthropic SSE event -> zero or more OpenAI-style stream chunks.

    tool_idx maps the event's content-block index to the OpenAI tool_call index
    the executor accumulates on (input_json_delta carries only the block index,
    and text blocks in between must not shift tool indices). `cap` is the output
    cap the request carried, for the cut-off note.
    """
    etype = event.get("type")
    if etype == "content_block_start":
        block = event.get("content_block") or {}
        if block.get("type") == "tool_use":
            idx = len(tool_idx)
            tool_idx[event.get("index", 0)] = idx
            return [{"choices": [{"delta": {"tool_calls": [{
                "index": idx,
                "id": block.get("id", ""),
                "type": "function",
                "function": {"name": block.get("name", ""), "arguments": ""},
            }]}}]}]
        return []
    if etype == "content_block_delta":
        delta = event.get("delta") or {}
        dtype = delta.get("type")
        if dtype == "text_delta":
            return [{"choices": [{"delta": {"content": delta.get("text", "")}}]}]
        if dtype == "thinking_delta":
            # Lands on the reasoning channel via ReasoningSplitter.
            return [{"choices": [{"delta": {"reasoning_content": delta.get("thinking", "")}}]}]
        if dtype == "input_json_delta":
            idx = tool_idx.get(event.get("index", 0))
            if idx is None:
                return []
            return [{"choices": [{"delta": {"tool_calls": [{
                "index": idx,
                "function": {"arguments": delta.get("partial_json", "")},
            }]}}]}]
        return []
    if etype == "message_delta":
        stop = (event.get("delta") or {}).get("stop_reason")
        if stop == "refusal":
            # Safety classifiers decline with HTTP 200: without this the user
            # would just see an empty reply.
            details = event.get("delta", {}).get("stop_details") or {}
            note = details.get("explanation") or ""
            text = "[Request declined by the provider's safety filters"
            text += f": {note}]" if note else ".]"
            return [{"choices": [{"delta": {"content": text}}]}]
        if stop == "max_tokens":
            # The hard output cap cut the turn off mid-generation. See
            # output_note for why this cannot stay silent.
            return [{"choices": [{"delta": {"content": output_note(cap)}}]}]
        return []
    if etype == "error":
        message = (event.get("error") or {}).get("message", "unknown error")
        raise RuntimeError(f"Anthropic stream error: {message}")
    # ping, message_start, content_block_stop, message_stop
    return []


class Anthropic(Provider):
    name = "anthropic"
    label = "Anthropic (Claude API)"
    default_url = "https://api.anthropic.com"
    remote = True
    requires_max_tokens = True
    translates = True
    # frequency/presence penalty don't exist here; top_k does.
    sampling = ("top_p", "top_k")

    def headers(self, api_key):
        headers = {"anthropic-version": API_VERSION}
        if api_key:
            headers["x-api-key"] = api_key
        return headers

    def endpoint(self, base):
        if not base.endswith("/v1"):
            base = f"{base}/v1"
        return f"{base}/messages"

    def in_cloud(self, model):
        return True

    def apply_reasoning(self, payload, on, kwarg):
        """Extended thinking. Only reached when the model is declared to reason
        (ModelConfig.supports_reasoning): no Anthropic API says which models
        have it, and the ones that don't answer 400."""
        if not on:
            payload["thinking"] = {"type": "disabled"}
            return
        # budget_tokens is carved OUT of max_tokens and the API demands it be
        # both >= 1024 and strictly less; half the cap leaves the answer the
        # other half. Too small a cap means there is no room to think in, and
        # silently thinking with none left to answer is the failure this whole
        # switch exists to avoid.
        max_out = payload["max_tokens"]
        budget = max(MIN_THINKING, max_out // 2)
        if budget < max_out:
            payload["thinking"] = {"type": "enabled", "budget_tokens": budget}
            # Thinking fixes the sampler: the API rejects an explicit
            # temperature other than 1, and top_p/top_k outright.
            for key in ("temperature", "top_p", "top_k"):
                payload.pop(key, None)

    def to_wire(self, payload):
        wire = dict(payload)
        history = wire.pop("messages")
        tools = wire.pop("tools", None)
        wire.pop("tool_choice", None)
        wire["messages"] = messages(history)
        system = system_text(history)
        if system:
            wire["system"] = system
        if tools:
            wire["tools"] = [tool(t) for t in tools]
            wire["tool_choice"] = {"type": "auto"}
        return wire

    def chunks(self, chunk, state, cap):
        # The SSE `event:` lines are redundant (the type is inside the data
        # JSON) and never reach here.
        return chunks(chunk, state, cap)

    async def probe(self, client, base, c, out):
        if not base.endswith("/v1"):
            base = f"{base}/v1"
        model = (c.get("model") or "").strip()
        if not model:
            return
        resp = await client.get(f"{base}/models/{model}", timeout=PROBE_TIMEOUT)
        resp.raise_for_status()
        d = resp.json()
        out["reachable"] = True
        out["served_model"] = d.get("id") or out["served_model"]
        out["n_ctx_max"] = first_int(d.get("max_input_tokens"))
        # Careful: this key means the OUTPUT cap here, while the same name on an
        # OpenAI-compatible listing (and in ModelConfig.options) means the value
        # WE request. Never read one as the other — that is how a 1M context
        # window becomes a 1M max_tokens and a 400.
        out["max_output"] = first_int(d.get("max_tokens"))


PROVIDER = Anthropic()
