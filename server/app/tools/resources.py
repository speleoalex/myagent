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

A second kind, same shape, declares a SOURCE: a document the tool read to
answer, which the chat lists under the reply ("Fonti consultate") with a link
to the whole of it:

    [[source:<workspace-relative-path or http(s) URL>|<mime>|<title>]]

Sources land in their own list on the step, never in the resources one, so
every consumer that delivers files (connectors, call_agent's note, notify)
leaves them alone without a filter: a source is a citation, not an
attachment. And a source marker becomes NOTHING in the model-facing text. The
tool that read the document has already told the model what it read (title and
id head every local_read page), and a note here would ride every later round
of the turn for no new information: the list is built by the mechanism, never
by the model, so a small model pays nothing for it.

A third kind declares a VIEW: what something looks like NOW — the screen of a
desktop, a satellite's screenshot. Its slot (the title) names the thing, so a
view supersedes the one before it and never another surface's:

    [[view:<workspace-relative-path>|<mime>|<slot>]]

A view is still a resource to every consumer (a connector sends it, notify can
attach it); only the chat draws it differently. Twenty frames of one desktop
are one picture of where things ended up, so the answer shows the newest and
:func:`collapse_views` drops the rest when the turn closes: a film is not a
result. This costs the model nothing — it already saw every frame, one round
at a time.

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

from app.storage import attachments

log = logging.getLogger(__name__)

# One marker per line. Pipes are safe separators: paths and mimes come from our
# own store helpers ([A-Za-z0-9_./-]); marker() strips them from titles.
MARKER_RE = re.compile(
    r"^\[\[(resource|source|view):([^|\]\n]+)\|([^|\]\n]*)\|([^\]\n]*)\]\][ \t]*$",
    re.M,
)

# Defensive cap, per kind and per tool result: a runaway tool must not turn one
# turn into a wall of files. A guard, not a design limit: no real read comes
# near it, and a turn that reads fifteen documents lists fifteen.
MAX_RESOURCES = 20


def marker(path: str, mime: str, title: str = "") -> str:
    """The marker line for *path* — the only sanctioned way to emit one from
    Python code (mcp/result.py, internal tools). Subprocess tools print the
    same shape by hand (documented in docs/TOOLS.md)."""
    return _marker("resource", path, mime, title)


def view_marker(path: str, mime: str, slot: str = "") -> str:
    """The marker line for a VIEW of *slot*: a picture of the current state,
    which the next picture of the same slot replaces (device tools use it for
    a screen). Same contract as :func:`marker`."""
    return _marker("view", path, mime, slot)


def _marker(kind: str, path: str, mime: str, title: str = "") -> str:
    clean = " ".join(str(title or "").split())
    clean = clean.replace("|", "/").replace("]]", ")")
    return f"[[{kind}:{path}|{mime or 'application/octet-stream'}|{clean}]]"


def extract(text: str, workspace: Path,
            unattended: bool = False) -> tuple[str, list[dict], list[dict]]:
    """Pull the resource, source and view markers out of a tool result.

    Returns ``(clean_text, resources, sources)``. Every resource marker line is
    replaced by a short model-facing note, every source marker by nothing (see
    the module docstring); the two lists are the structured form for the UI. A
    view lands in ``resources`` too, carrying the slot it depicts in ``view``
    (only the chat treats it differently): one list is what every consumer
    already reads. A marker whose file is missing, escapes the workspace or
    exceeds :data:`MAX_RESOURCES` is dropped with a warning — the tool said
    something that isn't true, and a broken reference must not reach the UI.

    ``unattended`` flips what a resource note CLAIMS (see :func:`_note`). Both
    lists are collected either way: they ride the trace, which is what the
    session file and the UI read afterwards.
    """
    if "[[" not in (text or ""):
        return text, [], []

    root = workspace.resolve()
    found: dict[str, list[dict]] = {"resource": [], "source": []}
    seen: set[tuple[str, str]] = set()

    def _add(kind: str, key: str, item: dict) -> bool:
        if (kind, key) in seen:
            return True
        if len(found[kind]) >= MAX_RESOURCES:
            log.warning("%s cap reached, dropping: %s", kind, key)
            return False
        seen.add((kind, key))
        found[kind].append(item)
        return True

    def _replace(m: re.Match) -> str:
        kind, path, mime, title = (g.strip() for g in m.groups())
        shown = kind != "source"
        # A view is a resource to everyone downstream: same list, same note.
        slot = (title or "view") if kind == "view" else None
        bucket = "source" if kind == "source" else "resource"
        if path.lower().startswith(("http://", "https://")):
            if not urlsplit(path).netloc:
                log.warning("%s marker rejected (bad url): %s", kind, path)
                return ""
            if not _add(bucket, path, {"url": path, "mime": "text/uri-list",
                                       "title": title, **({"view": slot} if slot else {})}):
                return ""
            return _link_note(path, unattended) if shown else ""
        # Lexical guard first (the path comes from tool output, which can be
        # model-influenced), then realpath containment under the workspace.
        if not path or path.startswith("/") or ".." in path.split("/"):
            log.warning("%s marker rejected (bad path): %s", kind, path)
            return ""
        try:
            target = (root / path).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                raise OSError("outside workspace or not a file")
            size = target.stat().st_size
        except OSError as e:
            log.warning("%s marker dropped (%s): %s", kind, e, path)
            return ""
        if not _add(bucket, path, {
            "path": path,
            "mime": mime or "application/octet-stream",
            "title": title,
            "size": size,
            **({"view": slot} if slot else {}),
        }):
            return ""
        return _note(path, unattended) if shown else ""

    clean = MARKER_RE.sub(_replace, text).strip()
    return clean, found["resource"], found["source"]


def collapse_views(steps: list[dict], workspace: Path, debug: bool = False) -> None:
    """Keep only the NEWEST view of each slot in a finished turn, in place.

    Called once, on the trace the UI and the session file receive
    (``AgentExecutor._build_trace``), sub-agent traces included. A view is a
    picture of a state, not a deliverable: the answer shows where things ended
    up, and the frames before it are a film nobody asked for — twenty of them
    buried the reply under twenty thumbnails and cost as many image requests
    on every reload.

    A dropped frame leaves the trace, and its file leaves the disk: deleted,
    or — with ``debug`` on — moved to ``_resources/views/`` to be looked at,
    where the startup prune removes it after a couple of days. Only files in
    the resource store are ours: a tool's own output elsewhere in the
    workspace is left alone. Its path also goes out of the model's history, so
    nothing refers to it any more.

    The view frames carry a name of their own (``store_view``): two captures
    of an unchanged screen have identical bytes, and a content-addressed name
    would make deleting one blank the other.
    """
    entries: list[tuple[dict, int]] = []

    def walk(items) -> None:
        for step in items or []:
            if not isinstance(step, dict):
                continue
            for index, item in enumerate(step.get("resources") or []):
                if isinstance(item, dict) and item.get("view"):
                    entries.append((step, index))
            sub = step.get("sub_trace")
            if isinstance(sub, dict):
                walk(sub.get("steps"))

    walk(steps)
    if not entries:
        return
    # The last one of each slot wins: the walk is in document order, which is
    # the order the turn ran them in.
    kept = {id(step["resources"][index]) for step, index in
            {step["resources"][index]["view"]: (step, index)
             for step, index in entries}.values()}

    def superseded(item) -> bool:
        return bool(isinstance(item, dict) and item.get("view")) and id(item) not in kept

    gone: set[str] = set()
    for step in {id(step): step for step, _ in entries}.values():
        left, dropped = [], []
        for item in step.get("resources") or []:
            (dropped if superseded(item) else left).append(item)
        gone.update(item["path"] for item in dropped if item.get("path"))
        if left:
            step["resources"] = left
        else:
            step.pop("resources", None)
    for path in gone:
        attachments.drop_view_file(path, workspace, debug)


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
    if tail_line.startswith("[["):
        head = head[: len(head) - len(tail_line)]
    kept = {m.group(0) for m in MARKER_RE.finditer(head)}
    out = head + "\n... [truncated]"
    missing = [mk for mk in dict.fromkeys(all_markers) if mk not in kept]
    if missing:
        out += "\n" + "\n".join(missing)
    return out


def _link_note(url: str, unattended: bool) -> str:
    """The model-facing note for a link. The URL is repeated because a
    messaging channel delivers no link card: there the reply text is the only
    place the user can find it. Kept to one short line on purpose: a 4B model
    acts on what a tool result says, and every extra clause is one more thing it
    can latch onto instead of the instruction."""
    if unattended:
        return (f"[NOT shown, nobody is watching this turn: to send it, put "
                f"{url} in notify_user's message]")
    return (f"[link shown to the user, NOT opened: {url}. Write the URL in "
            f"your reply too]")


def _note(path: str, unattended: bool = False) -> str:
    """What the model reads in place of the marker: the path, and whether the
    user has already received the file — or the model re-sends it in prose.

    The delivered/not-delivered half is NOT cosmetic. "Shown" is true of a web
    chat and of a messaging channel (the connector sends the resources of the
    turn as photos or documents), and FALSE of an autonomous wake, where the
    reply reaches nobody and the only way out is
    ``notify_user(attachments=[...])``. Told the file was already delivered,
    the model writes a caption and attaches nothing — observed on the Orin,
    2026-09-17: a scheduled task drew a heart, called notify_user without
    ``attachments`` and reported success, having sent bare text.

    Nothing else goes in: the title repeated the tool's own prompt, and advice
    on how to read the file back was read by a 4B as a step to perform.
    """
    if unattended:
        return (f"[NOT shown, nobody is watching this turn: to send it, put "
                f"'{path}' in notify_user's attachments]")
    return f"[shown to the user: {path}]"