"""Tool -> chat resource channel: the ONE definition of the resource marker.

A tool that wants the user to SEE a file (an image, a generated HTML page, any
binary) writes the file under the workspace and prints a one-line marker on
stdout:

    [[resource:<workspace-relative-path>|<mime>|<title>]]

The marker never reaches the model or the user as-is:

- ``ToolRegistry._execute_external`` truncates long outputs with
  :func:`truncate_keep_markers` (the prose is cut, marker lines survive — the
  same rule ``mcp/result.py`` has always applied to its file notes);
- the executor calls :func:`extract` right after ``execute()`` returns: each
  marker becomes structured metadata on the trace step
  (``{path, mime, title, size}``) that rides the existing pipeline to the UI
  (SSE ``tool_result``, ``done`` trace, persisted session tool message), and is
  replaced in the model-facing string by a short prose note — so the bytes
  never enter the conversation.

The path may also be an ``http(s)://`` URL (``show_file`` with a link): the
step then carries ``{url, mime, title}`` and NO ``path``, so every consumer
that reads files (connectors, call_agent's note, notify) skips it by the same
``path`` check it already has, and the chat shows a link that opens in a new
window. Only http and https: anything else (``javascript:``, ``file:``) would
be a link the UI must never render.

Double square brackets on purpose: they cannot collide with the single-bracket
prose notes ``mcp/result.py`` emits (``[image saved: ...]``), and stay cheap to
match. The files themselves are served by ``GET /api/files/{path}``
(``app/routers/files.py``).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

# One marker per line. Pipes are safe separators: paths and mimes come from our
# own store helpers ([A-Za-z0-9_./-]); marker() strips them from titles.
MARKER_RE = re.compile(
    r"^\[\[resource:([^|\]\n]+)\|([^|\]\n]*)\|([^\]\n]*)\]\][ \t]*$", re.M
)

# Defensive cap: a runaway tool must not turn one turn into a wall of files.
MAX_RESOURCES = 20


def marker(path: str, mime: str, title: str = "") -> str:
    """The marker line for *path* — the only sanctioned way to emit one from
    Python code (mcp/result.py, internal tools). Subprocess tools print the
    same shape by hand (documented in docs/TOOLS.md)."""
    clean = " ".join(str(title or "").split())
    clean = clean.replace("|", "/").replace("]]", ")")
    return f"[[resource:{path}|{mime or 'application/octet-stream'}|{clean}]]"


def extract(text: str, workspace: Path,
            unattended: bool = False) -> tuple[str, list[dict]]:
    """Pull the resource markers out of a tool result.

    Returns ``(clean_text, resources)`` where every marker line has been
    replaced by a short model-facing note and ``resources`` is the structured
    list for the UI. A marker whose file is missing, escapes the workspace or
    exceeds :data:`MAX_RESOURCES` is dropped with a warning — the tool said
    something that isn't true, and a broken reference must not reach the UI.

    ``unattended`` flips what that note CLAIMS (see :func:`_note`). The
    resources themselves are collected either way: they ride the trace, which
    is what the session file and the UI read afterwards.
    """
    if "[[resource:" not in (text or ""):
        return text, []

    root = workspace.resolve()
    resources: list[dict] = []
    seen: set[str] = set()

    def _add(key: str, item: dict) -> bool:
        if key in seen:
            return True
        if len(resources) >= MAX_RESOURCES:
            log.warning("resource cap reached, dropping: %s", key)
            return False
        seen.add(key)
        resources.append(item)
        return True

    def _replace(m: re.Match) -> str:
        path, mime, title = (g.strip() for g in m.groups())
        if path.lower().startswith(("http://", "https://")):
            if not urlsplit(path).netloc:
                log.warning("resource marker rejected (bad url): %s", path)
                return ""
            if not _add(path, {"url": path, "mime": "text/uri-list",
                               "title": title}):
                return ""
            return _link_note(path, title, unattended)
        # Lexical guard first (the path comes from tool output, which can be
        # model-influenced), then realpath containment under the workspace.
        if not path or path.startswith("/") or ".." in path.split("/"):
            log.warning("resource marker rejected (bad path): %s", path)
            return ""
        try:
            target = (root / path).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                raise OSError("outside workspace or not a file")
            size = target.stat().st_size
        except OSError as e:
            log.warning("resource marker dropped (%s): %s", e, path)
            return ""
        if not _add(path, {
            "path": path,
            "mime": mime or "application/octet-stream",
            "title": title,
            "size": size,
        }):
            return ""
        return _note(path, mime, title, unattended)

    return MARKER_RE.sub(_replace, text).strip(), resources


def truncate_keep_markers(text: str, limit: int) -> str:
    """Truncate *text* to ~limit chars, but never lose a marker line: the
    markers are the only way the resource reaches the UI, and a tool that
    prints prose first and the marker last must still deliver its file."""
    if len(text) <= limit:
        return text
    all_markers = [m.group(0) for m in MARKER_RE.finditer(text)]
    head = text[:limit]
    # A marker cut in half at the boundary is garbage: drop the partial line
    # unconditionally — if it was complete it comes back via `missing`.
    tail_line = head.rsplit("\n", 1)[-1]
    if "[[resource:" in tail_line:
        head = head[: len(head) - len(tail_line)]
    kept = {m.group(0) for m in MARKER_RE.finditer(head)}
    out = head + "\n... [truncated]"
    missing = [mk for mk in dict.fromkeys(all_markers) if mk not in kept]
    if missing:
        out += "\n" + "\n".join(missing)
    return out


def _link_note(url: str, title: str, unattended: bool) -> str:
    """The model-facing note for a link. The URL is repeated because a
    messaging channel delivers no link card: there the reply text is the only
    place the user can find it."""
    label = f'"{title}" ' if title else ""
    if unattended:
        return (f"[link not shown: {label}({url}) — this turn is unattended, "
                f"nobody sees it. To let the user see it, put the URL in "
                f"notify_user's message]")
    return (f"[link shown to the user: {label}({url}) — nothing was opened: "
            f"in the web chat it is a link the user can click; also write the "
            f"URL in your reply, for the channels that show only text]")


def _note(path: str, mime: str, title: str, unattended: bool = False) -> str:
    """What the model reads in place of the marker: citable (title first),
    actionable (the path still works with document_extract), and explicit about
    whether the user has already received the file — or the model re-sends it
    in prose.

    The delivered/not-delivered half is NOT cosmetic. "already displayed in the
    chat" is true of a web chat and of a messaging channel (the connector sends
    the resources of the turn as photos or documents), and FALSE of an
    autonomous wake, where the reply reaches nobody and the only way out is
    ``notify_user(attachments=[...])``. Told the file was already delivered,
    the model writes a caption and attaches nothing — observed on the Orin,
    2026-09-17: a scheduled task drew a heart, called notify_user without
    ``attachments`` and reported success, having sent bare text.
    """
    label = f'"{title}" ' if title else ""
    if unattended:
        return (
            f"[file saved in the workspace: {label}({path}, {mime}) — nobody "
            f"has seen it: this turn is unattended, so nothing you write or "
            f"produce is displayed anywhere. To let the user see it, pass "
            f"'{path}' in notify_user's attachments]"
        )
    return (
        f"[file delivered to the user: {label}({path}, {mime}) — already "
        f"displayed in the chat; refer to it by name, and use document_extract "
        f"on the path only if you need to read its contents]"
    )
