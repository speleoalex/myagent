"""Serve one file of the server's disk to the browser, safely.

One definition for the three routes that do it: ``GET /api/files/{path}`` (a
workspace resource), ``GET /api/browse/raw`` (the Files page) and WebDAV's
``GET``.

The headers are load-bearing:

- ``Content-Security-Policy: sandbox allow-scripts`` — an HTML file opened
  directly from one of these URLs runs in an OPAQUE origin: its own scripts
  still work, but it cannot read localStorage (where the UI keeps the API key)
  nor make credentialed same-origin calls. Do not remove it.
- ``X-Content-Type-Options: nosniff`` — the type is guessed from the
  extension; a browser free to sniff could run as a page a file we called
  text.
- ``Cache-Control`` is the caller's: a content-addressed resource may be
  cached forever, a file on the disk may not (someone edits it between two
  reads).

Path checks stay in each caller: they know what "inside" means for them
(workspace-relative, absolute, under a WebDAV root).
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi.responses import FileResponse

# Python 3.10's mimetypes table doesn't know webp — exactly the type ZIM
# article images come back as.
mimetypes.add_type("image/webp", ".webp")

# On every served file, whichever route serves it.
HEADERS = {
    "Content-Security-Policy": "sandbox allow-scripts",
    "X-Content-Type-Options": "nosniff",
}


def content_type(name: str) -> str:
    """The media type of a file, by its name. Shared by the download routes
    and by WebDAV's PROPFIND, so a file described and a file served agree."""
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def file_response(target: Path, download: bool = False,
                  cache_control: str = "no-store") -> FileResponse:
    headers = dict(HEADERS)
    headers["Cache-Control"] = cache_control
    mime = content_type(target.name)
    if download:
        # FileResponse(filename=...) writes a properly quoted
        # Content-Disposition: attachment for us.
        return FileResponse(target, media_type=mime, headers=headers,
                            filename=target.name)
    return FileResponse(target, media_type=mime, headers=headers)
