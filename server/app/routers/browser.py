"""Browse the server's filesystem from the UI: the Files page.

``GET /api/browse`` lists one folder (folders AND files, absolute paths);
``GET /api/browse/raw`` serves one file.

Not confined to a root, on purpose: whoever holds the API key already reaches
the whole filesystem through the agents' shell and file tools, and the point
is exploring the machine the server runs on. What is NOT given is writing:
the page is read-only, and the only methods here are GET.

One listing endpoint for the whole UI: the Files page and the folder picker
of Settings (``App.pickFolder``) both read ``/browse``. The picker's old
``GET /api/system/browse`` is gone rather than kept as a second way.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException

from app import config
from app.file_serving import file_response

router = APIRouter()


def _absolute(raw: str) -> Path:
    """An existing directory from a query value, or a 400.

    Nothing above the given directory is enforced: see the module docstring.
    """
    path = Path((raw or "").strip()).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise HTTPException(status_code=400,
                            detail="Not an absolute path to a directory.")
    return path.resolve()


@router.get("")
@router.get("/")
async def list_folder(path: str = "", hidden: int = 0):
    """Subfolders and files of `path` (default: the working directory)."""
    if path.strip():
        base = _absolute(path)
    else:
        # A workspace not created yet: start from its nearest existing parent.
        base = config.workspace_dir()
        while not base.is_dir() and base.parent != base:
            base = base.parent
        base = base.resolve()
    entries, readable = [], True
    try:
        with os.scandir(base) as scanned:
            for entry in scanned:
                if not hidden and entry.name.startswith("."):
                    continue
                # Per entry: one that cannot be stat'ed (EACCES on a
                # container's mount point, say) must not hide its siblings.
                try:
                    info = entry.stat(follow_symlinks=False)
                    is_dir = entry.is_dir(follow_symlinks=True)
                except OSError:
                    continue
                entries.append({
                    "name": entry.name,
                    "dir": is_dir,
                    # A folder carries no length; a link carries its own.
                    "size": 0 if is_dir else info.st_size,
                    "mtime": info.st_mtime,
                    "link": entry.is_symlink(),
                })
    except OSError:
        readable = False
    # Folders first, then by name, case-insensitively: the order a file
    # manager shows and the one a person scans for.
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
    return {"path": str(base),
            "parent": str(base.parent) if base.parent != base else None,
            "home": str(Path.home()),
            "entries": entries,
            "readable": readable}


@router.get("/raw")
async def raw_file(path: str = "", download: int = 0):
    """One file, absolute path. 404 for anything else, with no detail."""
    if not path or "\0" in path:
        raise HTTPException(status_code=404, detail="Not found")
    raw = Path(path).expanduser()
    if not raw.is_absolute() or ".." in raw.parts:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        target = raw.resolve()
    except OSError:
        raise HTTPException(status_code=404, detail="Not found")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return file_response(target, download=bool(download))
