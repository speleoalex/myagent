"""Read-only WebDAV: mount the agents' folders from another computer.

The server half of "open that folder from the PC" with no third-party
software: the standard library only (ElementTree for the XML), and the
client's own WebDAV support (macOS Finder, Windows' network drive, davfs2).

Read-only, deliberately: there is no PUT, MKCOL, DELETE or LOCK. A page that
can only read is one thing; a mounted drive every program on the PC can write
back is another, and the agents already have their own write tools.

Only named roots, unlike ``/api/browse`` which walks the whole disk: a mount
is a persistent credential and an enumerable tree, so it exposes the
workspace, the home and the agents' folders, and nothing else. For a folder
outside these, the page prints an sshfs command instead.

Auth is the API key as HTTP Basic (``Authorization: Basic base64(x:key)``),
accepted by the API-key middleware in main.py, which also sends the challenge
these clients need. Over plain HTTP the key travels in cleartext: the Files
page says so and points at TLS.

The hrefs are built from the request's own prefix and quoted segment by
segment, so a mount works under a reverse-proxy path and a file name with
spaces or ``&`` comes back a valid URL.
"""

from __future__ import annotations

import os
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote
import xml.etree.ElementTree as ET

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app import config
from app.file_serving import HEADERS, content_type, file_response
from app.ids import is_valid_id

router = APIRouter()

DAV = "DAV:"
ET.register_namespace("d", DAV)

# What OPTIONS advertises. No class 2: locking is part of writing.
DAV_ALLOW = "OPTIONS, GET, HEAD, PROPFIND"


def _q(name: str) -> str:
    return f"{{{DAV}}}{name}"


def _roots(request: Request) -> list[tuple[str, str, Path]]:
    """(url segments, display name, folder) for every mounted collection.

    Rebuilt per request: the working folder and an agent's folder are both
    changeable from the UI, and a mount that needs a restart to see them
    would be a bug of its own.
    """
    roots = [("workspace", "Workspace", config.workspace_dir()),
             ("home", "Home", Path.home())]
    try:
        agents = request.app.state.stores.agents.list_all()
    except Exception:
        agents = []
    for data in agents:
        folder = data.get("folder") or {}
        path = folder.get("path") if isinstance(folder, dict) else ""
        agent_id = data.get("id", "")
        if path and isinstance(agent_id, str) and is_valid_id(agent_id):
            roots.append((f"agent/{agent_id}", str(data.get("name") or agent_id),
                          Path(path)))
    return roots


def _match(roots, parts: list[str]):
    """The root a URL path starts with, and the rest of the parts."""
    for segments, _display, folder in roots:
        key = segments.split("/")
        if parts[:len(key)] == key:
            return folder, parts[len(key):]
    return None


def _safe(folder: Path, rest: list[str]) -> Path:
    """The folder joined with `rest`, refused unless it stays inside it.

    Lexical ``..`` first (the parts come from the URL), then realpath: a
    symlink inside the workspace that points at /etc must not become a door.
    """
    if any(part in ("", ".", "..") or "\0" in part for part in rest):
        raise HTTPException(status_code=404, detail="Not found")
    try:
        base = folder.resolve()
        target = base.joinpath(*rest).resolve()
    except OSError:
        raise HTTPException(status_code=404, detail="Not found")
    if not target.is_relative_to(base) or not target.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return target


def _prefix(request: Request, rel: str) -> str:
    """The URL up to and including the mount (``/api/webdav/``)."""
    path = request.url.path
    if rel and path.endswith("/" + rel):
        return path[: -len(rel)]
    return path.rstrip("/") + "/"


def _href(prefix: str, segments: list[str], is_dir: bool) -> str:
    url = prefix + "/".join(quote(part, safe="") for part in segments)
    return url + "/" if is_dir else url


def _response(href: str, name: str, target: Path | None,
              is_dir: bool) -> ET.Element:
    response = ET.Element(_q("response"))
    ET.SubElement(response, _q("href")).text = href
    propstat = ET.SubElement(response, _q("propstat"))
    prop = ET.SubElement(propstat, _q("prop"))
    ET.SubElement(prop, _q("displayname")).text = name
    resource_type = ET.SubElement(prop, _q("resourcetype"))
    if is_dir:
        ET.SubElement(resource_type, _q("collection"))
    ET.SubElement(prop, _q("supportedlock"))
    info = None
    if target is not None:
        try:
            info = target.stat()
        except OSError:
            # A dead symlink or an unreachable mount: still a named entry,
            # just with nothing to say about its size or date.
            info = None
    if info is not None:
        ET.SubElement(prop, _q("getlastmodified")).text = formatdate(
            info.st_mtime, usegmt=True)
        if not is_dir:
            ET.SubElement(prop, _q("getcontentlength")).text = str(info.st_size)
            ET.SubElement(prop, _q("getcontenttype")).text = content_type(
                target.name)
    ET.SubElement(propstat, _q("status")).text = "HTTP/1.1 200 OK"
    return response


def _children(target: Path, parts: list[str], prefix: str):
    """The entries of a folder, symlinks that leave the mount excluded."""
    base = target.resolve()
    out = []
    try:
        with os.scandir(target) as entries:
            for entry in entries:
                try:
                    if entry.is_symlink() and not Path(entry.path).resolve().is_relative_to(base):
                        continue
                    is_dir = entry.is_dir(follow_symlinks=True)
                except OSError:
                    continue
                out.append((_href(prefix, parts + [entry.name], is_dir),
                            entry.name, Path(entry.path), is_dir))
    except OSError:
        pass
    out.sort(key=lambda item: (not item[3], item[1].lower()))
    return out


@router.api_route("", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"])
@router.api_route("/{rel:path}", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"])
async def dav(request: Request, rel: str = ""):
    # Off until switched on (Files page -> From your computer): a mount is a
    # credential that outlives the page, so it does not sit open by default.
    if not config.settings.webdav_enabled:
        raise HTTPException(status_code=404, detail="Not found")
    if request.method == "OPTIONS":
        # Answered for any path, existing or not: clients probe the root
        # before they know what is there.
        return Response(status_code=200, headers={
            "DAV": "1", "Allow": DAV_ALLOW, "MS-Author-Via": "DAV"})

    parts = [part for part in rel.strip("/").split("/") if part]
    if any(part in (".", "..") or "\0" in part for part in parts):
        raise HTTPException(status_code=404, detail="Not found")
    roots = _roots(request)
    prefix = _prefix(request, rel.strip("/"))
    current = _match(roots, parts)

    if request.method in ("GET", "HEAD"):
        if current is None:
            # The virtual root and every collection: nothing to download.
            raise HTTPException(status_code=404, detail="Not found")
        target = _safe(current[0], current[1])
        if target.is_dir():
            raise HTTPException(status_code=404, detail="Not found")
        if request.method == "HEAD":
            try:
                info = target.stat()
            except OSError:
                raise HTTPException(status_code=404, detail="Not found")
            headers = dict(HEADERS)
            headers.update({
                "Cache-Control": "no-store",
                "Content-Type": content_type(target.name),
                "Content-Length": str(info.st_size),
                "Last-Modified": formatdate(info.st_mtime, usegmt=True),
            })
            return Response(status_code=200, headers=headers)
        return file_response(target)

    # PROPFIND
    depth = 1 if request.headers.get("depth", "1").lower() != "0" else 0
    resources = []  # (href, display, path or None, is_dir)
    if parts == []:
        name = (config.settings.instance_name or "").strip() or "MyAgent"
        resources.append((prefix, name, None, True))
        if depth:
            for segments, display, folder in roots:
                resources.append((_href(prefix, segments.split("/"), True),
                                  display, folder, True))
    else:
        if current is None:
            raise HTTPException(status_code=404, detail="Not found")
        target = _safe(current[0], current[1])
        is_dir = target.is_dir()
        resources.append((_href(prefix, parts, is_dir),
                          target.name or "/", target, is_dir))
        if depth and is_dir:
            resources.extend(_children(target, parts, prefix))

    multistatus = ET.Element(_q("multistatus"))
    for href, name, target, is_dir in resources:
        multistatus.append(_response(href, name, target, is_dir))
    return Response(content=ET.tostring(multistatus, encoding="utf-8",
                                        xml_declaration=True),
                    status_code=207,
                    media_type='application/xml; charset="utf-8"')
