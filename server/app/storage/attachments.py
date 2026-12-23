"""Where attachments land on disk so tools can open them.

Attachments arrive in a chat request, but tools take paths. They are
written under ``<workspace>/_attachments/`` and addressed by content hash, so the
same upload reused across turns keeps a stable path and is never rewritten.

Shared because there are three producers: the web chat's upload (the original
file, before the message names it by path), the executor materializing what
came inline (pasted text, channel files), and a connector plugin storing an
inbound voice note before handing it to the transcription tool.

``_resources/`` is the sibling dir with the OPPOSITE retention: ``_attachments``
is 24h scratch (swept by the executor's prune), ``_resources`` holds files the
chat UI renders and sessions reference indefinitely — never auto-pruned,
cleaned manually. Content-addressed names make re-emission a no-op, not a copy.
The one exception is ``_resources/views/``: the frames a VIEW superseded
(``app/tools/resources.py:collapse_views``), kept only while debug was on and
swept after :data:`VIEW_KEEP_DAYS`.

A temporary chat (app.engine.privacy) writes into a folder of its own in both,
``tmp-<chat id>/``: deleting the two folders when the chat ends takes every file
made for it, uploads never sent included, and never a file another chat shares.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import time
import uuid

from app import config
from app.engine import privacy

log = logging.getLogger(__name__)

SUBDIR = "_attachments"
RESOURCES_SUBDIR = "_resources"

#: The largest file a chat takes. The web UI checks the same number before
#: uploading (MAX_FILE in ui/pages/chat.js).
MAX_BYTES = 20 * 1024 * 1024


def is_text(raw: bytes) -> bool:
    """Whether a file can go into a prompt as it is: UTF-8 without NUL bytes.
    Decided on the bytes, not on the name or the browser's type, which is
    often empty and says nothing about a file with an unknown extension."""
    if b"\0" in raw:
        return False
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def store_attachment(raw: bytes, name: str, kind: str = "file") -> str | None:
    """Write ``raw`` under the workspace attachments dir and return its
    workspace-relative path (``_attachments/<name>-<hash><ext>``), or None if it
    could not be written."""
    return _store_under(SUBDIR, raw, name, kind)


def store_resource(raw: bytes, name: str, kind: str = "file") -> str | None:
    """Same contract as :func:`store_attachment`, but under ``_resources/`` —
    for files meant to be SHOWN to the user via the resource channel
    (``app/tools/resources.py``), which outlive the attachments prune."""
    return _store_under(RESOURCES_SUBDIR, raw, name, kind)


def store_view(raw: bytes, name: str, kind: str = "image") -> str | None:
    """A frame of a VIEW (``app/tools/resources.py``): the current look of
    something, which the next frame replaces.

    Content-addressed like any resource it is NOT. A screen that has not
    changed yields the same bytes twice, and two frames sharing a file would
    mean that dropping the older one (``collapse_views``) blanks the newer.
    So every frame gets a token of its own, and the turn keeps one."""
    return _store_under(RESOURCES_SUBDIR, raw, name, kind, unique=True)


#: Where a dropped view frame goes with debug on, under the resource store:
#: kept to be looked at, and swept by :func:`prune_views` after a couple of days.
VIEWS_SUBDIR = "views"
VIEW_KEEP_DAYS = 2


def drop_view_file(rel_path: str, workspace, debug: bool = False) -> None:
    """Dispose of a view frame the turn no longer shows (the newer frame of
    its slot replaced it — ``app/tools/resources.py:collapse_views``).

    Only the resource store is ours: a tool's output elsewhere in the
    workspace stays, since the user may have asked for that file. With
    ``debug`` on the frame is moved to ``_resources/views/`` instead, so the
    film of a turn can be looked at while it is being debugged."""
    if not rel_path or rel_path.startswith("/") or ".." in rel_path.split("/"):
        return
    root = workspace.resolve()
    try:
        src = (root / rel_path).resolve()
        if not src.is_relative_to((root / RESOURCES_SUBDIR).resolve()) or not src.is_file():
            return
        if debug:
            aside = src.parent / VIEWS_SUBDIR
            aside.mkdir(parents=True, exist_ok=True)
            os.replace(src, aside / src.name)
        else:
            src.unlink()
    except OSError as e:
        log.warning("could not drop the view %s: %s", rel_path, e)


def prune_views(max_age_days: int = VIEW_KEEP_DAYS) -> int:
    """Delete the view frames kept for inspection, at start.

    The chat and the session file keep the LAST frame of every turn in
    ``_resources/`` (a normal resource, never pruned); what is in
    ``views/`` is the film behind those frames, kept only while debug was on.
    A temporary chat's folder goes with the chat."""
    base = config.workspace_dir() / RESOURCES_SUBDIR
    if not base.is_dir():
        return 0
    limit = time.time() - max_age_days * 86400
    removed = 0
    for folder in [base / VIEWS_SUBDIR, *base.glob(f"{TEMPORARY_PREFIX}*/{VIEWS_SUBDIR}")]:
        if not folder.is_dir():
            continue
        for item in folder.iterdir():
            try:
                if item.is_file() and item.stat().st_mtime < limit:
                    item.unlink()
                    removed += 1
            except OSError:
                pass
    if removed:
        log.info("pruned %d view frame(s) older than %d days", removed, max_age_days)
    return removed


def _store_under(subdir: str, raw: bytes, name: str, kind: str,
                 unique: bool = False) -> str | None:
    """Both the stem and the extension are sanitized: an unsanitized extension
    carrying a NUL byte made write_bytes raise ValueError, which is not an
    OSError and so aborted the whole turn."""
    chat = privacy.temporary()
    if chat:
        subdir = f"{subdir}/{TEMPORARY_PREFIX}{chat}"
    workdir = config.workspace_dir() / subdir
    try:
        workdir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        log.warning("cannot create %s dir: %s", subdir, e)
        return None
    stem, ext = os.path.splitext(name or kind)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", stem)[:40] or kind
    safe_ext = re.sub(r"[^A-Za-z0-9_.-]", "_", ext)[:16]
    token = hashlib.md5(raw).hexdigest()[:8]
    if unique:
        token += uuid.uuid4().hex[:6]
    fname = f"{safe}-{token}{safe_ext}"
    dest = workdir / fname
    if not dest.exists():
        try:
            dest.write_bytes(raw)
        except (OSError, ValueError) as e:
            log.warning("cannot write attachment '%s': %s", name, e)
            return None
    return f"{subdir}/{fname}"


#: The folder of a temporary chat's files, under each of the two dirs.
TEMPORARY_PREFIX = "tmp-"


def _temporary_dirs():
    for subdir in (SUBDIR, RESOURCES_SUBDIR):
        base = config.workspace_dir() / subdir
        if base.is_dir():
            yield from (d for d in base.glob(TEMPORARY_PREFIX + "*") if d.is_dir())


def remove_chat_files(session_id: str) -> None:
    """Delete what was written for a temporary chat that ended."""
    for subdir in (SUBDIR, RESOURCES_SUBDIR):
        shutil.rmtree(config.workspace_dir() / subdir / f"{TEMPORARY_PREFIX}{session_id}",
                      ignore_errors=True)


def remove_orphan_chat_files(exists) -> None:
    """At start: the folders of chats that are gone (a server stopped while a
    temporary chat ended). A chat kept with "Keep this chat" still exists, in
    the history, and keeps its files."""
    for folder in _temporary_dirs():
        if not exists(folder.name[len(TEMPORARY_PREFIX):]):
            shutil.rmtree(folder, ignore_errors=True)
