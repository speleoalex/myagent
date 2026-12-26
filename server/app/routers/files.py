"""Serve workspace files to the browser: ``GET /api/files/{path}``.

This is the delivery half of the tool -> chat resource channel
(``app/tools/resources.py``): tools drop files under the workspace
(``_resources/`` for anything meant to outlive a turn) and the chat UI points
``<img src>`` / download links here. Living under ``/api/`` is load-bearing
twice over: the API-key middleware guards it (and already accepts ``?api_key=``,
which is what a header-less ``<img>`` request needs), and the service worker
never caches it (``isApi`` in ui/sw.js — anything else same-origin is cached
forever).

Security posture:

- Read-only, GET only, whole workspace. The api_key holder can already read any
  workspace file through an agent with ``file_read``; this route grants no new
  reach, only a direct wire.
- Path traversal: a lexical refusal of ``..``/absolute paths first (the path is
  attacker-influencable), then realpath containment under config.workspace_dir(). The
  realpath check is correct HERE, unlike local_read's lexical-only rule: a
  library is assembled from symlinks pointing outside its root, the workspace
  is not.
- The sandboxing headers on every response are in ``app/file_serving.py``,
  together with the Files page and WebDAV's file routes: one definition.
- Traversal attempts, directories and missing files all answer the same 404:
  nothing to learn from the difference.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app import config
from app.file_serving import file_response
from app.storage.attachments import TEMPORARY_PREFIX

router = APIRouter()


@router.get("/{path:path}")
async def get_file(path: str, download: int = 0):
    if not path or path.startswith("/") or ".." in path.split("/"):
        raise HTTPException(status_code=404, detail="Not found")
    root = config.workspace_dir().resolve()
    try:
        target = (root / path).resolve()
    except OSError:
        raise HTTPException(status_code=404, detail="Not found")
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")

    # _resources/ names are content-addressed (…-<md5>.<ext>), so a long-lived
    # cache can never serve stale bytes; anything else in the workspace is a
    # mutable file an agent may rewrite between two requests.
    # A temporary chat's files (tmp-<id>/) are never cached: they must not
    # outlive the chat in the browser either.
    cache_control = (
        "private, max-age=86400, immutable"
        if path.startswith("_resources/")
        and not path.startswith(f"_resources/{TEMPORARY_PREFIX}") else "no-store"
    )
    return file_response(target, download=bool(download),
                         cache_control=cache_control)
