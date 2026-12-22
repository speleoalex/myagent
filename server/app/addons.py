"""Add-ons: tools, skills and readers kept outside the app, installed from the catalog.

An add-on is a directory (in this repository, one folder of ``contrib/``) with
an ``addon.json`` — ``id``, ``name``, ``description``, ``version`` — and what
it brings::

    tools/<tool_id>/     a tool folder, as docs/TOOLS.md describes it
    skills/<skill_id>/   a skill folder (SKILL.md)
    readers/<name>/      a reader of the ``file_read`` tool (reader.json, reader.py)

Whatever else the directory holds (a README, a helper to run by hand) is not
installed. Each folder is copied into the USER layer by
``plugin_installer.place`` — same sources, same swap, same rollback copy as a
plugin — so an installed tool is managed like one the user wrote: settings,
grants, edits. A tool id the app already ships becomes its override.

Nothing else records an add-on: what is installed is read back from the
``.installed.json`` of those folders, so deleting one from the Tools page
needs no bookkeeping here.

The layers are read from disk, never through the server's ToolRegistry: an
install runs in the installer's thread (or from the command line), and the
registry's caches belong to the event loop. The server calls ``mark_dirty``
itself once a change is made.
"""
from __future__ import annotations

import logging
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Callable, Iterator

from app import config, plugin_installer, readers, skills
from app.ids import check_id, is_valid_id
from app.plugin_installer import PROVENANCE_FILE, InstallError, Log, read_json, staging
from app.tools import tool_config
from app.tools.registry import layer_folders, remove_tool_folder

log = logging.getLogger("myagent.addons")

KIND = "addon"
MANIFEST = "addon.json"


def _folders() -> Iterator[tuple[str, Path, dict]]:
    """Every user-layer folder an add-on installed: its kind ("tools",
    "skills" or "readers"), where it is, and its provenance."""
    found = [("tools", folder) for folder, _ in layer_folders(config.TOOLS_DIR).values()]
    if config.SKILLS_DIR.is_dir():
        found += [("skills", folder) for folder in sorted(config.SKILLS_DIR.iterdir())
                  if folder.is_dir() and skills.is_skill_id(folder.name)]
    if config.READERS_DIR.is_dir():
        found += [("readers", folder) for folder in sorted(config.READERS_DIR.iterdir())
                  if readers.is_reader_folder(folder)]
    for kind, folder in found:
        source = read_json(folder / PROVENANCE_FILE)
        if source.get("addon"):
            yield kind, folder, source


def _owned(addon_id: str) -> list[tuple[str, Path]]:
    return [(kind, folder) for kind, folder, source in _folders()
            if source["addon"] == addon_id]


def addon_of(folder: Path) -> str:
    """The add-on that installed ``folder``, or ''."""
    return str(read_json(folder / PROVENANCE_FILE).get("addon") or "")


def installed() -> list[dict]:
    """The add-ons present, each with the tools, skills and readers it
    installed."""
    found: dict[str, dict] = {}
    for kind, folder, source in _folders():
        entry = found.setdefault(source["addon"], {
            "id": source["addon"], "name": source.get("name") or source["addon"],
            "version": str(source.get("version") or ""), "source": source,
            "tools": [], "skills": [], "readers": [], "can_rollback": False})
        entry[kind].append(folder.name)
        entry["can_rollback"] |= staging(folder.parent, folder.name, "prev").is_dir()
    return sorted(found.values(), key=lambda entry: entry["id"])


def catalog() -> dict:
    return plugin_installer.marked_catalog(
        KIND, {entry["id"]: entry["version"] for entry in installed()})


def _tool_dest(tool_id: str) -> Path:
    """The user folder of ``tool_id``, or where it belongs when there is none
    yet: a native tool keeps its group layout, anything else is flat."""
    user = layer_folders(config.TOOLS_DIR).get(tool_id)
    if user:
        return user[0]
    _, category = layer_folders(config.DEFAULT_TOOLS_DIR).get(tool_id, (None, None))
    return config.TOOLS_DIR / category / tool_id if category else config.TOOLS_DIR / tool_id


def _parts(tree: Path) -> list[tuple[Path, Path]]:
    """What the add-on brings, as (folder in the package, where it goes)."""
    def subfolders(name: str) -> list[Path]:
        root = tree / name
        return sorted(e for e in root.iterdir() if e.is_dir()) if root.is_dir() else []

    parts = []
    for folder in subfolders("tools"):
        if not is_valid_id(folder.name) or not read_json(folder / "tool.json"):
            raise InstallError(f"tools/{folder.name} is not a tool folder")
        parts.append((folder, _tool_dest(folder.name)))
    for folder in subfolders("skills"):
        if not skills.is_skill_id(folder.name) or not (folder / skills.SKILL_FILE).is_file():
            raise InstallError(f"skills/{folder.name} is not a skill folder")
        parts.append((folder, config.SKILLS_DIR / folder.name))
    for folder in subfolders("readers"):
        if not readers.is_reader_folder(folder):
            raise InstallError(f"readers/{folder.name} is not a reader folder")
        parts.append((folder, config.READERS_DIR / folder.name))
    if not parts:
        raise InstallError("the add-on has no tools/, skills/ or readers/ folder to install")
    return parts


def _remove(kind: str, folder: Path) -> None:
    if kind == "readers":
        readers.remove(folder)
        return
    shutil.rmtree(staging(folder.parent, folder.name, "prev"), ignore_errors=True)
    if kind == "skills":
        shutil.rmtree(folder)
        return
    remove_tool_folder(folder, config.TOOLS_DIR)
    # As deleting the tool does: its settings may be credentials. An override
    # leaves the native tool behind, and the settings are that tool's.
    if folder.name not in layer_folders(config.DEFAULT_TOOLS_DIR):
        tool_config.drop(folder.name)


def install(source: dict, *, expect_id: str = "", say: Log = log.info) -> dict:
    """Install the add-on ``source`` describes (``{"repo","ref","subdir"}`` or
    ``{"path"}``). Everything is checked before the first folder is written;
    a folder of an earlier version that this one no longer brings is removed.
    """
    with tempfile.TemporaryDirectory(prefix="myagent-addon-") as tmp:
        tree, provenance = plugin_installer.fetch(source, Path(tmp), say)
        manifest = read_json(tree / MANIFEST)
        if not manifest:
            raise InstallError(f"the package has no valid {MANIFEST}")
        try:
            addon_id = check_id(str(manifest.get("id") or ""))
        except ValueError as e:
            raise InstallError(f"{MANIFEST}: 'id' {e}") from e
        if expect_id and addon_id != expect_id:
            raise InstallError(
                f"expected '{expect_id}' but the package declares '{addon_id}'")
        parts = _parts(tree)
        for _, dest in parts:
            owner = addon_of(dest)
            if owner and owner != addon_id:
                raise InstallError(f"'{dest.name}' belongs to the add-on '{owner}'")
            if dest.exists() and not owner:
                say(f"'{dest.name}' exists already: replaced, and kept as the "
                    "previous version")
        kept = {dest for _, dest in parts}
        stale = [(kind, folder) for kind, folder in _owned(addon_id)
                 if folder not in kept]
        provenance = {**provenance, "addon": addon_id,
                      "name": manifest.get("name") or addon_id,
                      "version": str(manifest.get("version") or "")}
        for folder, dest in parts:
            plugin_installer.place(folder, dest, provenance, say)
        for kind, folder in stale:
            say(f"Removing '{folder.name}': no longer part of '{addon_id}'")
            _remove(kind, folder)
    say(f"Installed '{addon_id}'.")
    return {"id": addon_id}


def start_install(source: dict, expect_id: str, target: str,
                  done: Callable[[], object]) -> None:
    """Run ``install`` as the one background job (plugin_installer.JOB);
    ``done`` runs after it, whatever the outcome. Raises InstallError when
    another install is under way."""
    def work(say: Log) -> None:
        try:
            install(source, expect_id=expect_id, say=say)
        finally:
            done()

    plugin_installer.JOB.start(target, work)


def uninstall(addon_id: str) -> None:
    """Remove every folder the add-on installed. A tool it had replaced is not
    put back: that is what rollback is for."""
    owned = _owned(addon_id)
    if not owned:
        raise InstallError(f"'{addon_id}' is not installed")
    for kind, folder in owned:
        _remove(kind, folder)


def rollback(addon_id: str) -> None:
    """Swap each folder of the add-on with the one its last install replaced."""
    swapped = 0
    for _, folder in _owned(addon_id):
        if staging(folder.parent, folder.name, "prev").is_dir():
            plugin_installer.rollback(folder.parent, folder.name)
            swapped += 1
    if not swapped:
        raise InstallError(f"no previous version of '{addon_id}' is kept")


def main(argv: list[str] | None = None) -> int:
    """The same install from a terminal: the way in for an add-on that is not
    on GitHub (``--path``). Run it with the server's Python, like the plugin
    installer; the running server sees the new folders at its next scan."""
    return plugin_installer.run_cli(
        "python -m app.addons",
        "Install a MyAgent add-on (tools, skills, readers) from a local directory or GitHub.",
        lambda source: install(source, say=print), argv)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main())
