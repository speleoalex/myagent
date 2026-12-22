"""Run a tool where it cannot touch MyAgent itself (``Agent.sandbox``).

A tool is a subprocess of the server and runs as the same OS user, so nothing
in Python can stop it from reading ``config/api_key`` or rewriting an agent
file: the limit has to come from the kernel. On Linux that is bubblewrap
(``bwrap``, unprivileged), on macOS Seatbelt (``sandbox-exec``, built in).
Neither needs root or a second account, so the default per-user install can
use it.

The policy is one list (``layout``) that both backends translate:

- everything is readable, except MyAgent's state and the session's sockets;
- nothing is writable, except the workspace, the agent's folder, the tool's
  own state folder and a private temp directory.

The network is left alone: web and LAN tools must keep working, and a sandbox
that cut it would be switched off the first day. The API of this server is
therefore still one TCP connection away, and what closes it is the API key,
whose file is hidden in here. No key, no boundary: /api/system/sandbox reports
it and the agent form says so.

Fail closed, always: a sandboxed agent whose sandbox cannot be built gets an
ERROR, never an unsandboxed run.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
from pathlib import Path

from app import config

log = logging.getLogger(__name__)

HIDE, READ, WRITE = "hide", "read", "write"

# Doors out of the sandbox that travel in the environment. The paths they
# point to are hidden as well; unset, a tool does not even try them. The API
# key is the one that matters: inside the sandbox the environment is the only
# place left to read it from.
_STRIPPED_ENV = (
    "MYAGENT_API_KEY", "SSH_AUTH_SOCK", "SSH_AGENT_PID",
    "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
)


def clean_env(env: dict[str, str]) -> dict[str, str]:
    """The environment of a sandboxed run."""
    env = {k: v for k, v in env.items() if k not in _STRIPPED_ENV}
    if sys.platform != "darwin":
        # /tmp is private in there, so a TMPDIR pointing elsewhere names a
        # folder that does not exist. And the home is read-only: headless
        # Chrome (write_pdf) refuses to start unless it can create its profile
        # under the config home.
        env.pop("TMPDIR", None)
        env["XDG_CONFIG_HOME"] = "/tmp/.config"
    return env


def _state_dirs() -> list[Path]:
    """What a sandboxed tool must never see: who the agents are, what was
    said, the credentials. Listed one by one as well as through HOME_DIR
    because each of them can be moved out of it by its own variable."""
    return [config.CONFIG_DIR, config.SESSIONS_DIR, config.MEMORY_DIR,
            config.AUTONOMY_DIR, config.PLUGINS_DIR, config.RESTORE_DIR,
            config.DEBUG_LOG_FILE.parent]


def _session_doors() -> list[Path]:
    """Places outside MyAgent that lead out of the sandbox or to the API key:
    the session bus and the display sockets (a tool that reaches the bus can
    start a process outside), the unit files (a drop-in may pin the key, and a
    writable unit is code that runs at the next login)."""
    home = Path.home()
    doors = [home / ".Xauthority"]
    if sys.platform == "darwin":
        doors.append(home / "Library" / "LaunchAgents")
    else:
        doors += [Path(f"/run/user/{os.getuid()}"),
                  home / ".config" / "systemd" / "user",
                  Path("/etc/systemd/system/myagent.service.d")]
    return doors


def layout(tool_dir: Path, state_dir: Path | None, workdir: Path,
           agent_dir: str | None) -> list[tuple[Path, str]]:
    """The policy for one run: ``(path, HIDE | READ | WRITE)``, parents first.

    The order IS the semantics. Both backends apply the entries in sequence
    and the last one covering a path wins, so a deeper path overrides the
    directory it sits in: the workspace inside a hidden MYAGENT_HOME is
    writable, a hidden ``config`` inside a workspace that is the whole home
    directory (a real install) stays hidden. On the same path HIDE wins."""
    secret = [p.resolve() for p in _state_dirs()]
    entries: list[tuple[Path, str]] = [(config.HOME_DIR, HIDE), (config.STATE_DIR, HIDE)]
    entries += [(p, HIDE) for p in secret + _session_doors()]
    # The cache is read-only on purpose: it holds virtualenvs and models that
    # the server and unsandboxed tools load later.
    for path in (config.APP_DIR, config.TOOLS_DIR, config.READERS_DIR,
                 config.LIBRARY_DIR, config.CACHE_DIR, tool_dir):
        entries.append((path, READ))
    for path in (workdir, state_dir, agent_dir):
        if path:
            entries.append((Path(path), WRITE))

    out: list[tuple[Path, str]] = []
    for path, mode in entries:
        path = Path(path).expanduser().resolve()
        if not path.exists():
            continue
        # A workspace or an agent folder placed inside the state would open it
        # again: it stays hidden, and the tool fails where the user can see it.
        if mode != HIDE and any(s == path or s in path.parents for s in secret):
            continue
        out.append((path, mode))
    rank = {WRITE: 0, READ: 1, HIDE: 2}
    out.sort(key=lambda e: (len(e[0].parts), rank[e[1]]))
    return out


# --------------------------------------------------------------------- Linux

def _bwrap(entries: list[tuple[Path, str]]) -> list[str]:
    # --unshare-pid + --die-with-parent: killing bwrap (timeout, Stop) takes
    # every process the tool started with it, and /proc shows no one else, so
    # the tool can neither signal the server nor read its environment.
    cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
           "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session"]
    # A private /tmp: the session leaves agent sockets there. Sorted in with
    # the rest so that a workspace under /tmp is mounted on top of it.
    mounts = sorted(entries + [(Path("/tmp"), HIDE)], key=lambda e: len(e[0].parts))
    for path, mode in mounts:
        p = str(path)
        if mode == WRITE:
            cmd += ["--bind", p, p]
        elif mode == READ:
            cmd += ["--ro-bind", p, p]
        elif path.is_dir():
            cmd += ["--tmpfs", p]
        else:
            cmd += ["--ro-bind", "/dev/null", p]
    return cmd


# --------------------------------------------------------------------- macOS

def _quoted(path: Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _seatbelt(entries: list[tuple[Path, str]]) -> list[str]:
    """A Seatbelt profile: later rules win, as in ``layout``.

    Files only, plus the two IPC doors that need no file: signals to other
    processes and Apple events (``osascript`` telling Terminal to run a
    command). There is no private /tmp on macOS, so the temp trees are simply
    writable."""
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "(deny appleevent-send)",
        "(deny file-write*)",
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero")'
        ' (literal "/dev/dtracehelper") (regex #"^/dev/tty")'
        ' (subpath "/private/tmp") (subpath "/private/var/folders"))',
    ]
    for path, mode in entries:
        where = f"({'subpath' if path.is_dir() else 'literal'} {_quoted(path)})"
        if mode == WRITE:
            rules.append(f"(allow file-read* file-write* {where})")
        elif mode == READ:
            rules += [f"(allow file-read* {where})", f"(deny file-write* {where})"]
        else:
            rules.append(f"(deny file-read* file-write* {where})")
    return ["/usr/bin/sandbox-exec", "-p", "\n".join(rules)]


# -------------------------------------------------------------------- common

def command(entries: list[tuple[Path, str]]) -> list[str]:
    """The argv prefix that runs what follows it inside the sandbox."""
    return _seatbelt(entries) if sys.platform == "darwin" else _bwrap(entries)


def _missing() -> str | None:
    if sys.platform == "darwin":
        return None if os.path.exists("/usr/bin/sandbox-exec") else "sandbox-exec not found"
    if not sys.platform.startswith("linux"):
        return f"not supported on {sys.platform}"
    return None if shutil.which("bwrap") else "bubblewrap (bwrap) is not installed"


# Proves the three properties on THIS machine instead of trusting the profile:
# the state is not visible, the tool's own folder is writable, the code is not.
_PROBE = r'''
[ -z "$(ls -A "$1" 2>/dev/null)" ] || { echo "MyAgent's state is visible"; exit 1; }
touch "$2/.sandbox-probe" || { echo "the state folder is not writable"; exit 1; }
rm -f "$2/.sandbox-probe"
if touch "$3/.sandbox-probe" 2>/dev/null; then
    rm -f "$3/.sandbox-probe"; echo "writes are not confined"; exit 1
fi
'''

_proved = False


async def unavailable() -> str | None:
    """None when the sandbox works on this machine, otherwise the reason.

    A real run, not a version check: unprivileged namespaces can be switched
    off (AppArmor on recent Ubuntu, most containers) with bwrap installed, and
    a Seatbelt profile can parse and still not confine. Only a success is
    remembered, so installing bwrap needs no restart."""
    global _proved
    if _proved:
        return None
    reason = _missing()
    if reason:
        return reason
    state = config.STATE_DIR / "_sandbox"
    try:
        state.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"cannot create {state}: {e}"
    entries = layout(config.APP_DIR, state, state, None)
    argv = command(entries) + ["/bin/sh", "-c", _PROBE, "probe",
                               str(config.CONFIG_DIR), str(state), str(config.APP_DIR)]
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=clean_env(dict(os.environ)))
    except OSError as e:
        return f"the sandbox does not start: {e}"
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=20)
    except asyncio.TimeoutError:
        proc.kill()
        return "the sandbox does not start: timed out"
    if proc.returncode != 0:
        said = (out + err).decode(errors="replace").strip().splitlines()
        reason = said[-1] if said else f"exit {proc.returncode}"
        log.warning("Sandbox probe failed: %s", reason)
        return reason
    _proved = True
    return None
