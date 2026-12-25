"""Pure mapping: an MCP ``CallToolResult`` -> the plain string a tool must return.

`ToolRegistry.execute()` always returns a `str` and signals failures in-band as
``"ERROR: ..."``; MCP results follow the same contract so the model can recover
from a broken server exactly as it does from a broken script tool.

Binary content (image/audio/blob resources) is NEVER inlined as base64: it would
land both in the LLM context and in the persisted session file. It is written to
``workspace/_resources/`` with the same content-addressed naming the executor
uses for user attachments, and referenced by a resource marker
(``app/tools/resources.py``) — the executor turns the marker into a short note
for the model and structured metadata for the UI, so MCP images actually SHOW
in the chat. ``_resources`` and not ``_attachments`` because sessions keep the
reference indefinitely while ``_attachments`` is pruned at 24h.

Text is passed through as the server wrote it, with one exception: a block that
is JSON of *data* becomes ``key: value`` lines, which costs a quarter less than
the same JSON and reads better on a small model. Measured: a 20-record
Gmail-shaped listing 2882 -> 2178 tokens, a listing of messages with headers,
body and parts 3117 -> 2107 (-33%). The rules that keep it safe:

* only if the result is SHORTER than the text it replaces;
* only for a listing: a list of records, or an object holding one next to plain
  fields. Inside a listing, nested records are followed with indentation (a
  message's headers, its parts), because that is data the model reads. A
  standalone nested document is only compacted, never reworded: it may be a
  payload the model has to pass on verbatim, and compact JSON means the same;
* text that is not JSON is left exactly as it was.
"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os

from app.storage.attachments import store_resource
from app.tools import resources as resource_channel

log = logging.getLogger(__name__)

# Defensive caps: a pathological server must not make us build a huge string.
MAX_BLOCKS = 200
MAX_RAW_CHARS = 2_000_000

_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "application/json": ".json",
}


def flatten(result: object, *, max_output: int, label: str) -> str:
    """Flatten a tools/call result dict into a model-facing string."""
    if not isinstance(result, dict):
        return "ERROR: MCP server returned a malformed result"

    body: list[str] = []
    notes: list[str] = []
    blocks = result.get("content")
    if isinstance(blocks, list):
        for block in blocks[:MAX_BLOCKS]:
            if not isinstance(block, dict):
                continue
            _render_block(block, body, notes, label=label)
        if len(blocks) > MAX_BLOCKS:
            notes.append(f"[{len(blocks) - MAX_BLOCKS} more content blocks omitted]")

    text = "\n\n".join(part for part in body if part)[:MAX_RAW_CHARS]

    # structuredContent is emitted only as a fallback: the spec has servers
    # mirror it as text for back-compat, so emitting both doubles the token cost.
    if not text.strip():
        structured = result.get("structuredContent")
        if structured not in (None, {}, []):
            try:
                text = _data_text(structured) or json.dumps(structured, ensure_ascii=False)
            except (TypeError, ValueError):
                text = str(structured)
            # Bounded like everything else: structuredContent can carry the same
            # blob the content path deliberately wrote to disk.
            text = text[:MAX_RAW_CHARS]

    note_text = "\n".join(notes)
    # Truncate the prose, never the file markers: the markers are the only way
    # back to content we already wrote to disk.
    room = max(200, max_output - len(note_text) - 1)
    if len(text) > room:
        text = text[:room] + "\n... [truncated]"

    out = "\n".join(part for part in (text, note_text) if part).strip()
    if not out:
        # An empty tool result reads as a failure to small models.
        out = "(no output)"
    if result.get("isError"):
        out = f"ERROR: {out}"
    return out


# ----------------------------------------------------------------------
# internals
# ----------------------------------------------------------------------

def _model_text(text: str) -> str:
    """A text block as the model should read it: the server's text, or the
    cheaper shape when the block is JSON of data (module docstring)."""
    stripped = text.strip()
    if len(stripped) < 2 or stripped[0] not in "[{":
        return text
    try:
        value = json.loads(stripped)
    except ValueError:
        return text
    rendered = _data_text(value)
    # Strictly shorter, or the text the server wrote: the formatter never pads.
    return rendered if rendered is not None and len(rendered) < len(text) else text


def _data_text(value: object) -> str | None:
    """The readable shape for data, compact JSON for anything else.

    Returns None when the value cannot be rendered, so callers fall back.
    """
    try:
        compact = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    lines = _as_lines(value)
    if lines is not None and len(lines) < len(compact):
        return lines
    return compact


def _as_lines(value: object) -> str | None:
    """`key: value` records for a listing, or None when the value is a document.

    Two shapes qualify: a list of records, and an object holding one such list
    next to plain fields (the `{"messages": [...], "nextPageToken": ...}` that
    search APIs return). Its plain fields go FIRST, so the text ends with the
    records: with no indentation, a field after them would read as a field of
    the last record.

    A single nested object does NOT qualify: a listing is read, a standalone
    document may be a payload the model has to pass on, and that one is only
    compacted.
    """
    if isinstance(value, list):
        return _records(value)
    if not isinstance(value, dict) or not value:
        return None
    lists = [key for key, item in value.items()
             if isinstance(item, list) and item and all(_is_record(x) for x in item)]
    if len(lists) == 1:
        others = {key: item for key, item in value.items() if key != lists[0]}
        if not all(_is_field(item) for item in others.values()):
            return None
        head = "\n".join(f"{key}: {_field(item)}" for key, item in others.items())
        records = _records(value[lists[0]])
        return (head + "\n" if head else "") + f"{lists[0]}:\n\n{records}"
    # One flat record is data too (a message, a status). One with nested
    # objects is a document: it may be a payload to pass on, so it stays JSON.
    if _is_record(value) and all(
            item is None or isinstance(item, (str, int, float, bool))
            or (isinstance(item, list) and all(not isinstance(x, (dict, list)) for x in item))
            for item in value.values()):
        return _record(value)
    return None


def _records(items: list) -> str | None:
    """One block per record, a blank line between. None if an item is not a
    record: a list of documents is not a table."""
    if not items or not all(_is_record(item) for item in items):
        return None
    return "\n\n".join(_record(item) for item in items)


#: How deep a listing's payload is followed with indentation. A message with
#: headers and parts reaches 4; anything deeper is a document inside a record.
_MAX_DEPTH = 3


def _is_record(value: object, depth: int = 0) -> bool:
    """A record: an object with at least one field, whose fields are scalars,
    lists of them, or (within the depth cap) records themselves."""
    return (isinstance(value, dict) and bool(value)
            and all(_is_field(item, depth) for item in value.values()))


def _is_field(value: object, depth: int = 0) -> bool:
    if value is None or isinstance(value, (str, int, float, bool)):
        return True
    if isinstance(value, list):
        if all(v is None or isinstance(v, (str, int, float, bool)) for v in value):
            return True
        # A list of records (a message's headers, its parts) is a table of rows.
        return depth < _MAX_DEPTH and all(_is_record(v, depth + 1) for v in value)
    if isinstance(value, dict):
        return depth < _MAX_DEPTH and _is_record(value, depth + 1)
    return False


def _record(item: dict, depth: int = 0) -> str:
    """One record; a nested record is indented two spaces per level, a list of
    them becomes one `- k: v | k: v` row each."""
    pad = "  " * depth
    lines: list[str] = []
    for key, value in item.items():
        if isinstance(value, dict) and depth < _MAX_DEPTH and _is_record(value, depth + 1):
            lines.append(f"{pad}{key}:")
            lines.append(_record(value, depth + 1))
        elif (isinstance(value, list) and value and depth < _MAX_DEPTH
              and all(_is_record(x, depth + 1) for x in value)):
            lines.append(f"{pad}{key}:")
            for entry in value:
                lines.append(f"{pad}  - {_cells(entry)}")
        else:
            lines.append(f"{pad}{key}: {_field(value)}")
    return "\n".join(lines)


def _cells(item: dict) -> str:
    """A simple record on one line, `k: v | k: v`: the row form of `_record`."""
    return " | ".join(f"{key}: {_field(value)}" for key, value in item.items())


def _field(value: object) -> str:
    """A field's value on one line. Anything that is not a scalar, a list of
    scalars or a record stays JSON: it is compact, but it is still JSON."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, list) and all(
            v is None or isinstance(v, (str, int, float, bool)) for v in value):
        return ", ".join(_field(item) for item in value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _render_block(block: dict, body: list[str], notes: list[str], *,
                  label: str) -> None:
    btype = block.get("type")

    if btype == "text":
        text = block.get("text")
        if isinstance(text, str) and text:
            body.append(_model_text(text))
        return

    if btype in ("image", "audio"):
        mime = block.get("mimeType") or ("image/png" if btype == "image" else "audio/mpeg")
        notes.append(_store(block.get("data"), mime, btype, label))
        return

    if btype == "resource":
        resource = block.get("resource")
        if not isinstance(resource, dict):
            return
        uri = resource.get("uri") or ""
        text = resource.get("text")
        if isinstance(text, str) and text:
            body.append(f"[resource: {uri}]\n{text}" if uri else text)
            return
        blob = resource.get("blob")
        if blob:
            mime = resource.get("mimeType") or "application/octet-stream"
            stem = _stem_from_uri(uri) or label
            notes.append(_store(blob, mime, "resource", stem, uri=uri))
        return

    if btype == "resource_link":
        uri = block.get("uri") or ""
        name = block.get("name") or ""
        # Deliberately NOT fetched: following a server-supplied URI would make
        # the agent a proxy for arbitrary requests.
        notes.append(f"[resource: {uri}{f' ({name})' if name else ''}]")
        return

    notes.append(f"[unsupported content type: {btype}]")


def _store(data: object, mime: object, kind: str, label: str, uri: str = "") -> str:
    """Write base64 *data* under the workspace; return the note for the model."""
    # A server can put anything in mimeType; an unhashable value would blow up
    # the lookup below and take the whole chat turn with it.
    if not isinstance(mime, str) or not mime:
        mime = "application/octet-stream"
    if not isinstance(data, str) or not data:
        return f"[{kind} ({mime}) omitted: no data]"
    try:
        raw = base64.b64decode(data, validate=False)
    except (ValueError, TypeError) as e:
        return f"[{kind} ({mime}) omitted: undecodable data: {e}]"

    size = _human_size(len(raw))
    stem, ext = os.path.splitext(label or kind)
    if not ext:
        ext = _EXT_BY_MIME.get(mime) or mimetypes.guess_extension(mime) or ".bin"
    # Same writer as user attachments: sanitized name, content-addressed, and
    # a bad label from the server degrades to a note instead of raising.
    rel = store_resource(raw, stem + ext, kind)
    if not rel:
        return f"[{kind} ({mime}, {size}) could not be saved]"

    title = f"{kind} from {uri}" if uri else (label or kind)
    return resource_channel.marker(rel, mime, title)


def _stem_from_uri(uri: object) -> str:
    if not isinstance(uri, str) or not uri:
        return ""
    tail = uri.rstrip("/").rsplit("/", 1)[-1]
    return tail.split("?", 1)[0][:40]


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"
