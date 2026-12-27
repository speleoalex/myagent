"""Text-based tool-call parsing.

Local models often lack native (structured) tool calling: they emit the call as
JSON or a Python-style function call inside their text output, and a Claude or
Qwen model may write its own call markup instead. This module extracts those calls
and normalizes them to the OpenAI tool_calls format.
Pure functions — no executor/registry state.
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Callable


# Keys a model may use for the text it wants to hand to a sub-agent, when it
# writes the call as `{"name": "<agent_id>", ...}` instead of a call_agent call.
# Ordered by how explicit they are.
_MESSAGE_KEYS = ("message", "text", "query", "prompt", "input", "question", "task", "content")

# Claude's own call markup, which a Claude model may write on the text protocol
# instead of the JSON it is asked for (Opus through the Claude Code CLI):
#   <function_calls>                                  (the wrapper may be missing)
#   <invoke name="tool"><parameter name="key">value</parameter></invoke>
#   </function_calls>
# The tags may carry a namespace prefix.
_XML_INVOKE = re.compile(r'<(?:[\w-]+:)?invoke\s+name="([^"]+)"\s*>([\s\S]*?)</(?:[\w-]+:)?invoke>')
_XML_PARAMETER = re.compile(
    r'<(?:[\w-]+:)?parameter\s+name="([^"]+)"\s*>([\s\S]*?)</(?:[\w-]+:)?parameter>')
_XML_BLOCK = re.compile(r'<(?:[\w-]+:)?function_calls>[\s\S]*?</(?:[\w-]+:)?function_calls>')
_XML_BLOCK_OPEN = re.compile(r'<(?:[\w-]+:)?function_calls>')

# Qwen's call markup, the format its chat template teaches:
#   <tool_call>
#   <function=name>
#   <parameter=key>
#   value
#   </parameter>
#   </function>
#   </tool_call>
# llama.cpp turns it into a structured call, but now and then leaves it in the
# text, where it ended the turn as the answer (Master on rename_ext, 2026-12-26).
QWEN_FUNCTION = re.compile(r'<function=([^>\s]+)\s*>([\s\S]*?)</function>')
_QWEN_PARAMETER = re.compile(r'<parameter=([^>\s]+)\s*>([\s\S]*?)</parameter>')


def xml_calls_end(text: str) -> int | None:
    """Where the first block of calls in Claude's markup ends: its closing
    ``</function_calls>``, or the first ``</invoke>`` when there is no wrapper.
    None while it is not complete. A Claude model that gets no results back
    keeps writing the calls that would follow them, with the results made up:
    only this first block is a call to run now."""
    opened = _XML_BLOCK_OPEN.search(text)
    first = _XML_INVOKE.search(text)
    if opened and (first is None or opened.start() < first.start()):
        block = _XML_BLOCK.search(text, opened.start())
        return block.end() if block else None
    return first.end() if first else None


def _markup_value(value: str, prop: dict | None):
    """A value in call markup is text; one the tool declares as an array or
    object is JSON there (numbers and booleans are cast in finalize)."""
    if (prop or {}).get("type") in ("array", "object"):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


def _parse_xml_calls(text: str, definitions: dict[str, dict]) -> list[tuple[str, dict]]:
    """The calls of the first block in Claude's markup (see xml_calls_end), as
    raw ``(name, arguments)`` pairs."""
    end = xml_calls_end(text)
    if end is None:
        return []
    calls = []
    for name, body in _XML_INVOKE.findall(text[:end]):
        props = (definitions.get(name) or {}).get("parameters", {}).get("properties", {})
        arguments = {key: _markup_value(value.strip(), props.get(key))
                     for key, value in _XML_PARAMETER.findall(body)}
        calls.append((name, arguments))
    return calls


def _parse_qwen_calls(text: str, definitions: dict[str, dict]) -> list[tuple[str, dict]]:
    """The calls in Qwen's markup, as raw ``(name, arguments)`` pairs. What
    follows a ``<tool_response>`` the model wrote itself is made up, like the
    calls after it: only the calls before one are run."""
    text = text.split("<tool_response>", 1)[0]
    calls = []
    for name, body in QWEN_FUNCTION.findall(text):
        props = (definitions.get(name) or {}).get("parameters", {}).get("properties", {})
        # The template sets the value between two newlines: only those go, the
        # value's own whitespace (the last newline of a file) stays.
        arguments = {key: _markup_value(value.removeprefix("\n").removesuffix("\n"),
                                        props.get(key))
                     for key, value in _QWEN_PARAMETER.findall(body)}
        calls.append((name, arguments))
    return calls


def _extract_message(arguments) -> str:
    """Best-effort recovery of the message for a call_agent call the model wrote
    with the agent id as the tool name. Such a call carries no `message` key
    (that shape only exists on call_agent), so look under the usual aliases and,
    failing that, accept a lone free-form string argument. Returns "" when there
    is nothing to send — call_agent then rejects the call with a usable error
    instead of waking a sub-agent up with an empty prompt."""
    if not isinstance(arguments, dict):
        return ""
    for key in _MESSAGE_KEYS:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            return value
    free = [v for k, v in arguments.items()
            if k != "agent_id" and isinstance(v, str) and v.strip()]
    return free[0] if len(free) == 1 else ""


def _make_call(name: str, arguments) -> dict:
    return {
        "id": f"call_{uuid.uuid4().hex[:8]}",
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(arguments) if isinstance(arguments, dict) else str(arguments),
        },
    }


def coerce_arg_keys(arguments: dict, definition: dict | None) -> dict:
    """Remap wrong/placeholder argument keys to the tool's real parameter
    names. Small models sometimes emit the template key 'param' or put the
    value under the wrong key (e.g. web_search({"param": "..."}) instead of
    {"query": "..."})."""
    if not isinstance(arguments, dict) or not arguments or not definition:
        return arguments
    schema = definition.get("parameters", {})
    prop_names = list(schema.get("properties", {}).keys())
    if not prop_names:
        return arguments
    unknown = [k for k in arguments if k not in prop_names]
    if not unknown:
        return arguments  # all keys already valid
    # Single-parameter tool: map the lone provided value to the lone param
    if len(prop_names) == 1 and len(arguments) == 1:
        arguments[prop_names[0]] = arguments.pop(unknown[0])
        return arguments
    # One wrong key + exactly one missing required param: rename it
    missing_required = [p for p in schema.get("required", []) if p not in arguments]
    if len(unknown) == 1 and len(missing_required) == 1:
        arguments[missing_required[0]] = arguments.pop(unknown[0])
    return arguments


def _cast_arg_types(arguments: dict, definition: dict | None) -> dict:
    """Cast string values to the schema-declared type. The Python-style parser
    can only produce strings (``repeat_s=60`` arrives as ``"60"``) and JSON
    calls from small models quote numbers too; a failed cast leaves the value
    alone (the tool's own validation reports it)."""
    if not isinstance(arguments, dict) or not definition:
        return arguments
    props = definition.get("parameters", {}).get("properties", {})
    for key, value in list(arguments.items()):
        if not isinstance(value, str):
            continue
        typ = (props.get(key) or {}).get("type")
        try:
            if typ == "integer":
                arguments[key] = int(value)
            elif typ == "number":
                arguments[key] = float(value)
            elif typ == "boolean" and value.strip().lower() in ("true", "false"):
                arguments[key] = value.strip().lower() == "true"
        except ValueError:
            pass
    return arguments


def parse_tool_calls_from_text(
    content: str,
    definitions: dict[str, dict],
    agent_ids_provider: Callable[[], set[str]] | None = None,
) -> list[dict] | None:
    """Parse tool calls embedded as JSON or Python-style function calls in the
    assistant's text content.

    ``definitions`` maps tool id -> tool metadata (for name matching and
    argument-key coercion). ``agent_ids_provider``, when given, enables
    recovering call_agent calls whose tool name is a bare agent id or a
    placeholder (only meaningful for agents that can delegate)."""
    if not content or not content.strip():
        return None

    text = content.strip()
    known_tools = set(definitions)

    def finalize(name: str, arguments) -> dict | None:
        """The ONE normalization tail every parsing path funnels through:
        name recovery, argument-key coercion, schema type casts. It used to
        run only on the JSON path, so a Python-style ``web_search(param="x")``
        reached the tool with the wrong key while the same call as JSON was
        repaired — the exact defect coerce_arg_keys was written for."""
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {}
        if arguments is None:
            arguments = {}

        # Recover from wrong/placeholder tool names emitted by small models
        # (e.g. "tool_call", "tool_name", "function", or a bare agent id).
        # The arguments are usually correct even when the name is not.
        if name not in known_tools and agent_ids_provider is not None:
            agent_ids = agent_ids_provider()
            if name in agent_ids:
                # Model used the agent id directly as the tool name
                arguments = {"agent_id": name, "message": _extract_message(arguments)}
                name = "call_agent"
            elif isinstance(arguments, dict) and "agent_id" in arguments:
                # Placeholder name but call_agent-shaped arguments
                name = "call_agent"

        if name not in known_tools:
            return None
        arguments = coerce_arg_keys(arguments, definitions.get(name))
        arguments = _cast_arg_types(arguments, definitions.get(name))
        return _make_call(name, arguments)

    # Call markup first, Claude's or Qwen's: its values are free text, which
    # may hold a JSON object or a name(...) that the shapes below would take
    # for a call. A name no tool has still goes out as a call, so the dispatch
    # answers "ERROR: Unknown tool" instead of the markup reaching the user.
    markup_calls = _parse_xml_calls(text, definitions) or _parse_qwen_calls(text, definitions)
    if markup_calls:
        finalized = [c for c in (finalize(n, a) for n, a in markup_calls) if c]
        return finalized or [_make_call(*markup_calls[0])]

    # Python-style call names: the agent ids join the pattern so that
    # `master(message="…")` is recognized here exactly like its JSON twin
    # {"name": "master", ...} is below (finalize turns both into call_agent).
    py_names = known_tools | (agent_ids_provider() if agent_ids_provider else set())

    # Try Python-style function call: tool_name(key="value", key2="value2")
    raw_calls = _parse_python_style_calls(text, py_names)
    if raw_calls:
        finalized = [c for c in (finalize(n, a) for n, a in raw_calls) if c]
        if finalized:
            return finalized

    # Try "tool_name {json_args}" format (tool name followed by JSON object)
    if known_tools:
        tool_names_re = "|".join(re.escape(t) for t in known_tools)
        inline_match = re.search(rf'(?<!\w)({tool_names_re})\s+(\{{[\s\S]*\}})', text)
        if inline_match:
            try:
                arguments = json.loads(inline_match.group(2))
            except json.JSONDecodeError:
                arguments = None
            if isinstance(arguments, dict):
                call = finalize(inline_match.group(1), arguments)
                if call:
                    return [call]

    # Extract from markdown code blocks first (all of them: a model may fence
    # each call separately).
    blocks = re.findall(r'```(?:json)?\s*\n?([\s\S]*?)\n?```', text)
    if blocks:
        text = "\n".join(b.strip() for b in blocks)

    # A model may emit SEVERAL tool-call objects back to back (one per line or
    # concatenated). Scan for every balanced top-level JSON value: a single
    # greedy first-{-to-last-} regex captures the whole run and fails to parse
    # on exactly that shape, silently dropping ALL the calls.
    parsed = []
    for value in _extract_json_values(text):
        if isinstance(value, dict):
            parsed.append(value)
        elif isinstance(value, list):
            parsed.extend(v for v in value if isinstance(v, dict))
    if not parsed:
        return None

    tool_calls = []
    for item in parsed:
        name = item.get("name") or item.get("function", {}).get("name")
        arguments = item.get("arguments") or item.get("parameters") \
            or item.get("function", {}).get("arguments")
        if not name:
            continue
        call = finalize(name, arguments)
        if call:
            tool_calls.append(call)

    return tool_calls if tool_calls else None


def stray_tool_call(content: str) -> dict | None:
    """The reply when it is NOTHING but one call-shaped object naming a tool
    the parser did not accept: ``{"name": str, "arguments": {...}}``, bare or
    in one ```json fence. Returned as a call so the dispatch refuses it with
    ``ERROR: Unknown tool``: otherwise a model that names a tool its agent does
    not hold ends the turn with the raw JSON as its answer. Strict on purpose:
    a JSON object quoted inside prose is an answer, never a call."""
    text = (content or "").strip()
    fenced = re.fullmatch(r'```(?:json)?\s*([\s\S]*?)\s*```', text)
    if fenced:
        text = fenced.group(1)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("name"), str):
        return None
    arguments = value.get("arguments", value.get("parameters"))
    if not isinstance(arguments, dict) or set(value) - {"name", "arguments", "parameters"}:
        return None
    return _make_call(value["name"], arguments)


def _extract_json_values(text: str) -> list:
    """Every balanced top-level ``{...}`` / ``[...]`` block in ``text`` that
    parses as JSON, in order of appearance. Non-JSON braces (prose, code) are
    skipped by advancing one character and rescanning."""
    values = []
    i, n = 0, len(text)
    while i < n:
        if text[i] not in "{[":
            i += 1
            continue
        end = _scan_balanced_json(text, i)
        if end is not None:
            try:
                values.append(json.loads(text[i:end]))
                i = end
                continue
            except json.JSONDecodeError:
                pass
        i += 1
    return values


def _scan_balanced_json(text: str, start: int) -> int | None:
    """Index just past the brace/bracket balancing ``text[start]``, honoring
    JSON string literals and escapes. None when unbalanced."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return i + 1
    return None


def _parse_python_style_calls(text: str, names: set[str]) -> list[tuple[str, dict]]:
    """Parse Python-style function calls like: tool_name(key="value", key2="value2")
    into raw ``(name, arguments)`` pairs (normalization happens in the caller's
    shared ``finalize`` tail). Handles nested parentheses in quoted values."""
    names_re = "|".join(re.escape(t) for t in names)
    if not names_re:
        return []
    # Match known name followed by opening paren, then capture until balanced close
    pattern = re.compile(rf'(?<!\w)({names_re})\s*\(')
    calls: list[tuple[str, dict]] = []

    for m in pattern.finditer(text):
        name = m.group(1)
        # Find balanced closing paren (respecting quotes)
        start = m.end()
        args_str = _extract_balanced_parens(text, start)
        if args_str is None:
            continue

        arguments = {}
        if args_str.strip():
            # Parse key=value pairs: key="value" or key='value' or key=value
            arg_pattern = r'(\w+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'|([^,\s)]+))'
            for am in re.finditer(arg_pattern, args_str):
                key = am.group(1)
                val = am.group(2) if am.group(2) is not None else (am.group(3) if am.group(3) is not None else am.group(4))
                if val is not None:
                    val = val.replace('\\"', '"').replace("\\'", "'")
                arguments[key] = val

        # The parentheses carried something, but nothing parsed as key=value:
        # a positional arg or plain prose — the shape of a reply MENTIONING
        # the tool («check it with memory_search("ora")»), not calling it.
        # Executing with {} would both do the wrong thing and eat the model's
        # actual answer, so it is not a call.
        if args_str.strip() and not arguments:
            continue

        calls.append((name, arguments))

    return calls


def _extract_balanced_parens(text: str, start: int) -> str | None:
    """Extract content between balanced parentheses, respecting quotes."""
    depth = 1
    in_quote = None
    i = start
    while i < len(text) and depth > 0:
        ch = text[i]
        if ch == '\\' and in_quote:
            i += 2
            continue
        if ch in ('"', "'"):
            if in_quote == ch:
                in_quote = None
            elif in_quote is None:
                in_quote = ch
        elif not in_quote:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
        i += 1
    return text[start:i - 1] if depth == 0 else None
