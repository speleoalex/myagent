"""The MCP servers shipped with the app: one folder per preset, read in place.

A preset is DATA, never code: the address (or the command) of the server, the
OAuth endpoints and scopes it needs, the steps to activate it at the provider,
and an icon. The UI turns it into a prefilled form; nothing is created and
nothing is downloaded until the user saves. That is also why the catalogue
never asks the network: it is part of the app, and updating it is updating the
app.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from app.config import DEFAULT_MCP_PRESETS_DIR
from app.models import valid_mcp_id

log = logging.getLogger(__name__)

_ICONS = ("icon.svg", "icon.png", "icon.webp")


def load() -> list[dict]:
    """Every valid preset, in folder order. A broken one is skipped and logged."""
    try:
        folders = sorted(p for p in DEFAULT_MCP_PRESETS_DIR.iterdir() if p.is_dir())
    except OSError:
        return []
    presets = []
    for folder in folders:
        preset = _read(folder)
        if preset is not None:
            presets.append(preset)
    return presets


def _read(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / "preset.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("MCP preset '%s' skipped: %s", folder.name, e)
        return None
    if not isinstance(data, dict):
        return None
    # The folder name IS the id: one rule for the two, and it keeps the icon
    # path inside the folder.
    if data.get("id") != folder.name or not valid_mcp_id(folder.name):
        log.warning("MCP preset '%s' skipped: its id does not match the folder", folder.name)
        return None
    if not isinstance(data.get("name"), (str, dict)):
        log.warning("MCP preset '%s' skipped: no name", folder.name)
        return None
    if not isinstance(data.get("url") or data.get("command"), str):
        log.warning("MCP preset '%s' skipped: no url or command", folder.name)
        return None
    return data


def icon(preset_id: str) -> Path | None:
    """The preset's icon, if it has one. `valid_mcp_id` is what keeps the path
    inside the preset's own folder."""
    if not valid_mcp_id(preset_id):
        return None
    folder = DEFAULT_MCP_PRESETS_DIR / preset_id
    if not folder.is_dir():
        return None
    for name in _ICONS:
        path = folder / name
        if path.is_file():
            return path
    return None
