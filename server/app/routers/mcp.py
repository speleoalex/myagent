"""CRUD, connection testing, OAuth authorization and presets for MCP servers.

Secrets (``bearer``, ``oauth.client_secret``, and every value of ``env`` /
``headers``) come back as stored: the form covers them (app.routers.secrets). A
PUT that sends the mask back keeps the stored value, the same convention as the
models router. The agent tool manage_mcp (app.tools.integration_tools) never
shows them and cannot start an authorization: that needs a click in a browser.

The OAuth callback is a browser navigation, so it cannot carry the API key: the
path is in app.state.self_authenticated_prefixes and the credential is the
``state`` this server generated and holds in memory (app.mcp.manager).
"""

import html
import logging
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ValidationError

from app import config
from app.locality import mcp_in_cloud
from app.mcp import naming, presets as mcp_presets
from app.mcp.client import McpError
from app.mcp.manager import same_target
from app.models import MCP_ID_MAX_LEN, McpServer
from app.routers.secrets import SECRET_MASK

log = logging.getLogger(__name__)

router = APIRouter()


def _manager(request: Request):
    # The manager owns the config store too (save_config/delete_config/raw_*):
    # every write reloads its cache, so the router never touches the store or
    # calls reload() itself.
    return request.app.state.mcp


def _public(data: dict, request: Request) -> dict:
    """Stored config as the frontend should see it: normalized, plus live
    status. Secrets included: the form covers them (app.routers.secrets)."""
    try:
        data = McpServer(**data).model_dump()
    except (ValidationError, TypeError):
        pass  # malformed stored config: hand it back as-is rather than 500
    out = dict(data)
    out["status"] = _manager(request).status(data.get("id") or "")
    out["cloud"] = mcp_in_cloud(data)
    return out


def _unmask(new: McpServer, existing: dict) -> McpServer:
    """Resolve the mask sentinel (app.routers.secrets) against the stored
    config, per key."""
    if new.bearer == SECRET_MASK:
        new.bearer = existing.get("bearer", "")
    if new.oauth.client_secret == SECRET_MASK:
        new.oauth.client_secret = (existing.get("oauth") or {}).get("client_secret", "")
    for field in ("env", "headers"):
        stored = existing.get(field) or {}
        current = getattr(new, field) or {}
        resolved = {
            key: (stored.get(key, "") if value == SECRET_MASK else value)
            for key, value in current.items()
        }
        setattr(new, field, resolved)
    return new


# ----------------------------------------------------------------------
# Fixed routes MUST be declared before /{server_id} or they'd be captured
# as a server id (same hazard the tools router documents for /native).
# ----------------------------------------------------------------------

@router.get("")
async def list_servers(request: Request):
    return [_public(s, request) for s in _manager(request).raw_all()]


@router.get("/presets")
async def list_presets(request: Request):
    """The servers shipped with the app, each with its preset.json (name and
    description per language, the OAuth endpoints, the setup steps). Read in
    place, no network: a preset is data, never code."""
    manager = _manager(request)
    return [{**preset, "installed": manager.exists(str(preset.get("id") or ""))}
            for preset in mcp_presets.load()]


@router.get("/presets/{preset_id}/icon")
async def preset_icon(preset_id: str):
    path = mcp_presets.icon(preset_id)
    if path is None:
        raise HTTPException(404, "preset icon not found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


class AuthStart(BaseModel):
    """Where the provider should send the browser back (the UI's own origin)."""
    redirect_uri: str = ""


@router.post("/{server_id}/auth/start")
async def auth_start(server_id: str, body: AuthStart, request: Request):
    """Prepare the authorization and hand back the URL to open.

    HTTP 200 with the URL, or HTTP 400 with the reason: discovery failures are
    normal here (a server that publishes nothing), not a bug in the request.
    """
    redirect_uri = _redirect_uri(body.redirect_uri)
    manager = _manager(request)
    if manager.get(server_id) is None:
        raise HTTPException(404, f"MCP server not found: {server_id}")
    try:
        return await manager.begin_auth(server_id, redirect_uri)
    except McpError as e:
        raise HTTPException(400, str(e))


@router.get("/oauth/callback", response_class=HTMLResponse)
async def oauth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """Where the provider sends the browser. NOT the API: no key, only state."""
    manager = _manager(request)
    if error:
        return _callback_page(f"Authorization refused: {error}", ok=False)
    if not code or not state:
        return _callback_page("The authorization came back without a code.", ok=False)
    try:
        server_id = await manager.complete_auth(state, code)
    except McpError as e:
        log.warning("MCP authorization failed: %s", e)
        return _callback_page(f"Authorization failed: {e}", ok=False)
    return _callback_page(f"Server '{server_id}' connected. You can close this tab.", ok=True)


@router.get("/{server_id}/auth")
async def auth_status(server_id: str, request: Request):
    """Status plus the tokens in clear, like every other secret of the app."""
    try:
        return _manager(request).auth_view(server_id)
    except McpError as e:
        raise HTTPException(404, str(e))


@router.delete("/{server_id}/auth")
async def auth_disconnect(server_id: str, request: Request):
    try:
        await _manager(request).disconnect(server_id)
    except McpError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@router.get("/status")
async def status_all(request: Request):
    manager = _manager(request)
    return {s.id: manager.status(s.id) for s in manager.servers()}


class TestRequest(McpServer):
    """A (possibly unsaved) server draft to probe."""


@router.post("/test")
async def test_server(draft: TestRequest, request: Request):
    """Connect, initialize, list tools, tear down. Never leaves a subprocess.

    Returns HTTP 200 with ``{"ok": false, "error": ...}`` on failure so the UI can
    render the reason in the panel instead of a toast full of JSON.
    """
    cfg = draft.model_copy()  # _unmask mutates; FastAPI already validated it
    existing = _manager(request).raw_get(cfg.id)
    # Mask sentinels are resolved from the stored config ONLY when this draft
    # still points at the same target: a probe of another address carries no
    # intent to reuse this server's token. When the target differs, masked
    # values resolve to empty.
    if existing and same_target(cfg, existing):
        cfg = _unmask(cfg, existing)
    else:
        cfg = _unmask(cfg, {})
    return await _manager(request).test(cfg)


class ImportRequest(BaseModel):
    """A Claude-Desktop / VS Code style config blob."""
    config: dict = {}
    overwrite: bool = False


@router.post("/import")
async def import_servers(req: ImportRequest, request: Request):
    """Import a ``{"mcpServers": {...}}`` blob. Per-entry results, never all-or-nothing."""
    blob = req.config or {}
    entries = blob.get("mcpServers") or blob.get("servers") or blob
    if not isinstance(entries, dict) or not entries:
        raise HTTPException(400, "No server definitions found (expected an "
                                 "'mcpServers' object)")

    manager = _manager(request)
    created: list[dict] = []
    skipped: list[dict] = []
    # Ids taken WITHIN this request only. Deduping against the ids already on
    # disk would rename an existing entry to "<id>-2" and import it again, so
    # re-importing the same file would pile up duplicates instead of reporting
    # "already exists" (which is what the caller needs to hear).
    used: set[str] = set()

    for raw_name, spec in entries.items():
        if not isinstance(spec, dict):
            skipped.append({"name": str(raw_name), "reason": "not an object"})
            continue
        server_id = _slugify_id(str(raw_name), used)
        if not server_id:
            skipped.append({"name": str(raw_name), "reason": "cannot derive a valid id"})
            continue
        if manager.exists(server_id) and not req.overwrite:
            skipped.append({"name": str(raw_name), "id": server_id,
                            "reason": "already exists (tick overwrite to replace it)"})
            continue
        try:
            cfg = _from_blob(server_id, str(raw_name), spec)
        except (ValidationError, ValueError) as e:
            skipped.append({"name": str(raw_name), "id": server_id,
                            "reason": _first_error(e)})
            continue
        manager.save_config(cfg)
        used.add(cfg.id)
        created.append({"id": cfg.id, "name": cfg.name, "transport": cfg.transport,
                        "enabled": cfg.enabled})

    for entry in created:
        manager.schedule_refresh(entry["id"])
    return {"created": created, "skipped": skipped}


# ----------------------------------------------------------------------
# Per-server routes
# ----------------------------------------------------------------------

@router.post("", status_code=201)
async def create_server(server: McpServer, request: Request):
    manager = _manager(request)
    if manager.exists(server.id):
        raise HTTPException(409, f"MCP server already exists: {server.id}")
    server = _unmask(server, {})
    await manager.apply_config(server)
    return _public(server.model_dump(), request)


@router.get("/{server_id}")
async def get_server(server_id: str, request: Request):
    data = _manager(request).raw_get(server_id)
    if data is None:
        raise HTTPException(404, f"MCP server not found: {server_id}")
    return _public(data, request)


@router.put("/{server_id}")
async def update_server(server_id: str, server: McpServer, request: Request):
    manager = _manager(request)
    # exists(), not raw_get(): an invalid stored config must stay repairable
    # by overwriting it (there is nothing readable to keep secrets from).
    if not manager.exists(server_id):
        raise HTTPException(404, f"MCP server not found: {server_id}")
    existing = manager.raw_get(server_id) or {}
    server.id = server_id
    server = _unmask(server, existing)
    await manager.apply_config(server)
    return _public(server.model_dump(), request)


@router.delete("/{server_id}")
async def delete_server(server_id: str, request: Request):
    manager = _manager(request)
    if not manager.exists(server_id):
        raise HTTPException(404, f"MCP server not found: {server_id}")
    await manager.delete_config(server_id)
    return {"ok": True}


@router.post("/{server_id}/refresh")
async def refresh_server(server_id: str, request: Request):
    manager = _manager(request)
    if manager.get(server_id) is None:
        # Distinguish "no such entry" from "the entry exists but its config is
        # invalid" — the list endpoint shows the latter, so a bare 404 here
        # contradicted what the user could see.
        reason = manager.invalid_reason(server_id)
        if reason:
            raise HTTPException(400, f"MCP server config is invalid: {reason}")
        raise HTTPException(404, f"MCP server not found: {server_id}")
    status = await manager.refresh(server_id)
    return {"server": server_id, "status": status,
            "tools": manager.defs_for_tool_ids([naming.wildcard_for(server_id)])}


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def _redirect_uri(value: str) -> str:
    """Where the provider may send the browser back.

    OAuth 2.1 allows HTTPS or loopback. `config.host_allowed` is the same name
    check the DNS-rebinding guard uses, so an install reached by a public name
    (behind a reverse proxy) is accepted exactly when it is a name this server
    answers to.
    """
    uri = (value or "").strip()
    parts = urlsplit(uri)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and config.host_allowed(parts.netloc):
        return uri
    if parts.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return uri
    raise HTTPException(400, "the redirect URI must be https under this "
                             "server's name, or http on loopback")


_CALLBACK_STYLE = ("body{font-family:system-ui,sans-serif;max-width:32rem;"
                   "margin:4rem auto;padding:0 1rem;line-height:1.5}")

def _callback_page(message: str, ok: bool) -> HTMLResponse:
    """The tab the provider lands in: one sentence, and the way back."""
    title = "MyAgent" if ok else "MyAgent: authorization failed"
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title><style>{_CALLBACK_STYLE}</style></head>
<body><h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>
<p><a href="/#/tools/mcp">Tools - MCP servers</a></p></body></html>"""
    return HTMLResponse(body, status_code=200 if ok else 400, headers={
        "Cache-Control": "no-store",
        # The authorization code is in the URL of this page: no referrer.
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'",
    })

def _slugify_id(name: str, taken: set[str]) -> str:
    """Derive a valid McpServer id from a config key ("my Server.v2" -> "my-server-v2").

    The result is validated by the McpServer model itself, so an unusable slug
    surfaces as a per-entry skip reason rather than being rejected here. The
    length cap is the model's own (MCP_ID_MAX_LEN), never a re-typed number.
    """
    base = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower())
    base = base.strip("-_")[:MCP_ID_MAX_LEN].strip("-_")
    if not base:
        return ""
    if base not in taken:
        return base
    for n in range(2, 100):
        suffix = f"-{n}"
        candidate = base[: MCP_ID_MAX_LEN - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
    return ""


def _from_blob(server_id: str, display_name: str, spec: dict) -> McpServer:
    """Map one Claude-Desktop-style entry onto an McpServer.

    Unknown keys (autoApprove, alwaysAllow, timeout in ms, ...) are ignored;
    `disabled: true` is honoured as enabled=False.
    """
    url = spec.get("url") or spec.get("serverUrl") or ""
    declared = (spec.get("type") or spec.get("transport") or "").lower()
    if declared == "sse":
        # The 2024-11-05 HTTP+SSE transport is a different protocol from
        # Streamable HTTP, not a variant of it: importing it as "http" would
        # produce a server that only fails at connect time, with a confusing
        # error. Say so instead. (Such a server can be fronted by mcp-remote
        # over stdio.)
        raise ValueError(
            "the deprecated HTTP+SSE transport is not supported — use a "
            "Streamable HTTP endpoint, or front it with mcp-remote over stdio"
        )
    transport = "http" if (url or declared in ("http", "streamable-http")) else "stdio"
    data = {
        "id": server_id,
        "name": display_name[:60],
        "transport": transport,
        "enabled": not bool(spec.get("disabled")),
    }
    if transport == "stdio":
        data["command"] = str(spec.get("command") or "")
        args = spec.get("args")
        data["args"] = [str(a) for a in args] if isinstance(args, list) else []
        env = spec.get("env")
        data["env"] = {str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {}
        data["cwd"] = str(spec.get("cwd") or "")
    else:
        data["url"] = str(url)
        headers = spec.get("headers")
        data["headers"] = (
            {str(k): str(v) for k, v in headers.items()} if isinstance(headers, dict) else {}
        )
    return McpServer(**data)


def _first_error(e: Exception) -> str:
    if isinstance(e, ValidationError):
        errors = e.errors()
        if errors:
            first = errors[0]
            return str(first.get("msg") or first)
    return str(e)
