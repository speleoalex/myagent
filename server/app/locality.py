"""Whether a model or an MCP server runs on the user's own machines or in a
third party's cloud: the badge the Models and MCP lists show, so a user sees
at a glance which ones send the conversation off their network.

Decided from the configuration alone, with no DNS lookup: the lists are drawn
on every visit and a lookup can hang for seconds. The cost is that a machine
of the user's own reached by a public name (a home server behind a domain)
counts as cloud; reached by address, by a single-label name or by a .local /
.lan name it counts as local, ZeroTier and Tailscale addresses included.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from app.engine.model_probe import is_ollama_cloud

# Suffixes that only resolve inside a private network (RFC 6762, RFC 8375, and
# the ones routers hand out by habit).
_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localdomain")

# Providers that only exist as a third party's service: no base_url changes it.
_CLOUD_PROVIDERS = ("anthropic", "claude_code")


def is_local_url(url: str) -> bool:
    host = (urlsplit(url if "//" in url else "//" + url).hostname or "").rstrip(".").lower()
    if not host:
        return False
    try:
        # Loopback, private ranges, link-local and CGNAT (Tailscale) are all
        # "not global"; a public address is somebody's server.
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    return "." not in host or host.endswith(_LOCAL_SUFFIXES)


def model_in_cloud(model: dict) -> bool:
    provider = model.get("provider") or ""
    if provider in _CLOUD_PROVIDERS:
        return True
    # Ollama on localhost still runs a ':cloud' model on ollama.com.
    if provider == "ollama" and is_ollama_cloud(model.get("model")):
        return True
    return not is_local_url(model.get("base_url") or "")


def mcp_in_cloud(server: dict) -> bool:
    # A stdio server is a process on this machine; what it calls in turn is
    # its own business and not visible from here.
    if (server.get("transport") or "stdio") != "http":
        return False
    return not is_local_url(server.get("url") or "")
