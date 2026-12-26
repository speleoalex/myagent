"""The debug trace — ONE writer, shared by everything that talks to a model.

It used to live as a method on ``AgentExecutor``, which meant the trace could
only ever show the executor's own iterations. Everything else that calls an LLM
— the auto-routing classifier that picks which agent answers, the memory
compactor — was invisible, and "why did it choose that agent" is exactly the
question a trace is opened for.

So the writer moved down here and ``LLMProvider`` uses it too: every model call
is traced by construction, whoever makes it, with a label saying who. The
executor keeps only the annotations the provider cannot know (iteration
bookkeeping, dedup decisions, tool results).

Whether tracing is on is asked on EVERY write (``config.debug_enabled``), never
cached: the switch lives in Settings and must take effect on the next call, not
after a restart. A turn of a temporary chat is never traced (it must leave
nothing on disk): its block is one line saying so.
"""
from __future__ import annotations

import json
import os
import re

from app import config
from app.engine import privacy

# base64 data URIs (attached images/audio) are the one thing that must NOT go
# verbatim into the trace: a single photo is megabytes of noise.
_DATA_URI = re.compile(r"data:([\w/+.-]+);base64,([A-Za-z0-9+/=]{64,})")


def enabled() -> bool:
    """Whether this write goes to disk: debug on, and not a temporary chat's."""
    return config.debug_enabled() and not privacy.temporary()


#: Bytes written so far, per file. A stat() per line would be too much; the
#: count is only re-read after a restart or a failed write. Only _append() ever
#: rotates, so nothing can move the file behind this count.
_sizes: dict = {}
#: Files whose mode was already fixed in this process.
_modes: set = set()


def _append(path, msg: str) -> None:
    """Append one line, rotating here and nowhere else. Never raises: a trace
    that can break a chat turn is worse than no trace."""
    try:
        size = _sizes.get(path)
        if size is None:
            size = path.stat().st_size if path.exists() else 0
        if size > config.DEBUG_MAX_BYTES:
            config.rotate_debug_log(path)
            size = 0
        # Created 0600: these files carry whole conversations and tool results,
        # and the umask of a per-user install is 002 (world-readable).
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(msg + "\n")
        if path not in _modes:
            os.chmod(path, 0o600)   # a file that was already 0664
            _modes.add(path)
        _sizes[path] = size + len(msg.encode()) + 1
    except Exception:
        _sizes.pop(path, None)


def _write(path, msg: str) -> None:
    """Append one line, unless this turn is not traced."""
    if enabled():
        _append(path, msg)


#: What opens every continuation line in debug.log. A tool result is often a
#: piece of this very file (an agent grepping its own log): written as it came,
#: its `=== ... TURN` and `User:` lines read as real turns, and an agent
#: counting them counted its own earlier greps too. Indented, a line that
#: starts at column 0 is always the writer's own.
_CONTINUATION = "\n  | "


def _narrative(text: str) -> str:
    return text.replace("\n", _CONTINUATION)


def log(msg: str) -> None:
    """One entry of the TURN narrative (debug.log); its other lines indented."""
    _write(config.DEBUG_LOG_FILE, _narrative(msg))


def api(msg: str) -> None:
    """One block of the RAW model-call log (api.log.md)."""
    _write(config.API_LOG_FILE, msg)


def content(value) -> str:
    """Render a message content IN FULL — text as-is, multimodal part lists as
    JSON — with only base64 payloads replaced by a size placeholder."""
    if value is None:
        return ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    return _DATA_URI.sub(
        lambda m: f"data:{m.group(1)};base64,<{len(m.group(2))} chars omitted>",
        value,
    )


#: How much of a tool result the TURN narrative keeps. Written whole it made
#: debug.log 99% content (a file_read of a 1500-row sheet, a recall) and no
#: longer a file anyone can grep. The full result stays in the turn.
_RESULT_CHARS = 400


def brief(value) -> str:
    """A tool result short enough for the narrative: its first line and a
    count. The first line is where an ERROR says its cause."""
    text = content(value)
    if len(text) <= _RESULT_CHARS:
        return text
    first = text.split("\n", 1)[0]
    if len(first) > _RESULT_CHARS:
        first = first[:_RESULT_CHARS] + " …"
    return f"{first}\n  … ({len(text)} chars, the full result is in the turn)"


def stamp() -> str:
    return config.now_local().isoformat(timespec="seconds")


def begin_turn(header: str, first_line: str = "") -> None:
    """Open a new TURN block. Appends — the file is a history, and rotation in
    _append is what bounds it. Written even for a temporary chat, whose block is
    the one line saying it was not traced."""
    if not config.debug_enabled():
        return
    config.ensure_debug_dir()
    if privacy.temporary():
        header, first_line = "temporary chat: not traced", ""
    block = f"\n\n{'=' * 78}\n=== {stamp()}  {header}\n{'=' * 78}"
    if first_line:
        block += "\n" + _narrative(first_line)
    _append(config.DEBUG_LOG_FILE, block)


# --- api.log.md -----------------------------------------------------------
# Markdown, because the file is READ, by a person, in an editor or a viewer that
# renders it: one heading per call, JSON indented inside ```json blocks, text in
# plain fences. A one-line JSON dump of a payload is what made the old api.log
# unreadable without a script.

def _fence(text: str, lang: str = "") -> str:
    """A fenced block that its own text cannot close: longer than the longest
    run of backticks inside (a model reply often carries ```html)."""
    runs = re.findall(r"`{3,}", text)
    tick = "`" * max([3] + [len(r) + 1 for r in runs])
    return f"{tick}{lang}\n{text}\n{tick}"


def _json(value) -> str:
    return _fence(json.dumps(value, ensure_ascii=False, indent=2), "json")


def _readable_calls(tool_calls):
    """tool_calls with each ``arguments`` string decoded, so the arguments are
    indented like the rest instead of one escaped line. Display only: the call
    itself is never touched."""
    out = []
    for tc in tool_calls or []:
        fn = dict((tc or {}).get("function") or {})
        if isinstance(fn.get("arguments"), str):
            try:
                fn["arguments"] = json.loads(fn["arguments"])
            except ValueError:
                pass
        out.append({**tc, "function": fn} if fn else tc)
    return out


def _body(value) -> str:
    """A message content as a block: JSON (a part list, or a tool result that
    is JSON) indented, anything else as text, base64 always elided."""
    if value is None or value == "":
        return "_(empty)_"
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "{[":
            try:
                return _json(json.loads(content(stripped)))
            except ValueError:
                pass
        return _fence(content(value))
    return _json(json.loads(content(value)))


def collect_usage(chunk: dict, stats: dict) -> None:
    """Keep what a stream chunk reports about its own cost: OpenAI-style
    ``usage``, llama.cpp's ``timings`` (cache reuse, speeds), Anthropic's
    ``usage`` on message_start / message_delta. Later chunks refine earlier ones."""
    if not isinstance(chunk, dict):
        return
    for source in (chunk.get("usage"), (chunk.get("message") or {}).get("usage")):
        if isinstance(source, dict):
            stats.setdefault("usage", {}).update(source)
    if isinstance(chunk.get("timings"), dict):
        stats["timings"] = chunk["timings"]


def _context_line(ctx: dict) -> str:
    window = ctx.get("window") or 0
    used = ctx.get("used") or 0
    share = f" ({used * 100 // window}%)" if window else ""
    return (f"**context**: window {window} ({ctx.get('source', '?')}) · prompt "
            f"~{used} tokens estimated{share} · reserved for tools + answer "
            f"{ctx.get('reserve', 0)}")


def _usage_line(stats: dict, window: int) -> str:
    """The cost as the endpoint reported it; "not reported" rather than a guess."""
    usage, timings = stats.get("usage") or {}, stats.get("timings") or {}
    prompt = (usage.get("prompt_tokens") or usage.get("input_tokens")
              or (timings.get("prompt_n", 0) + timings.get("cache_n", 0)) or 0)
    output = (usage.get("completion_tokens") or usage.get("output_tokens")
              or timings.get("predicted_n") or 0)
    cached = (timings.get("cache_n")
              or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
              or usage.get("cache_read_input_tokens") or 0)
    if not (prompt or output):
        return "**tokens**: not reported by the endpoint"
    parts = [f"prompt {prompt}", f"output {output}"]
    if cached:
        parts.append(f"from cache {cached}")
    if window:
        parts.append(f"window {window} ({(prompt + output) * 100 // window}% used)")
    if timings.get("prompt_per_second"):
        parts.append(f"prefill {timings['prompt_per_second']:.0f} tok/s")
    if timings.get("predicted_per_second"):
        parts.append(f"decode {timings['predicted_per_second']:.1f} tok/s")
    return "**tokens**: " + " · ".join(parts)


def call(label: str, endpoint: str, payload: dict, context: dict | None = None) -> None:
    """One outgoing model call, in full: who asked, where it went, and the
    exact payload. Written BEFORE the request, so a call that hangs or crashes
    still leaves its question in the trace."""
    if not enabled():
        return
    config.ensure_debug_dir()
    msgs = payload.get("messages") or []
    tools = payload.get("tools") or []
    params = {k: v for k, v in payload.items() if k not in ("messages", "tools", "system")}
    out = [f"\n## >>> {stamp()} · CALL · {label}", "", f"`{endpoint}`", ""]
    if context:
        out += [_context_line(context), ""]
    out += ["**params**", _json(params)]
    # Anthropic carries the system prompt outside `messages`; without this the
    # trace of an Anthropic call would be missing the whole system prompt.
    if payload.get("system"):
        out += ["", "**system**", _body(payload["system"])]
    if tools:
        # The SCHEMAS, not just the names: the enums the executor narrows at
        # runtime (delegation targets, notify contacts) exist only here, and
        # "why did it call that" is usually answered by them.
        names = ", ".join((t.get("function") or {}).get("name") or t.get("name", "?")
                          for t in tools)
        out += ["", f"**tools ({len(tools)})**: {names}", _json(tools)]
    out += ["", f"**messages ({len(msgs)})**"]
    for i, m in enumerate(msgs):
        out += ["", f"### [{i}] {m.get('role', '?')}", _body(m.get("content"))]
        if m.get("tool_calls"):
            out += ["tool_calls:", _json(_readable_calls(m["tool_calls"]))]
    api("\n".join(out))


def reply(label: str, text: str, tool_calls=None, reasoning: str = "",
          error: str = "", stats: dict | None = None, window: int = 0) -> None:
    """What that call came back with."""
    if not enabled():
        return
    if error:
        api(f"\n## <<< {stamp()} · ERROR · {label}\n\n{_fence(error)}")
        return
    out = [f"\n## <<< {stamp()} · REPLY · {label}"]
    if stats is not None:
        out += ["", _usage_line(stats, window)]
    if reasoning:
        out += ["", f"**reasoning ({len(reasoning)} chars)**", _fence(content(reasoning))]
    out += ["", "**content**", _body(text)]
    if tool_calls:
        out += ["", "**tool_calls**", _json(_readable_calls(tool_calls))]
    api("\n".join(out))
