"""What a model provider is, and the default behaviour: an OpenAI-compatible server.

The rest of the app speaks OpenAI chat completions end to end (messages, tools,
stream chunks), so a provider on that wire only states where it differs, and a
provider on another wire translates on the way out (``to_wire``) and on the way
in (``chunks``). ``LLMProvider`` keeps everything that is the same for all of
them: retries, the 400 adaptations, fitting the context window, the trace.

Leaf module: it imports nothing from the engine, which imports it.
"""
from __future__ import annotations

PROBE_TIMEOUT = 6.0

# Every OpenAI-compatible API accepts these; only a server we run accepts the
# extended set. A remote API answers 400 to a field it does not know.
STANDARD_SAMPLING = ("top_p", "frequency_penalty", "presence_penalty")
LOCAL_SAMPLING = ("top_k", "repeat_penalty", "repeat_last_n", "min_p")

# Context window when nothing declares one. Remote windows are large: this is
# only a safety net.
FALLBACK_REMOTE = 32768

#: How the output-cap note starts: whoever must tell a cut reply from a whole
#: one (the memory compactor discards a cut summary) matches on this.
OUTPUT_TRUNCATED = "[Output truncated: this reply hit the max_tokens cap"


def output_note(cap: int | None) -> str:
    """Added to a reply the OUTPUT cap cut off mid-generation.

    Staying silent here is the worst outcome: when the cut lands inside a tool
    call's input_json_delta the executor gets unparseable arguments and the
    model retries blind, and when the model burns the cap on its reasoning the
    turn ends with an empty reply — a mail correspondent got "(no reply)"
    (observed 2026-11-11, deepseek-v4.1-flash:cloud). Content and not an `error`
    event, like the refusal note: whatever was generated is still worth keeping,
    and the note lands in the turn the model reads back.

    `cap` is what the request carried, None when it carried no cap and the
    provider applied its own: a number invented here (it used to fall back to
    8192 whatever was sent) misleads whoever reads the note.
    """
    limit = cap if cap else "the provider's own limit"
    return (f"\n\n{OUTPUT_TRUNCATED} "
            f"({limit}). Nothing above is necessarily complete. Raise "
            f"max_tokens in the model options, or produce less per call "
            f"— write a large file in several smaller pieces.]")


def first_int(*values) -> int | None:
    """The first positive int among `values` (a bool is not a number here)."""
    for v in values:
        if isinstance(v, bool):
            continue
        if isinstance(v, int) and v > 0:
            return v
    return None


def models_url(base: str) -> str:
    """Accept both base-URL conventions: with or without a trailing /v1."""
    return f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"


class Provider:
    """One model provider. Subclass it in a module of this package and expose
    the instance as ``PROVIDER``: the package finds it by itself.

    The defaults describe a remote OpenAI-compatible API, so a provider on that
    wire overrides only what it does differently.
    """

    name = ""
    label = ""
    default_url = ""
    # A server the user runs (Ollama, llama.cpp). Only these may become the
    # fallback default model or an embedder, and only they get the extended
    # sampling options and the chat template's arguments.
    local = False
    # A third party's HTTP API: an explicit context window spares it the probe.
    remote = False
    # base_url holds an executable, not an address (the Claude Code CLI).
    command = False
    # Sent when the model form leaves the name empty: llama.cpp needs some name
    # on the wire and a plain server ignores it.
    default_model = ""
    # False: tool calls can only travel in the text protocol.
    native_tools = True
    # The API refuses a request without max_tokens (a hard output cap), and
    # names its real ceiling when the value is too high.
    requires_max_tokens = False
    # to_wire() rewrites the messages into another shape, so a pass that reads
    # OpenAI messages (the text-protocol sanitizer) cannot run on the wire payload.
    translates = False
    sampling: tuple[str, ...] = STANDARD_SAMPLING

    # A transport other than an HTTP POST to endpoint(): see claude_code.
    open_stream = None

    @property
    def options(self) -> tuple[str, ...]:
        """The ModelConfig.options keys the model form offers a field for."""
        return ("temperature", "max_tokens", "request_timeout") + self.sampling

    def describe(self) -> dict:
        """What the model form needs, so that it keeps no list of its own."""
        return {
            "name": self.name,
            "label": self.label,
            "default_url": self.default_url,
            "local": self.local,
            "remote": self.remote,
            "command": self.command,
            "default_model": self.default_model,
            "requires_max_tokens": self.requires_max_tokens,
            "lists_models": self.list_models is not None,
            "options": list(self.options),
        }

    # -------------------------------------------------------------- the wire

    def headers(self, api_key: str) -> dict:
        return {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def endpoint(self, base: str) -> str:
        """`base` without its trailing slash. Both conventions are accepted:
        with or without /v1 ("https://api.openai.com/v1", "http://localhost:11434")."""
        if base.endswith("/v1"):
            return f"{base}/chat/completions"
        return f"{base}/v1/chat/completions"

    def in_cloud(self, model: str | None) -> bool | None:
        """True when the model runs on someone else's machine whatever the
        address says. None: the address decides (see app.locality)."""
        return None

    def uncapped_output(self, model: str | None) -> bool:
        """No runaway backstop on the output (see LLMProvider._local_output_cap)."""
        return False

    def shape(self, payload: dict, cfg) -> None:
        """Fields only this provider sends, added to an OpenAI-shaped payload."""

    def apply_reasoning(self, payload: dict, on: bool, kwarg: str) -> None:
        """Say whether this call should reason, the way this wire says it.

        No off switch exists on the OpenAI wire (a reasoning model reasons), so
        only the "don't" is expressible. Gateways that refuse the field drop it
        through LLMProvider's 400 adaptation and carry on.
        """
        if not on:
            payload["reasoning_effort"] = "none"

    def to_wire(self, payload: dict) -> dict:
        return payload

    def chunks(self, chunk: dict, state: dict, cap: int | None) -> list[dict]:
        """One `data:` object of the stream -> the OpenAI chunks it stands for.

        This wire IS the internal format, so the chunk passes as it is. The one
        addition is the cut-off note: finish_reason "length" means the output
        cap cut the reply, and ignored, a model that spends the cap on its
        reasoning ends the turn with nothing, not even a tool call. `state`
        lives for one response (a translating wire keeps its indices there).
        """
        out = [chunk]
        choices = chunk.get("choices") or [{}]
        if (choices[0] or {}).get("finish_reason") == "length":
            out.append({"choices": [{"delta": {"content": output_note(cap)}}]})
        return out

    def unreachable_hint(self, base: str) -> str:
        return (f"Cannot reach {base} — check the connection and this model's "
                f"base URL under Models.")

    # -------------------------------------------------------------- the probe

    async def probe(self, client, base: str, c: dict, out: dict) -> None:
        """Fill `out` (see model_probe.probe) from the server. May raise: the
        caller keeps reachable=False on any error."""
        entries = await self.model_entries(client, base)
        out["reachable"] = True
        self.read_entries(entries, (c.get("model") or "").strip(),
                          len(entries) == 1, out)

    async def model_entries(self, client, base: str) -> list[dict]:
        """The entries of GET /v1/models.

        llama.cpp returns BOTH an Ollama-style "models" array (which carries
        capabilities) and the OpenAI-standard "data" array (which does not).
        "models" comes first so capabilities survive.
        """
        resp = await client.get(models_url(base), timeout=PROBE_TIMEOUT)
        resp.raise_for_status()
        d = resp.json()
        if isinstance(d, dict):
            entries = (d.get("models") or []) + (d.get("data") or [])
        elif isinstance(d, list):
            entries = d
        else:
            entries = []
        return [e for e in entries if isinstance(e, dict)]

    @staticmethod
    def read_entries(entries: list[dict], wanted: str, single: bool, out: dict) -> None:
        if single:
            # One model per instance: its entry is authoritative (llama.cpp
            # ignores the configured name, so this is the only way to know what
            # is loaded).
            for e in entries:
                out["served_model"] = e.get("name") or e.get("id") or out["served_model"]
                if e.get("capabilities"):
                    out["capabilities"] = e["capabilities"]
                    break
        # A remote gateway lists hundreds of models: only the entry matching the
        # configured one says anything about ITS context window.
        src = next((e for e in entries if (e.get("id") or e.get("name")) == wanted), None)
        if src is None and single and entries:
            src = entries[0]
        if src:
            top = src.get("top_provider") if isinstance(src.get("top_provider"), dict) else {}
            out["n_ctx_max"] = first_int(
                src.get("context_length"),      # OpenRouter
                src.get("max_model_len"),       # vLLM
                top.get("context_length"),      # OpenRouter, per-provider detail
            )

    def context_window(self, explicit: int, served: int, maximum: int,
                       model: str | None) -> tuple[int, str]:
        """The token budget of one request, and where it came from (see
        model_probe.resolve). Nothing is allocated on our behalf: the window is
        whatever the model has, and most APIs never declare it."""
        if explicit:
            return explicit, "explicit"
        if served:
            return served, "served"
        if maximum:
            return maximum, "model_max"
        return FALLBACK_REMOTE, "default"

    async def list_models(self, client, base: str) -> list[str]:
        """Names for the model form's "Find models". OpenAI shape
        {"data": [{"id": ...}]}; some gateways return a bare array or (llama.cpp)
        an Ollama-style {"models": [{"name": ...}]}."""
        resp = await client.get(models_url(base), timeout=15.0)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict):
            models = data.get("data") or data.get("models") or []
        else:
            models = data
        if not isinstance(models, list):
            models = []
        return sorted(m.get("id") or m.get("name") for m in models
                      if isinstance(m, dict) and (m.get("id") or m.get("name")))
