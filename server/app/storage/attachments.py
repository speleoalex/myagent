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


def _store_under(subdir: str, raw: bytes, name: str, kind: str) -> str | None:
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
    fname = f"{safe}-{hashlib.md5(raw).hexdigest()[:8]}{safe_ext}"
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
