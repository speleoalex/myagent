"""manage_code: an agent changes MyAgent's own code, with a way back.

The agent never edits the running code. ``open`` copies server/, ui/ and docs/
of the installed copy into ``<workspace>/myagent-src`` and records the hash of
every file (``.base.json``); the agent edits there with the file tools.
``apply`` checks the change on that copy, then takes a restore point, puts
the code on trial (server/boot_guard.py), writes the changed files over the
installed ones and restarts once no turn is running. The person keeps the
change from the banner every page shows, or it goes back by itself.

Refused before anything is written:
- main.py and boot_guard.py, which put broken code back, and server/tools/,
  whose tools change in their own layer (manage_tools);
- a change over the limits in Settings (``code_change_max_*``);
- installed code that changed since ``open`` (an update, a restore): writing
  the copy over it would undo that;
- a syntax error (.py, .json, and .js when node is there);
- a copy that does not serve when started on its own, with an empty
  MYAGENT_HOME and a free port: nothing of the real state.

Unattended (a wake, a job) nobody can keep the change, so ``apply`` stops
after the checks and saves it as a proposal, and the user is told. Where the
settings of this tool hold a GitHub token the proposal is also opened as a
pull request (code_publish).

``publish`` stops after the checks on purpose: the change goes out as a pull
request and the running code is left alone. It is how a chat asks for a
proposal, the user seeing the change before it is installed.

Each apply and each proposal leaves a patch in ``<workspace>/myagent-patches``:
the next update replaces the installed copy, and the patch, a unified diff
from the project root headed by the commit it was made on, is what carries
the change into the git checkout (``git apply``). A change that went back
leaves ``*.undone.patch`` (boot_guard.roll_back).

Only for a copy install.sh made (restore_points.code_blocker): a git checkout
run in place is changed with git.
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import boot_guard
from app import config, restore_points
from app.routers.restore import undo
from app.routers.system import restart_when_idle
from app.storage.sessions import now_iso, write_json
from app.tools import code_publish, tool_config

TOOL_ID = "manage_code"
COPY_NAME = "myagent-src"
PATCHES_NAME = "myagent-patches"
BASE_FILE = ".base.json"
PROTECTED = ("server/main.py", "server/boot_guard.py")
PROTECTED_DIRS = ("server/tools/",)
# The test start: how long it may take to serve, how much of its output an
# error quotes.
START_TIMEOUT = 90
START_TAIL_LINES = 30
# The service worker's cache name in ui/sw.js.
SHELL_CACHE = re.compile(r"(myagent-shell-v)(\d+)")

BLOCKED = {
    "in_place": "ERROR: here MyAgent runs from a git checkout: change its code with git.",
    "read_only": "ERROR: the server cannot write its own code folder.",
}
NOT_OPEN = "ERROR: no working copy. Call manage_code with action 'open' first."
NO_TOKEN = ("ERROR: no GitHub token in the settings of manage_code, so no pull request was "
            "opened. Nothing was installed: any change is still in the working copy.")

# One change at a time: two applies would interleave their files.
_lock = asyncio.Lock()


def _copy() -> Path:
    return config.workspace_dir() / COPY_NAME


def _digest(path: Path) -> str | None:
    """Hash of a file, of the target name for a link; None when it is gone."""
    try:
        if path.is_symlink():
            return "link:" + os.readlink(path)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _hashes(root: Path) -> dict[str, str]:
    """{path from the project root: hash} of the code folders under ``root``."""
    found = {f"{name}/{rel}": _digest(path)
             for name in boot_guard.CODE_FOLDERS
             for rel, path in boot_guard.entries(root / name)}
    return {rel: digest for rel, digest in found.items() if digest}


def _load_base() -> dict | None:
    try:
        base = json.loads((_copy() / BASE_FILE).read_text())
    except (OSError, ValueError):
        return None
    return base if isinstance(base, dict) and isinstance(base.get("files"), dict) else None


def _save_base(base: dict) -> None:
    write_json(_copy() / BASE_FILE, base)


def _changes(base: dict) -> dict[str, str | None]:
    """{path: its hash in the copy, None when deleted there} of what the copy
    changed since it was opened or last applied."""
    now, old = _hashes(_copy()), base["files"]
    changes: dict[str, str | None] = {rel: digest for rel, digest in now.items()
                                      if old.get(rel) != digest}
    changes.update({rel: None for rel in old if rel not in now})
    return changes


def _lines(path: Path) -> list[str] | None:
    """The lines of a text file, [] when there is none, None when not text."""
    try:
        return path.read_text(encoding="utf-8").splitlines(keepends=True)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None


def _patch(changes: dict) -> tuple[str, int, int]:
    """(unified diff from the installed code to the copy, lines added, lines
    removed). Paths from the project root, a/ and b/: ``git apply`` takes it."""
    out, added, removed = [], 0, 0
    for rel in sorted(changes):
        installed = config.PROJECT_ROOT / rel
        old, new = _lines(installed), _lines(_copy() / rel)
        if old is None or new is None:
            out.append(f"Binary files a/{rel} and b/{rel} differ\n")
            continue
        source = f"a/{rel}" if installed.exists() else "/dev/null"
        target = f"b/{rel}" if changes[rel] else "/dev/null"
        for index, line in enumerate(difflib.unified_diff(old, new, source, target)):
            if index >= 2 and line[:1] in "+-":
                added += line[0] == "+"
                removed += line[0] == "-"
            out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out), added, removed


def _bump_ui(changes: dict) -> None:
    """A changed UI file gets a new ?v= in index.html and sw.js a new cache
    name: the service worker serves versioned files from its cache, so
    without them the browser goes on showing the old ones. Mechanical, so it
    is done here, not asked of the model; a stamp the copy already moved is
    left alone."""
    ui = [rel[len("ui/"):] for rel, digest in changes.items()
          if rel.startswith("ui/") and digest and rel not in ("ui/index.html", "ui/sw.js")]
    if not ui:
        return
    for name, stamps in (("index.html", [re.compile(r"""(["'](?:\./)?%s\?v=)(\d+)""" % re.escape(asset))
                                         for asset in ui]),
                         ("sw.js", [SHELL_CACHE])):
        try:
            installed = (config.PROJECT_ROOT / "ui" / name).read_text(encoding="utf-8")
            text = (_copy() / "ui" / name).read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        bumped = text
        for stamp in stamps:
            was, now = stamp.search(installed), stamp.search(bumped)
            if was and now and was.group(2) == now.group(2):
                bumped = stamp.sub(lambda m: f"{m.group(1)}{int(m.group(2)) + 1}", bumped, count=1)
        if bumped != text:
            (_copy() / "ui" / name).write_text(bumped, encoding="utf-8")


def _node_check(node: str, path: Path, rel: str) -> str:
    """node --check, parsing as an ES module like the browser does the UI."""
    with tempfile.TemporaryDirectory() as folder:
        module = Path(folder) / "check.mjs"
        shutil.copyfile(path, module)
        run = subprocess.run([node, "--check", str(module)], capture_output=True,
                             text=True, timeout=30)
    if run.returncode == 0:
        return ""
    return "\n".join(run.stderr.replace(str(module), rel).strip().splitlines()[:5])


def _syntax_errors(changes: dict) -> list[str]:
    node = shutil.which("node")
    errors = []
    for rel, digest in sorted(changes.items()):
        path = _copy() / rel
        try:
            if not digest:
                continue
            if rel.endswith(".py"):
                compile(path.read_bytes(), rel, "exec")
            elif rel.endswith(".json"):
                json.loads(path.read_text(encoding="utf-8"))
            elif rel.endswith(".js") and node:
                errors.append(_node_check(node, path, rel))
        except SyntaxError as error:
            errors.append(f"{rel}:{error.lineno}: {error.msg}")
        except ValueError as error:
            errors.append(f"{rel}: {error}")
    return [error for error in errors if error]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _serves(process: subprocess.Popen, port: int) -> str:
    """"" once the test server answers its API and its page, otherwise what
    went wrong."""
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return f"it exited with code {process.returncode}"
        try:
            for path in ("/api/system/info", "/"):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as answer:
                    answer.read()
            return ""
        except urllib.error.HTTPError as error:
            return f"GET {path} answered {error.code}"
        except OSError:
            time.sleep(0.5)
    return f"it did not answer within {START_TIMEOUT} s"


def _test_start() -> str:
    """Start the copy as a server of its own, with the running server's
    python, and stop it once it serves. "" when it did, otherwise why not and
    the end of its output."""
    with tempfile.TemporaryDirectory(prefix="myagent-test-start-") as home:
        port = _free_port()
        # None of the real install's MYAGENT_*: MYAGENT_CONFIG and the like
        # would point the test server at the real state.
        env = {key: value for key, value in os.environ.items() if not key.startswith("MYAGENT_")}
        env.update(MYAGENT_HOME=home, MYAGENT_HOST="127.0.0.1", MYAGENT_PORT=str(port))
        output = Path(home) / "start.log"
        with open(output, "wb") as log:
            process = subprocess.Popen([sys.executable, "main.py"], cwd=_copy() / "server",
                                       env=env, stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=subprocess.STDOUT)
        try:
            problem = _serves(process, port)
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if not problem:
            return ""
        tail = output.read_text(errors="replace").splitlines()[-START_TAIL_LINES:]
        return "\n".join([problem, *tail])


def _settle(base: dict) -> str:
    """Once the trial of the last apply is over: kept, nothing to do; gone
    back, the base is again the code from before, so the change shows as
    pending in the copy. The line that says so, "" otherwise."""
    applied = base.get("applied")
    trial = boot_guard.read_trial()
    if not applied or (trial and trial.get("point") == applied["point"]):
        return ""
    del base["applied"]
    last = restore_points.last_rollback()
    note = ""
    if last and last.get("point") == applied["point"] and last["at"] >= applied["at"]:
        base["files"] = applied["files_before"]
        note = f"Your last apply went back: {last['reason']}. It is still in the working copy."
    _save_base(base)
    return note


def _open(fresh: bool) -> str:
    copy = _copy()
    base = _load_base()
    if base is not None and not fresh:
        note = _settle(base)
        return "\n".join(filter(None, [
            f"OK: the working copy is already open at {copy}, "
            f"{len(_changes(base))} files changed. fresh: true discards them.", note]))
    if copy.exists():
        shutil.rmtree(copy)
    for name in boot_guard.CODE_FOLDERS:
        for rel, path in boot_guard.entries(config.PROJECT_ROOT / name):
            target = copy / name / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target, follow_symlinks=False)
    info = restore_points.install_info()
    _save_base({"commit": info.get("commit", ""), "opened_at": now_iso(),
                "files": _hashes(copy)})
    logs = ", ".join(str(path) for path in config.debug_files().values())
    return (f"OK: working copy at {copy}. Edit files under its server/, ui/ and docs/, "
            f"then diff, then apply.\nDebug logs (when debug is on in Settings): {logs}")


def _check(base: dict, verb: str = "apply") -> tuple[str, dict, str, int, int]:
    """Every check of apply, on the copy: (error, changes, patch, added,
    removed), error "" when it may go in. ``verb`` names the action asking,
    for the one message a copy with nothing changed produces."""
    changes = _changes(base)
    if not changes:
        return f"ERROR: nothing to {verb}: no file under {_copy()} was changed.", {}, "", 0, 0
    protected = sorted(rel for rel in changes
                       if rel in PROTECTED or rel.startswith(PROTECTED_DIRS))
    if protected:
        return (f"ERROR: apply never changes {', '.join(protected)}. Copy them back from "
                f"{config.PROJECT_ROOT} into the working copy.", {}, "", 0, 0)
    installed = _hashes(config.PROJECT_ROOT)
    moved = sorted(rel for rel in installed.keys() | base["files"].keys()
                   if installed.get(rel) != base["files"].get(rel))
    if moved:
        return (f"ERROR: the installed code changed since open ({', '.join(moved[:5])}). "
                "Call open with fresh: true and make the change again.", {}, "", 0, 0)
    _, added, removed = _patch(changes)
    limits = config.settings
    if (len(changes) > limits.code_change_max_files
            or added + removed > limits.code_change_max_lines):
        return (f"ERROR: {len(changes)} files and {added + removed} lines changed: over the "
                f"limit of {limits.code_change_max_files} files and "
                f"{limits.code_change_max_lines} lines. Make a smaller change.", {}, "", 0, 0)
    errors = _syntax_errors(changes)
    if errors:
        return "ERROR: syntax:\n" + "\n".join(errors), {}, "", 0, 0
    problem = _test_start()
    if problem:
        return f"ERROR: the working copy does not start as a server: {problem}", {}, "", 0, 0
    # Last: a refused change must not leave stamps behind in the copy.
    _bump_ui(changes)
    changes = _changes(base)
    return "", changes, *_patch(changes)


def _save_patch(patch: str, base: dict, reason: str, agent_id: str, proposal: bool) -> Path:
    folder = config.workspace_dir() / PATCHES_NAME
    folder.mkdir(parents=True, exist_ok=True)
    stamp = config.now_local().strftime("%Y-%m-%d_%H-%M-%S")
    path = folder / f"{stamp}{'-proposal' if proposal else ''}.patch"
    path.write_text(f"MyAgent code change: {reason}\n"
                    f"Base commit: {base.get('commit') or 'unknown'}\n"
                    f"Agent: {agent_id}\n\n{patch}", encoding="utf-8")
    return path


def _publish_settings(executor) -> dict[str, str]:
    """The settings of this tool, where the GitHub token is."""
    registry = getattr(executor, "tool_registry", None)
    meta = registry.get_definition(TOOL_ID) if registry else None
    return tool_config.values(TOOL_ID, meta) if meta else {}


async def _publish(path: Path, base: dict, reason: str, executor) -> str:
    """The proposal as a pull request: the sentence that says how it went, ""
    where the user gave no token."""
    settings = _publish_settings(executor)
    if not settings.get("github_token"):
        return ""
    try:
        url = await asyncio.to_thread(code_publish.publish, path, base.get("commit") or "",
                                      reason, settings)
    except code_publish.NotPublished as why:
        return f"Pull request NOT opened: {why}. "
    return f"Pull request: {url}. "


def _install(changes: dict) -> None:
    """Write the changed files of the copy over the installed code."""
    for rel, digest in changes.items():
        target = config.PROJECT_ROOT / rel
        if not digest:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}.apply")
        shutil.copy2(_copy() / rel, part, follow_symlinks=False)
        os.replace(part, target)


async def _apply(reason: str, executor, app, notify) -> str:
    base = _load_base()
    if base is None:
        return NOT_OPEN
    note = await asyncio.to_thread(_settle, base)
    trial = boot_guard.read_trial()
    if trial:
        return (f"ERROR: a change to the code is already on trial ({trial.get('reason', '')}). "
                "It must be kept or undone first.")
    error, changes, patch, added, removed = await asyncio.to_thread(_check, base)
    if error:
        return "\n".join(filter(None, [error, note]))
    agent = getattr(executor, "agent", None)
    agent_id = agent.id if agent else ""
    reason = reason.strip() or f"change by {agent_id or 'an agent'}"
    size = f"{len(changes)} files, +{added} -{removed} lines"
    if getattr(executor, "unattended", False):
        path = _save_patch(patch, base, reason, agent_id, proposal=True)
        published = await _publish(path, base, reason, executor)
        told = "ERROR: no one to tell"
        if agent is not None and notify is not None:
            told = await notify(agent, f"{agent.name} proposes a change to the code of "
                                       f"MyAgent ({size}): {reason}. Patch: {path}. {published}"
                                       f"Ask {agent.name} in a chat to apply it.")
        return (f"OK: checks passed ({size}). NOT applied: nobody is here to keep it. "
                f"Saved as a proposal: {path}. {published}"
                + (f"The user could NOT be told: {told}" if told.startswith("ERROR")
                   else "The user was told."))
    if getattr(app.state, "server", None) is None:
        return "ERROR: this server cannot restart itself, so it cannot apply a change."
    point, _ = await asyncio.to_thread(restore_points.create, "manage_code", reason)
    path = _save_patch(patch, base, reason, agent_id, proposal=False)
    minutes = config.settings.code_trial_minutes
    # The trial before the files: from here on a start that fails goes back.
    await asyncio.to_thread(restore_points.start_trial, point["id"], minutes, reason, str(path))
    try:
        await asyncio.to_thread(_install, changes)
    except OSError as failure:
        await asyncio.to_thread(restore_points.roll_back_trial, "not_copied")
        return f"ERROR: copying the change failed ({failure}). The code is as it was."
    base["applied"] = {"point": point["id"], "at": time.time(), "files_before": base["files"]}
    base["files"] = await asyncio.to_thread(_hashes, _copy())
    _save_base(base)
    restart_when_idle(app)
    trial_text = (f"then on trial for {minutes} minutes: it goes back unless the user keeps it"
                  if minutes else "then kept if the server starts")
    return (f"OK: applied ({size}), restore point {point['id']}. The server restarts when no "
            f"answer is running, {trial_text}. Patch: {path}.")


async def _publish_change(reason: str, executor) -> str:
    """``apply``'s checks, then the change out as a pull request, nothing
    installed: the running code stays as it is."""
    base = _load_base()
    if base is None:
        return NOT_OPEN
    # Before the checks, which start a test server: a missing token is the
    # whole answer, and the working copy is all that is left behind.
    if not _publish_settings(executor).get("github_token"):
        return NO_TOKEN
    note = await asyncio.to_thread(_settle, base)
    error, changes, patch, added, removed = await asyncio.to_thread(_check, base, "publish")
    if error:
        return "\n".join(filter(None, [error, note]))
    agent = getattr(executor, "agent", None)
    agent_id = agent.id if agent else ""
    reason = reason.strip() or f"change by {agent_id or 'an agent'}"
    size = f"{len(changes)} files, +{added} -{removed} lines"
    path = _save_patch(patch, base, reason, agent_id, proposal=True)
    published = await _publish(path, base, reason, executor)
    if not published:
        return NO_TOKEN
    if published.startswith("Pull request NOT opened"):
        return f"ERROR: {published}The change passed the checks; its patch is {path}."
    return (f"OK: checks passed ({size}). {published}Nothing was installed: the running code "
            f"is unchanged. Patch: {path}.")


async def manage_code_handler(action: str = "", fresh: bool = False, reason: str = "",
                              executor=None, _app=None, _notify=None) -> str:
    async with _lock:
        if action == "keep":
            refused = await asyncio.to_thread(restore_points.keep_trial)
            if refused == "not_ready":
                return ("ERROR: the server is not running with the change yet. Keep it once "
                        "it is and the user has seen it work.")
            return "ERROR: no change to the code is on trial." if refused else "OK: the change is kept."
        if action == "undo":
            trial = boot_guard.read_trial()
            if not trial or not await undo(_app, "undone"):
                return "ERROR: no change to the code is on trial."
            return (f"OK: the code goes back to restore point {trial.get('point')}; the server "
                    "restarts when no answer is running.")
        blocker = restore_points.code_blocker()
        if blocker:
            return BLOCKED[blocker]
        if action == "open":
            return await asyncio.to_thread(_open, bool(fresh))
        if action == "diff":
            base = _load_base()
            if base is None:
                return NOT_OPEN
            note = await asyncio.to_thread(_settle, base)
            changes = await asyncio.to_thread(_changes, base)
            patch, added, removed = await asyncio.to_thread(_patch, changes)
            head = (f"OK: {len(changes)} files changed, +{added} -{removed} lines."
                    if changes else f"OK: no changes under {_copy()}.")
            return "\n".join(filter(None, [head, note, patch]))
        if action == "apply":
            return await _apply(reason, executor, _app, _notify)
        if action == "publish":
            return await _publish_change(reason, executor)
        return "ERROR: action must be one of open, diff, publish, apply, keep, undo."
