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
is JSON of *data* (a list of records, or one record) becomes ``key: value``
lines, which costs about a quarter less than the same JSON (measured on a
20-record Gmail-shaped payload: 3541 tokens as JSON, 2617 in this shape). The
rules that keep it safe:

* only if the result is SHORTER than the text it replaces;
* only for flat data, so a nested document is compacted and nothing else — it
  may be a payload the model has to pass on verbatim, and compact JSON still
  means the same thing;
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
    """`key: value` records for flat data, or None when the value is a document.

    Two shapes qualify: a list of records, and an object holding one such list
    next to plain fields (the `{"messages": [...], "nextPageToken": ...}` that
    search APIs return). Its plain fields go FIRST, so the text ends with the
    records: with no indentation, a field after them would read as a field of
    the last record.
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
    if all(_is_field(item) for item in value.values()):
        return _record(value)
    return None


def _records(items: list) -> str | None:
    """One block per record, a blank line between. None if an item is not a
    record: a list of documents is not a table."""
    if not items or not all(_is_record(item) for item in items):
        return None
    return "\n\n".join(_record(item) for item in items)


def _is_record(value: object) -> bool:
    """A record: a non-empty object whose fields are scalars or lists of them.
    One level only, so nested values are treated as documents, not rows."""
    return (isinstance(value, dict) and bool(value)
            and all(_is_field(item) for item in value.values()))


def _is_field(value: object) -> bool:
    if value is None or isinstance(value, (str, int, float, bool)):
        return True
    if isinstance(value, list):
        return all(v is None or isinstance(v, (str, int, float, bool)) for v in value)
    return False


def _record(item: dict) -> str:
    return "\n".join(f"{key}: {_field(value)}" for key, value in item.items())


def _field(value: object) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, list):
        return ", ".join(_field(item) for item in value)
    return str(value)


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
