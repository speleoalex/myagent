"""manage_addons and manage_mcp: the manager agent sets up what network_scan
found (the second half of the init recipe).

Both are marked ``restore_point`` in their tool.json, which is what bounds
them: a restore point is taken before an agent's first call, a turn from a
messaging channel cannot run them, and a web chat cannot lend them.

What they leave out, on purpose:
- manage_addons installs from the catalog only. An agent can be steered by
  text it read (a device's web page, a mail), and the catalog is the list of
  packages someone chose to trust; any other repository stays a choice made in
  Tools → Add-ons, where the page asks twice.
- manage_mcp never takes nor shows a secret: tokens, passwords and env values
  are entered in Settings → MCP servers, so they stay out of the conversation
  and of the debug log. For the same reason it refuses to move a server that
  holds one to another address: that would send the secret there.
"""
from __future__ import annotations

import asyncio
import re

from pydantic import ValidationError

from app import addons, plugin_installer
from app.mcp.manager import same_target
from app.models import McpServer
from app.plugin_installer import JOB, InstallError
from app.tools import tool_config

# Downloading, extracting and pip: well past a tool's usual budget, and the
# install goes on in the background if the turn stops waiting.
INSTALL_WAIT = 600

NOT_EXPOSED = ("ERROR: this server is reachable from the network without an API key: "
               "the user must set one (Settings → API key) before add-ons are installed")


def _english(value) -> str:
    """A catalog text: a string, or {"en": ..., "it": ...}."""
    if isinstance(value, dict):
        return str(value.get("en") or next(iter(value.values()), ""))
    return str(value or "")


def _addon_list() -> str:
    entries = addons.catalog()["entries"]
    listed = {e["id"] for e in entries}
    lines = []
    for e in entries:
        if not e["installed"]:
            state = "not installed"
        else:
            state = f"installed {e['installed_version']}"
            state += ", update available" if e["update_available"] else ""
        lines.append(f"{e['id']} {e['version']} — {_english(e['description'])} ({state})")
    lines += [f"{a['id']} {a['version']} — installed, not from the catalog"
              for a in addons.installed() if a["id"] not in listed]
    return "\n".join([f"OK: {len(entries)} add-ons in the catalog"] + lines)


def _installed_report(addon_id: str, registry) -> str:
    entry = next((a for a in addons.installed() if a["id"] == addon_id), None)
    if entry is None:
        return f"ERROR: '{addon_id}' was installed but brought nothing"
    lines = [f"OK: installed {addon_id} {entry['version']}: "
             f"tools {', '.join(entry['tools']) or 'none'}; "
             f"skills {', '.join(entry['skills']) or 'none'}"]
    for tool_id in entry["tools"]:
        meta = registry.get_definition(tool_id) if registry else None
        if not meta:
            continue
        filled = tool_config.values(tool_id, meta)
        empty = [f["key"] for f in tool_config.fields(meta) if not filled.get(f["key"])]
        if empty:
            lines.append(f"Settings not filled in (Tools page): {tool_id}: {', '.join(empty)}")
    return "\n".join(lines)


async def _addon_install(addon_id: str, registry) -> str:
    if not addon_id:
        return "ERROR: id is required: an add-on of the catalog (action list)"
    if plugin_installer.exposed_without_key():
        return NOT_EXPOSED
    try:
        entry = await asyncio.to_thread(plugin_installer.find_entry, addons.KIND, addon_id)
    except InstallError:
        return f"ERROR: '{addon_id}' is not in the catalog (action list)"
    loop = asyncio.get_running_loop()

    def done() -> None:
        # The registry's caches belong to the event loop.
        if registry is not None:
            loop.call_soon_threadsafe(registry.mark_dirty)

    try:
        addons.start_install(entry, entry["id"], entry["id"], done)
    except InstallError as e:
        return f"ERROR: {e}"
    deadline = loop.time() + INSTALL_WAIT
    while JOB.state == "running":
        if loop.time() > deadline:
            return (f"ERROR: the install of '{addon_id}' is still running after "
                    f"{INSTALL_WAIT} s; Tools → Add-ons shows how it ends")
        await asyncio.sleep(0.5)
    if JOB.state != "done":
        return f"ERROR: {JOB.error}"
    await asyncio.sleep(0)      # let mark_dirty run before the registry is read
    return _installed_report(addon_id, registry)


async def manage_addons_handler(action: str = "", id: str = "", _registry=None) -> str:
    if action == "list":
        return await asyncio.to_thread(_addon_list)
    if action == "install":
        return await _addon_install(str(id or "").strip(), _registry)
    return "ERROR: action must be list or install"


# --------------------------------------------------------------------------- #
# MCP servers
# --------------------------------------------------------------------------- #

_USERINFO = re.compile(r"(://)[^/@\s]+@")


def _hide(text: str) -> str:
    """A password typed into a URL (postgres://user:pw@host) is a secret too."""
    return _USERINFO.sub(r"\1***@", text)


def _secret_names(data: dict) -> list[str]:
    names = ["bearer"] if data.get("bearer") else []
    names += [f"env {k}" for k in data.get("env") or {}]
    names += [f"header {k}" for k in data.get("headers") or {}]
    return names


def _target(data: dict) -> str:
    if (data.get("transport") or "stdio") == "http":
        return f"http {_hide(str(data.get('url') or ''))}"
    words = [str(data.get("command") or "")] + [str(a) for a in data.get("args") or []]
    return "stdio " + _hide(" ".join(words))


def _mcp_list(manager) -> str:
    lines = []
    for data in manager.raw_all():
        sid = str(data.get("id") or "")
        status = manager.status(sid)
        line = f"{sid} ({_target(data)}) — {status['state']}"
        if status["state"] in ("ready", "idle") and status["tool_count"]:
            line += f", {status['tool_count']} tools"
        if status["last_error"]:
            line += f": {_hide(status['last_error'])}"
        lines.append(f"{line}; secrets: {', '.join(_secret_names(data)) or 'none'}")
    return "\n".join([f"OK: {len(lines)} MCP servers"] + lines)


def _test_line(result: dict) -> str:
    if not result.get("ok"):
        return f"Test: ERROR: {_hide(str(result.get('error') or 'no answer'))}"
    names = [t["remote_name"] for t in result.get("tools") or []]
    return f"Test: OK, {len(names)} tools: {', '.join(names) or 'none'}"


async def _mcp_save(manager, server_id: str, given: dict) -> str:
    existing = manager.raw_get(server_id)
    data = {**(existing or {"id": server_id}), **given, "id": server_id}
    if not existing and "transport" not in given:
        data["transport"] = "http" if data.get("url") else "stdio"
    try:
        cfg = McpServer(**data)
    except ValidationError as e:
        errors = e.errors()
        return f"ERROR: {errors[0].get('msg') if errors else e}"
    if existing and _secret_names(existing) and not same_target(cfg, existing):
        return (f"ERROR: '{server_id}' holds a secret: its address changes only from "
                "Settings → MCP servers")
    await manager.apply_config(cfg)
    lines = [f"OK: saved {server_id} ({_target(cfg.model_dump())})"
             f"{'' if cfg.enabled else ', disabled'}"]
    if cfg.enabled:
        lines.append(_test_line(await manager.test(cfg)))
    return "\n".join(lines)


async def manage_mcp_handler(action: str = "", id: str = "", name: str = "",
                             transport: str = "", url: str = "", command: str = "",
                             args=None, enabled=None, _mcp=None) -> str:
    if _mcp is None:
        return "ERROR: MCP support is not initialized"
    if action == "list":
        return _mcp_list(_mcp)
    server_id = str(id or "").strip()
    if not server_id:
        return "ERROR: id is required"
    if action == "save":
        given = {k: v for k, v in (("name", name), ("transport", transport),
                                   ("url", url), ("command", command)) if v}
        if args is not None:
            given["args"] = [str(a) for a in args] if isinstance(args, list) else str(args).split()
        if enabled is not None:
            given["enabled"] = enabled in (True, "true", "True", 1)
        return await _mcp_save(_mcp, server_id, given)
    stored = _mcp.raw_get(server_id)
    if stored is None:
        return f"ERROR: no MCP server '{server_id}' (action list)"
    if action == "test":
        try:
            cfg = McpServer(**stored)
        except ValidationError as e:
            return f"ERROR: the stored settings are not valid: {e.errors()[0].get('msg')}"
        return _test_line(await _mcp.test(cfg))[len("Test: "):]
    if action == "delete":
        await _mcp.delete_config(server_id)
        return f"OK: deleted {server_id}"
    return "ERROR: action must be list, save, test or delete"
