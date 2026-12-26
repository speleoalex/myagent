from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import json
import logging
import os
import re
import shutil
import signal
import time
from pathlib import Path, PurePosixPath
from typing import Callable

from app.tools import resources, sandbox, tool_config

log = logging.getLogger(__name__)


def _kill_group(proc, communication: asyncio.Future) -> None:
    """End a call left early. The whole group dies, not only `run`: a child
    left alive keeps working after the user stopped, and holds the pipes open.
    For that reason nothing is awaited after the kill (asyncio reaps the
    process): a child that left the group would hold the turn."""
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    communication.cancel()


async def _finish_call(tool_id: str, proc, communication: asyncio.Future,
                       max_output: int) -> str:
    """The rest of a call gone to the background (app.engine.jobs): its output
    when it ends."""
    stdout, stderr = await communication
    return _tool_output(tool_id, proc.returncode, stdout, stderr, max_output)


#: Why a call ended on a signal, for the few that actually happen. A negative
#: return code is never a fault of the command: `-15` is the service being
#: restarted mid-call, and without this line the model (and the user) read it
#: as the tool breaking.
_SIGNAL_MEANINGS = {
    signal.SIGTERM: "the server was shutting down or restarting",
    signal.SIGKILL: "killed from outside, out of memory for instance",
    signal.SIGINT: "interrupted",
}


def _signal_note(tool_id: str, returncode: int) -> str:
    """How to say a call that a signal ended, in one line."""
    number = -returncode
    try:
        name = signal.Signals(number).name
    except ValueError:
        name = f"signal {number}"
    reason = _SIGNAL_MEANINGS.get(number, "killed")
    return (f"ERROR: Tool '{tool_id}' was interrupted by {name} ({reason}); "
            f"its work may be incomplete")


def _tool_output(tool_id: str, returncode: int, stdout: bytes, stderr: bytes,
                 max_output: int) -> str:
    """What an external tool returns to the model, from what it printed."""
    result = stdout.decode(errors="replace")
    if returncode < 0:
        # A signal ended it, so there is usually nothing on either pipe, and
        # the bare code says nothing (see _SIGNAL_MEANINGS).
        err = stderr.decode(errors="replace").strip()
        note = _signal_note(tool_id, returncode)
        result = f"{note}\n{err}\n{result}".strip()
    elif returncode != 0:
        err = stderr.decode(errors="replace").strip()
        if err:
            result = f"ERROR (exit {returncode}): {err}\n{result}".strip()
        elif not result.strip():
            result = f"ERROR: Tool '{tool_id}' exited with code {returncode}"
    # Truncate the prose, never the resource markers: a tool that prints
    # its report first and the [[resource:...]] line last must still
    # deliver its file to the chat.
    if len(result) > max_output:
        result = resources.truncate_keep_markers(result, max_output)
    return result.strip()


# (tool id, ignored folder) pairs already reported by _walk_layer. Module-level
# so the staticmethod stays state-free; a NEW collision still gets its line.
_DUP_WARNED: set[tuple[str, str]] = set()

# Shebang interpreter -> label shown as the tool's language badge. An
# interpreter that is not listed falls back to its own name, so an exotic
# shebang still gets a badge instead of a hole.
_LANGUAGE_LABELS = {
    "python": "Python", "python2": "Python", "python3": "Python",
    "sh": "Shell", "dash": "Shell", "bash": "Bash", "zsh": "Zsh", "fish": "Fish",
    "node": "Node.js", "nodejs": "Node.js", "deno": "Deno", "bun": "Bun",
    "ruby": "Ruby", "perl": "Perl", "php": "PHP", "lua": "Lua", "rscript": "R",
}

# Extension -> label, used only to see through a shell launcher (below).
_LANGUAGE_BY_EXT = {
    ".py": "Python", ".js": "Node.js", ".mjs": "Node.js", ".cjs": "Node.js",
    ".ts": "TypeScript", ".rb": "Ruby", ".pl": "Perl", ".php": "PHP",
    ".lua": "Lua", ".sh": "Shell",
}

_SHELL_LABELS = {"Shell", "Bash", "Zsh", "Fish"}


def _detect_language(run_path: Path) -> str | None:
    """The language a tool is written in, read from its ``run`` shebang.

    A tool that needs packages from the app venv is a small shell launcher that
    execs the real script (the pattern documented in docs/TOOLS.md, e.g.
    ``local_search``), so for a shell shebang the exec'd file decides: reporting
    "Shell" for what is plainly a Python tool would be true and useless.
    """
    try:
        with open(run_path, errors="replace") as f:
            head = f.read(2048)
    except OSError:
        return None
    first, _, body = head.partition("\n")
    if not first.startswith("#!"):
        return None
    parts = first[2:].strip().split()
    if not parts:
        return None
    interp = PurePosixPath(parts[0]).name
    if interp == "env":
        # #!/usr/bin/env python3   /   #!/usr/bin/env -S python3 -u
        rest = [p for p in parts[1:] if not p.startswith("-") and "=" not in p]
        if not rest:
            return None
        interp = PurePosixPath(rest[0]).name

    key = interp.lower()
    label = _LANGUAGE_LABELS.get(key)
    if label is None:  # python3.12 -> python, else keep the raw name
        label = _LANGUAGE_LABELS.get(key.rstrip("0123456789."), interp)

    if label in _SHELL_LABELS:
        # Only exec lines: a mention in a comment must not decide the language.
        for line in body.splitlines():
            if not line.strip().startswith("exec "):
                continue
            for ext in re.findall(r"\.[A-Za-z0-9]+", line):
                if ext.lower() in _LANGUAGE_BY_EXT:
                    return _LANGUAGE_BY_EXT[ext.lower()]
    return label


def layer_folders(root: Path | None) -> dict[str, tuple[Path, str | None]]:
    """The tools of one layer, ``id -> (folder, category)``, read from disk
    with no registry: for code that runs outside the server's event loop (the
    add-on installer's thread, its command line)."""
    return ToolRegistry._walk_layer(root)[0]


def remove_tool_folder(path: Path, tools_dir: Path) -> None:
    """Delete a tool folder of the user dir, sweeping the group folder if it
    ends up empty (an empty group would linger as a phantom category)."""
    shutil.rmtree(path)
    parent = path.parent
    if parent != tools_dir:
        try:
            parent.rmdir()
        except OSError:
            pass


class ToolRegistry:
    """Folder-based tool registry: the user dir overlaid on the bundled catalog.

    Each tool is a folder containing:
      - tool.json  -- metadata (name, description, parameters in OpenAI JSON Schema)
      - run        -- executable script (any language, chmod +x)

    Tools come from two layers. The *bundled* catalog (``bundled_dir``, the
    app's own ``server/tools/``) is always present — native tools need no
    install step. The *user* dir (``tools_dir``, ``~/myagent/tools``) holds
    user/AI-created tools and **overrides**: editing a native tool copies its
    folder here first (copy-on-write, done by the callers via
    :meth:`ensure_override`), and the copy wins the id collision from then on.
    Deleting the override reveals the bundled original again — that is what
    "reset" means. Nothing is ever seeded or duplicated up front.

    A subfolder WITHOUT a tool.json is a *group* (category): its own
    subfolders are scanned as tools, one level deep. The group folder name
    becomes the tools' ``category`` (folder layout is the single source of
    truth; a ``category`` key written in tool.json is ignored). For native
    tools the BUNDLED layout decides the category, wherever the override
    happens to live — a legacy flat copy of a grouped tool keeps its group.
    Tool ids stay globally unique — the leaf folder name — so moving a tool
    into a group changes nothing for the agents that reference it. An agent's
    ``tools`` list may grant a whole group at once with ``<category>/*``, the
    analogue of the ``mcp:<server>/*`` wildcard.

    Tools with ``"internal": true`` in tool.json are handled by Python
    handlers registered via :meth:`register_internal`; they are served from
    the bundle and are not editable, so they never have overrides.
    """

    def __init__(self, tools_dir: Path, workdir: Callable[[], Path] | None = None,
                 app_dir: Path | None = None, bundled_dir: Path | None = None,
                 tool_env: dict[str, str] | None = None,
                 state_dir: Path | None = None):
        self._tools_dir = tools_dir
        # The read-only native catalog underlay. None (or pointing at the same
        # folder as tools_dir) disables the overlay and scans tools_dir alone.
        if bundled_dir is not None:
            try:
                if bundled_dir.resolve() == tools_dir.resolve():
                    bundled_dir = None
            except OSError:
                bundled_dir = None
        self._bundled_dir = bundled_dir
        # Working directory that external tools run in. Relative paths passed to
        # file/shell tools resolve here; absolute paths are unaffected. When
        # None, tools run in their own folder (legacy behaviour). A callable, not
        # a Path: the user can move it from Settings while the server runs.
        self._workdir = workdir
        # App install dir, exported to tools as MYAGENT_APP_DIR so launchers can
        # find the app venv (tools live outside the app tree at runtime).
        self._app_dir = app_dir
        # Resolved runtime paths (config.tool_env(): MYAGENT_HOME, _LIBRARY,
        # _CACHE) added to every tool subprocess's environment. A tool that
        # re-derived them from $HOME would read a different library than the
        # one the server is serving whenever the two disagree.
        self._tool_env = dict(tool_env or {})
        # Root of the per-tool state folders (config.STATE_DIR): each run gets
        # its own subfolder as MYAGENT_STATE_DIR. None = not offered.
        self._state_dir = state_dir
        self._cache: dict[str, dict] = {}
        self._mtimes: dict[str, float] = {}
        # category -> parsed group.json ({"name", "description"}). Only the
        # groups that ship one; the rest describe themselves by their members'
        # names (see activation_catalogue). Same mtime cache discipline as the
        # tools, and the same overlay rule: the user layer wins.
        self._groups: dict[str, dict] = {}
        self._group_mtimes: dict[str, float] = {}
        # Scan debounce: every query method calls _scan(), and one GET
        # /api/tools annotates each tool with 3 more queries — dozens of full
        # directory walks per request without this. Within the TTL the cache
        # answers; manual folder edits are still picked up within a second
        # (hot reload preserved), and every write path calls mark_dirty().
        self._last_scan = 0.0
        # tool_id -> RESOLVED folder (the user override when there is one, the
        # bundled folder otherwise); execution and the CRUD routes go through
        # this instead of assuming a location.
        self._dirs: dict[str, Path] = {}
        # Per-layer locations, for override management (copy-on-write, reset).
        self._native_dirs: dict[str, Path] = {}
        self._user_dirs: dict[str, Path] = {}
        self._internal_handlers: dict[str, Callable] = {}
        # Second tool source: external MCP servers (app.mcp.manager.McpManager),
        # assigned after construction because it needs no event loop here. Their
        # definitions are kept OUT of self._cache: _scan() deletes every id it
        # doesn't see on disk, which would evict them on the next rescan.
        self.mcp_manager = None
        # The address book behind notify_user's schema: a zero-argument callable
        # returning {"contacts": [...], "channels": [...], "broadcast": "all"}.
        # Assigned after construction for the same reason as mcp_manager, plus
        # one of its own: it belongs to a PLUGIN, which registers itself into app
        # state later, so this has to be a call and not a value.
        self.notify_targets = None
        # The background-job runner (app.engine.jobs.JobRunner), assigned in
        # main.py: it takes a call still running at its timeout when the
        # tool declares background_timeout. None = such a call is killed.
        self.jobs = None
        # The always-reachable devices (engine.device_tools.remote_devices):
        # a coroutine function of the turn's agent, plugin-owned like
        # notify_targets.
        self.remote_devices = None
        # tool_id -> (failures in a row, first line of the last error), read
        # by engine.health. In memory: a restart starts clean, and a fix
        # usually comes with one.
        self._failures: dict[str, tuple[int, str]] = {}

    @property
    def tools_dir(self) -> Path:
        return self._tools_dir

    # ------------------------------------------------------------------
    # Internal (Python) handlers
    # ------------------------------------------------------------------

    def register_internal(self, tool_id: str, handler: Callable) -> None:
        """Register a Python async handler for an internal tool."""
        self._internal_handlers[tool_id] = handler

    # ------------------------------------------------------------------
    # Filesystem scanning with mtime cache
    # ------------------------------------------------------------------

    @staticmethod
    def _walk_layer(
        root: Path | None,
    ) -> tuple[dict[str, tuple[Path, str | None]], dict[str, Path]]:
        """One layer's content: ``id -> (folder, category)`` and
        ``category -> group.json path`` for the groups that describe themselves.

        Flat tools are collected before group folders, so on an id collision
        within the layer the flat copy deterministically wins. The collision is
        logged ONCE per process per (id, ignored folder): _scan() runs on every
        query, debounced only to _SCAN_TTL, so a leftover folder on disk would
        otherwise warn at every chat turn while saying nothing new.

        A group is a subfolder WITHOUT a ``tool.json`` — that test is the whole
        rule, which is why the optional group metadata file is called
        ``group.json``: any other name is invisible here, and naming it
        ``tool.json`` would turn every described group into a broken tool."""
        out: dict[str, tuple[Path, str | None]] = {}
        group_meta: dict[str, Path] = {}
        if root is None or not root.exists():
            return out, group_meta

        def add(entry: Path, category: str | None) -> None:
            tool_id = entry.name
            if "/" in tool_id or ".." in tool_id:
                return
            if tool_id in out:
                key = (tool_id, str(entry))
                if key not in _DUP_WARNED:
                    _DUP_WARNED.add(key)
                    log.warning(
                        "Duplicate tool id %r: keeping %s, ignoring %s "
                        "(reported once; a flat leftover beside its grouped "
                        "copy is what install.sh's sweep removes)",
                        tool_id, out[tool_id][0], entry)
                return
            out[tool_id] = (entry, category)

        # Dot-names are never tools: the installer stages a folder and keeps
        # the one it replaced beside the tool as `.<id>.new` / `.<id>.prev`.
        def folders(parent: Path) -> list[Path]:
            return sorted(e for e in parent.iterdir()
                          if e.is_dir() and not e.name.startswith("."))

        entries = folders(root)
        groups = []
        for entry in entries:
            if (entry / "tool.json").exists():
                add(entry, None)
            elif "/" not in entry.name and ".." not in entry.name:
                groups.append(entry)
        for entry in groups:
            gj = entry / "group.json"
            if gj.exists():
                group_meta[entry.name] = gj
            for sub in folders(entry):
                if (sub / "tool.json").exists():
                    add(sub, entry.name)
        return out, group_meta

    _SCAN_TTL = 1.0  # seconds a scan result stays authoritative

    def mark_dirty(self) -> None:
        """Make the next query rescan immediately. Every write path (the tools
        router, ensure_override) calls this so its own follow-up reads never
        see a stale catalog.

        The ``group.json`` mtimes are cleared too, and not out of symmetry: a
        write that lands within the filesystem's mtime granularity of the read
        it follows is indistinguishable by mtime alone, so a group.json
        rewritten twice in a row (a test fixture, an editor saving on top of
        itself) could keep describing the version before it. The tool cache
        carries the same risk and is bounded the same way — a handful of small
        files re-parsed once per explicit write. Only write paths call this
        (the tools router, ensure_override, the agent package installer), so
        the re-parse never rides a read."""
        self._last_scan = 0.0
        self._group_mtimes.clear()
        self._mtimes.clear()

    def _scan(self, force: bool = False) -> None:
        """Rescan both layers.  Only re-reads tool.json files whose mtime (or
        resolution: which layer wins, what category applies) changed.
        Debounced by _SCAN_TTL unless ``force``."""
        now = time.monotonic()
        if not force and now - self._last_scan < self._SCAN_TTL:
            return
        self._last_scan = now
        native, native_groups = self._walk_layer(self._bundled_dir)
        user, user_groups = self._walk_layer(self._tools_dir)
        self._load_groups(native_groups, user_groups)
        self._native_dirs = {tid: entry for tid, (entry, _cat) in native.items()}
        self._user_dirs = {tid: entry for tid, (entry, _cat) in user.items()}

        current_ids = set(native) | set(user)
        for tool_id in current_ids:
            user_entry, user_cat = user.get(tool_id, (None, None))
            native_entry, native_cat = native.get(tool_id, (None, None))
            entry = user_entry if user_entry is not None else native_entry
            # For native tools the bundled layout owns the grouping: a legacy
            # flat override of a grouped tool must keep its category, or a
            # `<group>/*` grant would silently stop covering it.
            category = native_cat if native_entry is not None else user_cat
            origin = "native" if native_entry is not None else "custom"

            tool_json = entry / "tool.json"
            try:
                mtime = tool_json.stat().st_mtime
            except OSError:
                continue
            # mtime alone is not enough: a folder move or an override appearing
            # or disappearing changes behaviour without touching the file.
            cached = self._cache.get(tool_id)
            if (
                cached is not None
                and self._mtimes.get(tool_id) == mtime
                and self._dirs.get(tool_id) == entry
                and cached.get("category") == category
                and cached.get("origin") == origin
            ):
                continue

            try:
                with open(tool_json) as f:
                    meta = json.load(f)
                meta["id"] = tool_id
                if category is not None:
                    meta["category"] = category
                else:
                    meta.pop("category", None)
                meta["origin"] = origin
                # Detected, never declared — like `category`, the files are the
                # truth. Cached with tool.json's mtime: every write path
                # (API, manage_tools) rewrites tool.json too, so the badge
                # follows a script edit; a shebang changed by hand alone is
                # picked up at the next tool.json touch or restart.
                if meta.get("internal"):
                    # In-process handlers are Python callables by construction.
                    meta["language"] = "Python"
                else:
                    lang = _detect_language(entry / "run")
                    if lang:
                        meta["language"] = lang
                    else:
                        meta.pop("language", None)
                self._cache[tool_id] = meta
                self._mtimes[tool_id] = mtime
                self._dirs[tool_id] = entry
                log.info(
                    "Loaded tool: %s%s%s", tool_id,
                    f" (group {category})" if category else "",
                    " [override]" if origin == "native" and user_entry is not None else "",
                )
            except Exception as e:
                log.warning("Failed to load tool %s: %s", tool_id, e)

        # Remove deleted tools
        for old_id in list(self._cache.keys()):
            if old_id not in current_ids:
                del self._cache[old_id]
                self._mtimes.pop(old_id, None)
                self._dirs.pop(old_id, None)
                log.info("Removed tool: %s", old_id)

    def _load_groups(
        self, native: dict[str, Path], user: dict[str, Path]
    ) -> None:
        """Parse the ``group.json`` files found by _walk_layer, mtime-cached.

        The user layer wins a category described in both, matching the tool
        overlay. A malformed file is dropped with a warning: a group that
        cannot describe itself falls back to listing its members, which is
        never wrong, only terser."""
        paths = {**native, **user}
        for category, path in paths.items():
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if (
                category in self._groups
                and self._group_mtimes.get(category) == mtime
            ):
                continue
            try:
                with open(path) as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("group.json must contain an object")
                self._groups[category] = {
                    "name": str(data.get("name") or category),
                    "description": str(data.get("description") or ""),
                }
                self._group_mtimes[category] = mtime
            except Exception as e:
                log.warning("Failed to load group metadata %s: %s", path, e)
                self._groups.pop(category, None)
                self._group_mtimes.pop(category, None)
        for stale in [c for c in self._groups if c not in paths]:
            del self._groups[stale]
            self._group_mtimes.pop(stale, None)

    def group_meta(self, category: str) -> dict | None:
        """The category's ``group.json`` content, or None when it ships none."""
        self._scan()
        return self._groups.get(category)

    _SUMMARY_LIMIT = 100  # characters, about 25 tokens

    @staticmethod
    def _catalogue_summary(text: str | None) -> str:
        """The one line a tool gets in the activation catalogue.

        A catalogue is read to CHOOSE, never to call, so it carries what a
        description leads with and stops there: the first sentence, capped at
        _SUMMARY_LIMIT on a word boundary. Tools state their purpose first and
        spend the rest of the description on arguments and caveats, which is
        exactly the weight lazy activation exists to defer."""
        text = " ".join((text or "").split())
        if not text:
            return ""
        m = re.match(r"(.+?[.!?])(?:\s|$)", text)
        if m:
            text = m.group(1)
        if len(text) > ToolRegistry._SUMMARY_LIMIT:
            cut = text[: ToolRegistry._SUMMARY_LIMIT].rsplit(" ", 1)[0]
            text = (cut or text[: ToolRegistry._SUMMARY_LIMIT]).rstrip(",;:-— ")
            text += "\u2026"
        return text

    def _members_summary(self, ids: list[str], descriptions: dict[str, str]) -> str:
        """What an entry says when it cannot speak as a whole: each member's own
        first sentence, behind its id.

        A group speaks through its ``group.json`` only when the agent holds it
        entire; a partial grant, and an MCP server (which has no group file at
        all), fall back here. The ids alone were ambiguous in exactly the case
        the fallback exists for — ``manage_tools`` next to ``manage_agents``
        tells a small model nothing about which one writes an agent — so each
        id carries the one sentence its own tool leads with."""
        parts = []
        for tid in ids:
            summary = self._catalogue_summary(descriptions.get(tid))
            parts.append(f"{tid}: {summary}" if summary else tid)
        return "; ".join(parts)

    def _category_members(self, category: str) -> set[str]:
        """Every enabled tool the category holds, granted or not — the yardstick
        for whether a grant covers the whole group."""
        return {
            tid
            for tid, meta in self._cache.items()
            if meta.get("category") == category and meta.get("enabled", True)
        }

    def activation_catalogue(self, tool_ids: list[str]) -> list[dict]:
        """The lazy-activation catalogue for an agent's grants.

        One entry per thing that can be switched on, each
        ``{"key", "description", "tool_ids"}``:

        - a **group**, keyed by category name — described by its ``group.json``
          when it has one AND the agent holds the whole group, by its granted
          members' own first sentences otherwise. A partial grant falls back
          deliberately: ``group.json`` describes the group entire, so an agent
          holding only ``list_dir`` would read "read, write, edit, append,
          list, search and show files", switch the category on expecting
          ``file_write``, and get a directory listing. Only what it actually
          holds may describe it;
        - a **flat tool**, keyed by its own id and described by the FIRST
          SENTENCE of its own description, capped — a bare id reads fine for
          ``get_current_time`` and tells a small model nothing about
          ``recall_delegation``, while the full text would rebuild most of the
          weight the flag exists to avoid;
        - an **MCP server**, keyed ``mcp:<server>`` and described by its
          granted tools' first sentences, like a partially granted group.

        On a group/flat-id collision the group wins and the flat tool is folded
        into it, so no grant can ever become unreachable. Order is stable
        (groups, flat tools, MCP servers, each alphabetical) because it becomes
        an ``enum`` in a prompt, and a set's iteration order there would make
        two identical turns differ.
        """
        self._scan()
        groups: dict[str, list[str]] = {}
        flat: dict[str, list[str]] = {}
        for tid in self.expand_tool_ids(tool_ids):
            meta = self._cache.get(tid)
            if meta is None or not meta.get("enabled", True):
                continue
            category = meta.get("category")
            if category:
                groups.setdefault(category, []).append(tid)
            else:
                flat.setdefault(tid, []).append(tid)

        mcp: dict[str, list[str]] = {}
        mcp_descriptions: dict[str, str] = {}
        if self.mcp_manager is not None:
            for meta in self.mcp_manager.defs_for_tool_ids(tool_ids):
                if meta["id"] in self._cache:
                    continue  # a filesystem tool owns that id
                server = ((meta.get("mcp") or {}).get("server")) or "?"
                mcp.setdefault(f"mcp:{server}", []).append(meta["id"])
                mcp_descriptions[meta["id"]] = meta.get("description")

        out: list[dict] = []
        for key in sorted(groups):
            ids = sorted(groups.pop(key) + flat.pop(key, []))
            info = self._groups.get(key)
            description = ""
            if set(ids) >= self._category_members(key):
                description = (info or {}).get("description") or ""
            out.append({
                "key": key,
                "description": description or self._members_summary(
                    ids, {t: (self._cache.get(t) or {}).get("description") for t in ids}),
                "tool_ids": ids,
            })
        for key in sorted(flat):
            meta = self._cache.get(key) or {}
            out.append({
                "key": key,
                "description": self._catalogue_summary(meta.get("description")),
                "tool_ids": [key],
            })
        for key in sorted(mcp):
            ids = sorted(mcp[key])
            out.append({
                "key": key,
                "description": self._members_summary(ids, mcp_descriptions),
                "tool_ids": ids,
            })
        return out

    # ------------------------------------------------------------------
    # Query methods
    # ------------------------------------------------------------------

    @staticmethod
    def parse_category_wildcard(entry: str) -> str | None:
        """``<category>/*`` -> category name, else None.

        Category names share the tool-id charset (no ``:``), so this can never
        match an ``mcp:<server>/*`` entry."""
        if entry.endswith("/*"):
            cat = entry[:-2]
            if cat and "/" not in cat and ":" not in cat and ".." not in cat:
                return cat
        return None

    def get_definition(self, tool_id: str) -> dict | None:
        self._scan()
        found = self._cache.get(tool_id)
        if found is not None or self.mcp_manager is None:
            return found
        return self.mcp_manager.get_meta(tool_id)

    def native_dir(self, tool_id: str) -> Path | None:
        """Bundled folder of a native tool, None for custom tools."""
        self._scan()
        return self._native_dirs.get(tool_id)

    def user_dir(self, tool_id: str) -> Path | None:
        """User folder of a tool: the override of a native, or the custom
        tool itself. None when the tool is served straight from the bundle."""
        self._scan()
        return self._user_dirs.get(tool_id)

    def remove_user_copy(self, path: Path) -> None:
        """Delete a tool folder of the user dir and see it gone at once."""
        remove_tool_folder(path, self._tools_dir)
        self.mark_dirty()

    def tool_dir(self, tool_id: str) -> Path | None:
        """Where a tool's folder actually IS — the user's copy-on-write copy
        when there is one, the bundle otherwise.

        Exists so a core service can run a script that ships WITH a tool
        (IndexService runs local_search's semindex.py) without importing from
        the tools layer: an import would bind one copy forever and silently
        ignore the user's override.
        """
        if tool_id not in self._cache:
            self._scan()
        return self._dirs.get(tool_id)

    def tool_env_for_index(self) -> dict[str, str]:
        """The install-wide tool environment, for a background run that has no
        agent behind it. Only the resolved paths — an indexer needs no
        per-agent context, and MYAGENT_EMBED_* is added by the caller."""
        env = dict(self._tool_env)
        if self._app_dir is not None:
            env["MYAGENT_APP_DIR"] = str(self._app_dir)
        if self._workdir is not None:
            env["MYAGENT_WORKSPACE"] = str(self._workdir())
        return env

    def is_modified(self, tool_id: str) -> bool:
        """True when a native tool's override actually differs from the
        bundled original (parsed tool.json + run script bytes — vendored
        subfolders are deliberately not compared). A byte-identical override
        (e.g. left behind by the old first-run seeding) is NOT a modification;
        it just shadows the bundle harmlessly."""
        self._scan()
        native, user = self._native_dirs.get(tool_id), self._user_dirs.get(tool_id)
        if native is None or user is None:
            return False

        def load(p: Path):
            try:
                return json.loads((p / "tool.json").read_text())
            except Exception:
                return None

        if load(native) != load(user):
            return True
        nr, ur = native / "run", user / "run"
        if nr.exists() != ur.exists():
            return True
        if nr.exists():
            try:
                return nr.read_bytes() != ur.read_bytes()
            except OSError:
                return True
        return False

    def ensure_override(self, tool_id: str) -> Path | None:
        """Copy-on-write: make sure the tool has a user folder and return it.

        A native tool served from the bundle gets its whole folder copied into
        the user dir first (same group layout, vendored deps included — a Node
        tool without its node_modules would not run). Editing then happens on
        the copy; the bundled original is never written to. Returns None for
        unknown ids."""
        self._scan()
        user = self._user_dirs.get(tool_id)
        if user is not None:
            return user
        native = self._native_dirs.get(tool_id)
        if native is None:
            return None
        meta = self._cache.get(tool_id) or {}
        rel = Path(meta["category"]) / tool_id if meta.get("category") else Path(tool_id)
        dst = self._tools_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            native, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        self.mark_dirty()
        log.info("Created override for native tool %s at %s", tool_id, dst)
        return dst

    #: Grants that carry another tool with them: holding the key implies
    #: holding the values. ONLY for a tool that is meaningless on its own and
    #: adds no reach of its own — ``recall_delegation`` reads back what an
    #: earlier ``call_agent`` in this same chat returned, so an agent that
    #: delegates without it has a truncated findings block and no way to
    #: recover the rest. The UI pairs the two behind the *can delegate* switch,
    #: but that pairing only applies to an agent someone re-saves; the rule
    #: belongs here so agents written before it (and agent files written by
    #: manage_agents, or by hand) behave the same without being touched.
    #: Anything that WIDENS what an agent may reach does not go in here.
    IMPLIED_TOOLS = {"call_agent": ("recall_delegation",)}

    def expand_tool_ids(self, tool_ids: list[str]) -> list[str]:
        """Expand an agent's grants into plain tool ids.

        ``<category>/*`` becomes the enabled tool ids of that group, a grant in
        :attr:`IMPLIED_TOOLS` pulls in its companion, and every other entry
        (plain ids, ``mcp:`` entries) passes through verbatim. For code that
        asks "does this agent hold tool X?" — the replacement for
        ``x in agent.tools``, and the single place where a grant means more
        than its own string."""
        self._scan()
        out: list[str] = []
        seen: set[str] = set()
        for entry in tool_ids:
            cat = self.parse_category_wildcard(entry)
            if cat is not None:
                expanded = [
                    m["id"] for m in self._cache.values()
                    if m.get("category") == cat and m.get("enabled", True)
                ]
            else:
                expanded = [entry]
            for tid in expanded:
                if tid not in seen:
                    seen.add(tid)
                    out.append(tid)
                # Implied only if the companion really exists and is enabled:
                # claiming a grant the registry cannot serve would make the
                # prompt advertise a tool that answers "unknown tool".
                for implied in self.IMPLIED_TOOLS.get(tid, ()):
                    meta = self._cache.get(implied)
                    if implied in seen or meta is None:
                        continue
                    if not meta.get("enabled", True):
                        continue
                    seen.add(implied)
                    out.append(implied)
        return out

    def get_all_definitions(self, include_mcp: bool = False) -> list[dict]:
        """Every enabled tool. MCP tools are opt-in: the tool CRUD surface deals
        in folders, so they must not leak into it."""
        self._scan()
        out = [m for m in self._cache.values() if m.get("enabled", True)]
        if include_mcp and self.mcp_manager is not None:
            known = set(self._cache)
            out += [m for m in self.mcp_manager.catalogue() if m["id"] not in known]
        return out

    def get_definitions_for_agent(self, tool_ids: list[str]) -> list[dict]:
        """Definitions for an agent's tool list, MCP entries included.

        Filesystem entries may be a tool id or a group wildcard
        (``<category>/*``); MCP entries may be a qualified tool id or a
        per-server wildcard (``mcp:<server>/*``). All are expanded here, so
        nothing downstream ever sees a wildcard. A filesystem tool always wins
        an id collision."""
        out = [
            self._cache[tid]
            for tid in self.expand_tool_ids(tool_ids)  # _scan() happens inside
            if tid in self._cache and self._cache[tid].get("enabled", True)
        ]
        if self.mcp_manager is not None:
            out += [
                meta
                for meta in self.mcp_manager.defs_for_tool_ids(tool_ids)
                if meta["id"] not in self._cache
            ]
        return out

    async def ensure_mcp(self, tool_ids: list[str]) -> None:
        """Connect (lazily) the MCP servers this agent's tools live on.

        Called once per turn before the definitions are built, since discovery is
        async while the query methods above are sync. Cheap and side-effect free
        when the agent references no MCP tool, and never raises: a server that is
        down simply contributes no tools.
        """
        manager = self.mcp_manager
        if manager is None or not tool_ids:
            return
        try:
            server_ids = manager.servers_for_tool_ids(tool_ids)
            if server_ids:
                await manager.ensure_for(server_ids)
        except Exception as e:  # belt and braces: the turn must go on
            log.warning("MCP preparation failed: %s", e)

    # ------------------------------------------------------------------
    # OpenAI function-calling format
    # ------------------------------------------------------------------

    @staticmethod
    def to_openai_format(tool_metas: list[dict]) -> list[dict]:
        """Convert tool metadata dicts to OpenAI function calling format."""
        result = []
        for meta in tool_metas:
            result.append({
                "type": "function",
                "function": {
                    "name": meta["id"],
                    "description": meta.get("description", ""),
                    "parameters": meta.get("parameters", {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    }),
                },
            })
        return result

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def execute(self, tool_id: str, arguments: dict, **extra) -> str:
        """Run a tool and ALWAYS return a string. The executor feeds this back
        to the model with no try/except of its own, so an exception escaping
        here (a stat() race in _execute_external, a handler bug) would abort
        the whole chat turn instead of coming back as an in-band tool error —
        this outer guard is the one enforcement point of that contract."""
        try:
            result = await self._execute(tool_id, arguments, **extra)
        except Exception as e:
            log.exception("Tool '%s' failed", tool_id)
            result = f"ERROR: Tool '{tool_id}' failed: {e}"
        self._count(tool_id, result)
        return result

    def _count(self, tool_id: str, result: str) -> None:
        """Every tool run passes here, so this is where a tool that keeps
        failing shows. An id that is no tool is not counted: that is the
        model's mistake, not a broken tool."""
        if not result.startswith("ERROR"):
            self._failures.pop(tool_id, None)
        elif tool_id in self._cache or (self.mcp_manager is not None
                                        and self.mcp_manager.get_meta(tool_id)):
            count = self._failures.get(tool_id, (0, ""))[0] + 1
            self._failures[tool_id] = (count, result.splitlines()[0][:200])

    def failing(self, at_least: int) -> list[tuple[str, int, str]]:
        """(tool_id, failures in a row, last error) of the tools that failed
        at least ``at_least`` times in a row, the worst first."""
        return sorted(((tid, n, err) for tid, (n, err) in self._failures.items()
                       if n >= at_least), key=lambda row: -row[1])

    async def _execute(self, tool_id: str, arguments: dict, **extra) -> str:
        # MCP first: their ids live outside the filesystem cache, and looking
        # there first keeps every MCP call from triggering a directory rescan.
        # `tool_id not in self._cache` preserves filesystem precedence without
        # paying for a rescan (the cache was just refreshed when this turn's
        # definitions were built).
        meta = None
        if self.mcp_manager is not None and tool_id not in self._cache:
            meta = self.mcp_manager.get_meta(tool_id)
        if meta is None:
            if tool_id not in self._cache:
                # force: a tool created seconds ago (manage_tools) must be
                # callable in the same turn, debounce notwithstanding.
                self._scan(force=True)
            meta = self._cache.get(tool_id)
        if meta is None:
            return f"ERROR: Unknown tool '{tool_id}'"
        if not meta.get("enabled", True):
            return f"ERROR: Tool '{tool_id}' is disabled"

        # External MCP server. `extra` (the executor handle) is deliberately not
        # forwarded: a remote server has no business with executor context.
        if meta.get("mcp"):
            if self.mcp_manager is None:
                return "ERROR: MCP support is not initialized"
            # Only the turn's room crosses over: how much of this result may
            # take space is a fact about the model in use, not about the server.
            return await self.mcp_manager.call(meta, arguments,
                                               budget=int(extra.get("max_output") or 0))

        # Internal tool (e.g. call_agent). Pass only the kwargs the handler
        # accepts — never retry on TypeError: a handler with side effects
        # (call_agent runs a whole sub-agent) must not be executed twice.
        if meta.get("internal"):
            handler = self._internal_handlers.get(tool_id)
            if handler is None:
                return f"ERROR: No internal handler for '{tool_id}'"
            params = inspect.signature(handler).parameters
            accepts_any = any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            kwargs = {**arguments, **extra}
            if not accepts_any:
                kwargs = {k: v for k, v in kwargs.items() if k in params}
            return await handler(**kwargs)

        # External tool: run executable via subprocess. The executor handle is
        # NOT forwarded (a subprocess cannot use it) — what travels is the
        # per-agent environment it resolves, so the registry never has to know
        # the Agent model.
        ex = extra.get("executor")
        env_extra = {}
        if ex is not None:
            try:
                env_extra = ex.tool_env_overrides() or {}
            except Exception:
                log.exception("tool_env_overrides failed; running with the "
                              "install-wide environment")
        return await self._execute_external(tool_id, arguments, meta, env_extra, ex)

    async def _execute_external(
        self, tool_id: str, arguments: dict, meta: dict,
        env_extra: dict[str, str] | None = None, executor=None,
    ) -> str:
        tool_dir = self._dirs.get(tool_id, self._tools_dir / tool_id)
        run_path = tool_dir / "run"

        if not run_path.exists():
            return f"ERROR: Tool '{tool_id}' has no 'run' executable"
        if not run_path.stat().st_mode & 0o111:
            return f"ERROR: Tool '{tool_id}'/run is not executable (chmod +x needed)"

        timeout = meta.get("timeout", 30)
        max_output = meta.get("max_output", 10000)

        input_json = json.dumps(arguments)

        # Run the tool in the shared working directory so that relative file
        # paths (and shell commands) resolve there. Fall back to the tool's own
        # folder if the workspace can't be created. The `run` executable is
        # launched by absolute path, so cwd doesn't affect finding it; Node
        # tools resolve node_modules via __dirname, not cwd.
        cwd = tool_dir
        # Order: process env < install-wide resolved paths < per-agent. Only
        # the last one varies between two calls of the same tool.
        env = {**os.environ, **self._tool_env, **(env_extra or {})}
        # The tool's declared settings (TOOL_*), which the user filled in on
        # the Tools page. A file that cannot be read must not stop the run:
        # the tool sees the setting as missing and says so itself.
        try:
            env.update(tool_config.env(tool_id, meta))
        except Exception:
            log.exception("could not read the settings of tool '%s'", tool_id)
        if self._state_dir is not None:
            state = Path(self._state_dir) / tool_id
            try:
                state.mkdir(parents=True, exist_ok=True)
                env["MYAGENT_STATE_DIR"] = str(state)
            except OSError as e:
                log.warning("Cannot create state dir %s: %s", state, e)
        if self._app_dir is not None:
            env["MYAGENT_APP_DIR"] = str(self._app_dir)
        if self._workdir is not None:
            workdir = self._workdir()
            try:
                workdir.mkdir(parents=True, exist_ok=True)
                cwd = workdir
            except OSError as e:
                log.warning("Cannot use workspace %s: %s", workdir, e)
            env["MYAGENT_WORKSPACE"] = str(workdir)

        argv = [str(run_path)]
        if getattr(executor, "sandboxed", False):
            # Fail closed: an agent that asked for the sandbox never gets a
            # run outside it.
            if meta.get("keeps_running"):
                return f"ERROR: Tool '{tool_id}' cannot run in a sandbox"
            reason = await sandbox.unavailable()
            if reason:
                return f"ERROR: Sandbox unavailable: {reason}"
            argv = sandbox.command(sandbox.layout(
                tool_dir, env.get("MYAGENT_STATE_DIR"), Path(cwd),
                env.get("MYAGENT_AGENT_DIR"))) + argv
            env = sandbox.clean_env(env)

        # A broken shebang / missing interpreter must come back to the model as
        # an in-band tool error, not blow up the whole chat turn with a 500.
        # A session of its own makes the tool the leader of a process group,
        # which is what gets killed below.
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(cwd),
                env=env,
                start_new_session=True,
            )
        except OSError as e:
            return f"ERROR: Cannot execute tool '{tool_id}': {e}"

        # Shielded: at the timeout the call may go on in the background
        # (background_timeout), so reaching the timeout must not cancel it.
        communication = asyncio.ensure_future(proc.communicate(input=input_json.encode()))
        adopted = False
        try:
            stdout, stderr = await asyncio.wait_for(asyncio.shield(communication), timeout)
        except asyncio.TimeoutError:
            limit = meta.get("background_timeout") or 0
            if not limit:
                return f"ERROR: Tool '{tool_id}' timed out after {timeout}s"
            why = self.jobs.refusal(executor) if self.jobs is not None else "no job runner"
            if why:
                return (f"ERROR: Tool '{tool_id}' timed out after {timeout}s, "
                        f"not moved to the background: {why}")
            text = self.jobs.adopt(
                executor, tool_id, arguments, proc.pid,
                functools.partial(_finish_call, tool_id, proc, communication, max_output),
                functools.partial(_kill_group, proc, communication), limit, timeout)
            adopted = True
            return text
        finally:
            # Still running here (and not handed to the job runner) means a
            # timeout or a cancelled turn (Stop).
            if not adopted:
                _kill_group(proc, communication)

        return _tool_output(tool_id, proc.returncode, stdout, stderr, max_output)
