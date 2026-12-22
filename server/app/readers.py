"""The readers seen from the server: which ones there are, which extensions
each one reads, and removing one of the user's.

The readers themselves are run only by the ``file_read`` tool, in its own process
(``server/readers/readerkit.py``): a user reader is code, and the server never
imports it. From the kit the server uses only the discovery, which reads the
``reader.json`` files, so the page and the tool cannot disagree on which
reader owns an extension.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

from app import config
from app.ids import is_valid_id
from app.plugin_installer import PROVENANCE_FILE, read_json, staging

_loaded: ModuleType | None = None


def _kit() -> ModuleType:
    """``readerkit``, loaded from the bundled readers' folder once."""
    global _loaded
    if _loaded is None:
        path = config.DEFAULT_READERS_DIR / "readerkit.py"
        spec = importlib.util.spec_from_file_location("myagent_readerkit", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _loaded = module
    return _loaded


def is_reader_folder(folder: Path) -> bool:
    """A folder the kit would load: a valid name, ``reader.json`` and
    ``reader.py``."""
    return (is_valid_id(folder.name) and folder.is_dir()
            and bool(read_json(folder / "reader.json"))
            and (folder / "reader.py").is_file())


def inventory() -> list[dict]:
    """Every reader, the user's first: what it says of itself, the
    extensions it reads, and those it lists but another reader reads (a
    user reader wins over a bundled one)."""
    table = _kit().readers(config.READERS_DIR)
    owner = _kit().claims(table)
    found = []
    for name, entry in table.items():
        manifest = entry["manifest"]
        claimed = [str(ext).lower() for ext in manifest.get("extensions") or []]
        folder = entry["folder"]
        found.append({
            "id": name,
            "name": str(manifest.get("name") or name),
            "description": str(manifest.get("description") or ""),
            "programs": [str(p) for p in manifest.get("programs") or []],
            "extensions": [ext for ext in claimed if owner.get(ext) == name],
            "taken": {ext: owner[ext] for ext in claimed
                      if owner.get(ext) not in (None, name)},
            "layer": entry["layer"],
            "overrides": entry["overrides"],
            "addon": str(read_json(folder / PROVENANCE_FILE).get("addon") or ""),
        })
    found.sort(key=lambda r: (r["layer"] != "user", r["id"]))
    return found


def user_folder(name: str) -> Path | None:
    folder = config.READERS_DIR / name
    return folder if is_valid_id(name) and is_reader_folder(folder) else None


def remove(folder: Path) -> None:
    """Delete a user reader and the copy its last install kept. A bundled
    reader it replaced is back at the next read."""
    shutil.rmtree(staging(folder.parent, folder.name, "prev"), ignore_errors=True)
    shutil.rmtree(folder)
