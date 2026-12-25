"""OAuth 2.1 for MCP servers: the ONLY module that knows the authorization wire format.

The flow is the one the MCP specification (2025-06-18, *Authorization*) builds
on OAuth 2.1: an unauthenticated request earns a 401 carrying a
``resource_metadata`` URL (RFC 9728), the resource metadata names the
authorization server, and the server's metadata (RFC 8414) publishes the
endpoints. Dynamic client registration (RFC 7591) is used when the server
offers it; otherwise the client id and secret come from the server's config,
which is how Google works. Authorization code with PKCE (S256), a ``state``
that only this install knows, and the ``resource`` parameter (RFC 8707) that
binds the token to the MCP endpoint.

What this module does NOT do: it never talks to the MCP server (that is
client.py), it never decides when to reconnect (the manager), and it never
touches the server config (the manager owns it). It is handed a JsonStore for
the tokens and a config object, nothing else.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx

from app.mcp.client import CLIENT_INFO, PROTOCOL_VERSION, AuthRequired, McpError
from app.storage.store import JsonStore

log = logging.getLogger(__name__)

# Endpoints of a *preset* fill these in when the provider publishes no
# discovery document. Everything else is discovered.
_DISCOVERY_TIMEOUT = 10.0
_JSON_HEADERS = {"accept": "application/json", "content-type": "application/json"}
_LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}

# A token is refreshed this long before it expires, so a turn never starts with
# a token that dies mid-request.
_REFRESH_MARGIN = 60


class OAuth:
    """Tokens, discovery and the authorization-code flow for every MCP server."""

    def __init__(self, store: JsonStore):
        self._store = store
        self._tokens: dict[str, dict] = {}   # in-memory copy of the token files
        self._locks: dict[str, asyncio.Lock] = {}
        # sid -> (fingerprint of the endpoints, metadata). An edited server must
        # not keep using the endpoints discovered for the old address.
        self._meta: dict[str, tuple[tuple, dict]] = {}

    # ------------------------------------------------------------------
    # tokens
    # ------------------------------------------------------------------

    def tokens(self, server_id: str) -> dict | None:
        if server_id not in self._tokens:
            stored = self._store.get(server_id)
            if not isinstance(stored, dict) or not stored.get("access_token"):
                return None
            self._tokens[server_id] = stored
        return self._tokens[server_id]

    def status(self, cfg) -> dict:
        """What the UI shows about the authorization, without the secrets."""
        tok = self.tokens(cfg.id) or {}
        expires_at = int(tok.get("expires_at") or 0)
        if not tok:
            state = "required"
        elif expires_at and expires_at <= time.time():
            state = "expired"
        else:
            state = "authorized"
        return {
            "state": state,
            "expires_at": expires_at or None,
            "scopes": tok.get("scopes") or list(cfg.oauth.scopes or []),
            "has_refresh": bool(tok.get("refresh_token")),
        }

    def visible(self, cfg) -> dict:
        """Status plus the tokens in clear, like every other secret of the app
        (the UI covers them with SecretField)."""
        tok = self.tokens(cfg.id) or {}
        return {
            **self.status(cfg),
            "access_token": tok.get("access_token") or "",
            "refresh_token": tok.get("refresh_token") or "",
            "token_type": tok.get("token_type") or "",
        }

    async def access_token(self, cfg) -> str:
        """A bearer token for the next request, refreshed if it is about to die."""
        tok = self.tokens(cfg.id)
        if not tok:
            raise AuthRequired("authorization required")
        expires_at = int(tok.get("expires_at") or 0)
        if expires_at and expires_at - _REFRESH_MARGIN <= time.time():
            return await self.refresh(cfg)
        return tok["access_token"]

    async def refresh(self, cfg) -> str:
        """Refresh once per server: concurrent requests wait for the same one."""
        sid = cfg.id
        lock = self._locks.setdefault(sid, asyncio.Lock())
        async with lock:
            tok = self.tokens(sid) or {}
            expires_at = int(tok.get("expires_at") or 0)
            if tok.get("access_token") and (
                not expires_at or expires_at - _REFRESH_MARGIN > time.time()
            ):
                return tok["access_token"]  # another waiter already did it
            if not tok.get("refresh_token"):
                raise AuthRequired("authorization expired: authorize the server again")
            meta = await self.discover(cfg)
            try:
                result = await self._token_request(cfg, meta, {
                    "grant_type": "refresh_token",
                    "refresh_token": tok["refresh_token"],
                })
            except McpError as e:
                # The grant was revoked or the refresh token expired: drop what
                # we have, so the status says "required" instead of "authorized".
                self.forget_tokens(sid)
                raise AuthRequired(f"authorization expired: {e}") from e
            self._save(sid, result, cfg.oauth.scopes)
            return result["access_token"]

    async def exchange(self, cfg, code: str, verifier: str, redirect_uri: str) -> None:
        meta = await self.discover(cfg)
        result = await self._token_request(cfg, meta, {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        })
        self._save(cfg.id, result, cfg.oauth.scopes)

    async def revoke(self, cfg) -> None:
        """Best effort: ask the server to invalidate the grant, then forget it."""
        tok = self.tokens(cfg.id) or {}
        token = tok.get("refresh_token") or tok.get("access_token") or ""
        meta = {}
        try:
            meta = await self.discover(cfg)
        except McpError as e:
            log.debug("mcp[%s] cannot discover the revocation endpoint: %s", cfg.id, e)
        endpoint = (meta.get("revocation_endpoint") or cfg.oauth.revocation_endpoint or "").strip()
        if endpoint and token:
            try:
                async with httpx.AsyncClient(timeout=_DISCOVERY_TIMEOUT) as http:
                    await http.post(endpoint, data={"token": token},
                                    headers={"content-type": "application/x-www-form-urlencoded"})
            except httpx.HTTPError as e:
                log.debug("mcp[%s] revocation failed: %s", cfg.id, e)
        self.forget_tokens(cfg.id)

    def forget_tokens(self, server_id: str) -> None:
        self._tokens.pop(server_id, None)
        try:
            self._store.delete(server_id)
        except (OSError, ValueError):
            pass

    def forget(self, server_id: str) -> None:
        """Drop everything held for a server that was edited or deleted."""
        self._meta.pop(server_id, None)
        self._tokens.pop(server_id, None)
        # The token FILE stays: editing the URL or the limits must not log the
        # user out. delete_config calls forget_tokens explicitly.

    def _save(self, server_id: str, result: dict, fallback_scopes) -> None:
        previous = self.tokens(server_id) or {}
        expires_in = result.get("expires_in")
        try:
            expires_at = int(time.time()) + int(expires_in) if expires_in else 0
        except (TypeError, ValueError):
            expires_at = 0
        token = {
            "access_token": str(result.get("access_token") or ""),
            "token_type": str(result.get("token_type") or "Bearer"),
            "expires_at": expires_at,
            # Providers rotate refresh tokens; one that does not send a new one
            # means "keep using the old one" (Google does this).
            "refresh_token": str(result.get("refresh_token") or previous.get("refresh_token") or ""),
            "scopes": str(result.get("scope") or "").split() or previous.get("scopes")
                      or list(fallback_scopes or []),
        }
        if not token["access_token"]:
            raise McpError("the token endpoint returned no access token")
        self._store.save(server_id, token)
        self._tokens[server_id] = token

    # ------------------------------------------------------------------
    # discovery
    # ------------------------------------------------------------------

    async def discover(self, cfg) -> dict:
        """The authorization server metadata, or the configured endpoints.

        A preset that already carries both endpoints skips the network: Google
        publishes no discovery document for its MCP servers.
        """
        fingerprint = (cfg.url, cfg.oauth.authorization_endpoint, cfg.oauth.token_endpoint)
        cached = self._meta.get(cfg.id)
        if cached and cached[0] == fingerprint:
            return cached[1]
        if cfg.oauth.authorization_endpoint and cfg.oauth.token_endpoint:
            meta = {
                "authorization_endpoint": cfg.oauth.authorization_endpoint,
                "token_endpoint": cfg.oauth.token_endpoint,
                "revocation_endpoint": cfg.oauth.revocation_endpoint,
                "scopes_supported": list(cfg.oauth.scopes or []),
                "token_endpoint_auth_methods_supported": [],
            }
        else:
            meta = await self._discover(cfg)
        self._meta[cfg.id] = (fingerprint, meta)
        return meta

    async def _discover(self, cfg) -> dict:
        async with httpx.AsyncClient(timeout=_DISCOVERY_TIMEOUT, follow_redirects=True) as http:
            challenge = await self._probe(http, cfg)
            resource = await self._resource_metadata(http, cfg, challenge)
            servers = resource.get("authorization_servers") or []
            if not servers or not isinstance(servers[0], str):
                raise McpError(
                    "the server did not advertise an authorization server; "
                    "fill in the OAuth endpoints under Advanced")
            issuer = servers[0].rstrip("/")
            _require_https(issuer, "authorization server")
            meta = await self._server_metadata(http, issuer)
        meta.setdefault("issuer", issuer)
        return meta

    @staticmethod
    async def _probe(http: httpx.AsyncClient, cfg) -> str:
        """The unauthenticated initialize: it is what makes the server answer
        401 with the pointer to its resource metadata."""
        payload = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                       "clientInfo": dict(CLIENT_INFO)},
        }
        try:
            resp = await http.post(cfg.url, json=payload, headers=_JSON_HEADERS)
        except httpx.HTTPError as e:
            raise McpError(f"cannot reach {cfg.url}: {e}") from e
        if resp.status_code == 200:
            raise McpError("this server needs no authorization")
        if resp.status_code != 401:
            raise McpError(f"the server answered HTTP {resp.status_code}, not 401")
        return resp.headers.get("www-authenticate", "")

    @staticmethod
    async def _resource_metadata(http: httpx.AsyncClient, cfg, challenge: str) -> dict:
        parts = urlsplit(cfg.url)
        origin = f"{parts.scheme}://{parts.netloc}"
        path = parts.path.rstrip("/")
        candidates = []
        match = re.search(r'resource_metadata="?([^",\s]+)', challenge or "")
        if match:
            candidates.append(match.group(1))
        # RFC 9728: the well-known segment goes BEFORE the path (the reverse of
        # the RFC 8414 rule below), and both spellings are in the wild.
        candidates.append(f"{origin}/.well-known/oauth-protected-resource{path}")
        candidates.append(f"{origin}/.well-known/oauth-protected-resource")
        for url in candidates:
            data, _ = await _get_json(http, url)
            if data and data.get("authorization_servers"):
                return data
        raise McpError(
            "the server did not publish its protected-resource metadata; "
            "fill in the OAuth endpoints under Advanced")

    @staticmethod
    async def _server_metadata(http: httpx.AsyncClient, issuer: str) -> dict:
        parts = urlsplit(issuer)
        path = parts.path.rstrip("/")
        base = f"{parts.scheme}://{parts.netloc}"
        candidates = []
        if path:
            candidates.append(f"{base}/.well-known/oauth-authorization-server{path}")
            candidates.append(f"{base}/.well-known/openid-configuration{path}")
        candidates.append(f"{base}/.well-known/oauth-authorization-server")
        candidates.append(f"{issuer}/.well-known/openid-configuration")
        for url in candidates:
            data, _ = await _get_json(http, url)
            if data and data.get("authorization_endpoint") and data.get("token_endpoint"):
                for key in ("authorization_endpoint", "token_endpoint",
                            "registration_endpoint", "revocation_endpoint"):
                    _require_https(str(data.get(key) or ""), key)
                return data
        raise McpError(
            "the authorization server did not publish its metadata; "
            "fill in the OAuth endpoints under Advanced")

    # ------------------------------------------------------------------
    # authorization-code flow
    # ------------------------------------------------------------------

    async def register(self, cfg, meta: dict, redirect_uri: str) -> dict:
        """Dynamic client registration (RFC 7591). Empty dict if unsupported."""
        endpoint = (meta.get("registration_endpoint") or "").strip()
        if not endpoint:
            return {}
        body = {
            "client_name": "MyAgent",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
        scopes = self._scopes(cfg, meta)
        if scopes:
            body["scope"] = " ".join(scopes)
        async with httpx.AsyncClient(timeout=_DISCOVERY_TIMEOUT, follow_redirects=True) as http:
            try:
                resp = await http.post(endpoint, json=body, headers=_JSON_HEADERS)
            except httpx.HTTPError as e:
                raise McpError(f"client registration failed: {e}") from e
            if resp.status_code not in (200, 201) or not resp.content.strip():
                raise McpError(f"client registration failed: HTTP {resp.status_code}")
            try:
                data = resp.json()
            except ValueError as e:
                raise McpError(f"client registration returned no JSON: {e}") from e
        if not isinstance(data, dict) or not data.get("client_id"):
            raise McpError("client registration returned no client_id")
        return data

    def authorize(self, cfg, meta: dict, redirect_uri: str) -> dict:
        """The URL to open in a browser, plus the secrets the callback needs."""
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        state = secrets.token_urlsafe(32)
        endpoint = (meta.get("authorization_endpoint") or cfg.oauth.authorization_endpoint).strip()
        _require_https(endpoint, "authorization endpoint")
        params = {
            "response_type": "code",
            "client_id": cfg.oauth.client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            # RFC 8707: the token is for THIS endpoint, never a token that
            # happens to work elsewhere.
            "resource": cfg.url.rstrip("/"),
        }
        scopes = self._scopes(cfg, meta)
        if scopes:
            params["scope"] = " ".join(scopes)
        params.update({str(k): str(v) for k, v in (cfg.oauth.authorize_params or {}).items()})
        separator = "&" if "?" in endpoint else "?"
        return {
            "authorize_url": endpoint + separator + urlencode(params),
            "state": state,
            "verifier": verifier,
            "redirect_uri": redirect_uri,
        }

    async def _token_request(self, cfg, meta: dict, form: dict) -> dict:
        endpoint = (meta.get("token_endpoint") or cfg.oauth.token_endpoint).strip()
        if not endpoint:
            raise McpError("no token endpoint")
        _require_https(endpoint, "token endpoint")
        form = dict(form)
        form["client_id"] = cfg.oauth.client_id
        auth = None
        secret = (cfg.oauth.client_secret or "").strip()
        method = (cfg.oauth.token_auth_method or "").strip().lower()
        if method == "client_secret_basic":
            if secret:
                auth = (cfg.oauth.client_id, secret)
        elif secret:
            # Google and most servers take the secret in the body.
            form["client_secret"] = secret
        async with httpx.AsyncClient(timeout=_DISCOVERY_TIMEOUT, follow_redirects=True) as http:
            try:
                resp = await http.post(
                    endpoint, data=form, auth=auth,
                    headers={"accept": "application/json",
                             "content-type": "application/x-www-form-urlencoded"})
            except httpx.HTTPError as e:
                raise McpError(f"token request failed: {e}") from e
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
            # Never echo the body whole: it is third-party text that would land
            # in last_error and in the UI.
            error = str(data.get("error") or "")[:80]
            description = str(data.get("error_description") or "")[:160]
            detail = ": ".join(part for part in (error, description) if part)
            raise McpError(f"token endpoint answered HTTP {resp.status_code}"
                           + (f" ({detail})" if detail else ""))
        return data

    @staticmethod
    def _scopes(cfg, meta: dict) -> list[str]:
        return [str(s) for s in (cfg.oauth.scopes or meta.get("scopes_supported") or [])]


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def _require_https(url: str, what: str) -> None:
    """OAuth 2.1: every endpoint over HTTPS, except loopback (a local AS)."""
    if not url:
        return
    parts = urlsplit(url)
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and (parts.hostname or "").lower() in _LOOPBACK:
        return
    raise McpError(f"the {what} must be https: {parts.scheme or 'no scheme'}")


async def _get_json(http: httpx.AsyncClient, url: str) -> tuple[dict | None, str]:
    try:
        resp = await http.get(url, headers={"accept": "application/json"})
    except httpx.HTTPError as e:
        return None, str(e)
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return None, "not JSON"
    return (data if isinstance(data, dict) else None), ""
