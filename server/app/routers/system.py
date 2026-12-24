import asyncio
import contextlib
import getpass
import logging
import os
import platform
import re
import secrets as secrets_mod
import shutil
import signal
import socket
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import config, voices
from app.config import save_settings
from app.engine import channel_turn, default_model, embedding, imagegen
from app.engine import libraries as library_state
# Not the module: the /health route below is a function named health.
from app.engine.health import report as health_report
from app.models import Settings
from app.storage.sessions import now_iso
from app.tools import sandbox

router = APIRouter()
log = logging.getLogger(__name__)

# Identifies THIS run of the server. A restart in place (POST /restart) keeps
# the pid, so a page waiting for the new server watches this instead.
BOOT_ID = f"{os.getpid()}-{time.time_ns()}"
# How long a restart waits for open requests (a streaming chat, mostly) before
# cutting them. Without a bound one forgotten browser tab would hold it forever.
RESTART_GRACE_SECONDS = 10

# A generated key is 24 random bytes as hex; a hand-typed one only has to clear
# this floor. Short enough to be typeable on a phone, long enough that the port
# it protects is not worth guessing at.
API_KEY_MIN_LEN = 12

# The instance name is shown in a navbar brand and a browser tab, both of which
# truncate; anything longer than this would be cut where the eye reads it.
INSTANCE_NAME_MAX = 40
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class ApiKeyUpdate(BaseModel):
    """Either an explicit key, or generate: true to get a fresh random one."""
    key: str | None = None
    generate: bool = False


@router.get("/health")
async def health():
    return {"status": "ok", "workspace": str(config.workspace_dir())}


def _host_timezone() -> str:
    """The machine's own IANA name, '' when it cannot be told. /etc/localtime is
    a symlink into the zoneinfo tree on Linux and macOS; %Z gives an ABBREVIATION
    (CEST), which is not a name anyone can type back into the field."""
    try:
        target = Path("/etc/localtime").resolve()
        parts = target.parts
        if "zoneinfo" in parts:
            return "/".join(parts[parts.index("zoneinfo") + 1:])
    except OSError:
        pass
    return ""


@router.get("/info")
async def info(request: Request):
    """Who and where this server process is: the account it runs as, the host,
    and the directories it actually uses. Read-only; meant for the Settings
    page so a misconfigured unit (wrong User=, state tree under /root, ...)
    is visible at a glance instead of being guessed from missing agents."""
    try:
        user = getpass.getuser()
    except Exception:
        user = str(os.getuid()) if hasattr(os, "getuid") else "?"
    return {
        # How this install introduces itself (Settings -> Server). Reported
        # here and not only in /settings because the navbar needs it on every
        # page load, and /settings carries fields nobody else should read for
        # that. Empty name = the UI shows the hostname below.
        "instance_name": config.settings.instance_name,
        "instance_color": config.settings.instance_color,
        "user": user,
        "uid": os.getuid() if hasattr(os, "getuid") else None,
        "is_root": (os.getuid() == 0) if hasattr(os, "getuid") else False,
        "hostname": socket.gethostname(),
        # The zone this process actually reasons in, already resolved through
        # settings -> machine. Reported so the Settings field can show what an
        # empty value falls back to: the BROWSER's zone is the one thing it
        # must not show there, since the clock that ends up in a prompt is the
        # server's and a phone in another country would suggest otherwise.
        "timezone": config.now_in_timezone().strftime("%Z"),
        "timezone_name": config.timezone_name() or _host_timezone(),
        "platform": platform.platform(terse=True),
        "python": sys.version.split()[0],
        "pid": os.getpid(),
        "boot_id": BOOT_ID,
        "home_dir": str(config.HOME_DIR),
        "config_dir": str(config.CONFIG_DIR),
        "sessions_dir": str(config.SESSIONS_DIR),
        "workspace_dir": str(config.workspace_dir()),
        # What an empty Settings field falls back to (the field's placeholder),
        # and whether MYAGENT_WORKSPACE pins it (field read-only).
        "workspace_default": str(config.WORKSPACE_DIR),
        "workspace_pinned": config.workspace_pinned(),
        "app_dir": str(config.APP_DIR),
        # The menu reads this endpoint on every page load (Settings ->
        # check_updates).
        "update_available": update_available(request.app),
    }


@router.get("/ready")
async def ready(request: Request):
    """Can this install actually answer a message right now?

    Separate from /health, which is a liveness probe and must stay instant.
    This one asks the same resolver the executor uses, so it reports exactly
    what the next turn will do — and warms its cache before the first message.
    """
    stores = request.app.state.stores
    try:
        cfg, note = await default_model.resolve_default(
            stores.models, config.settings.default_model_id)
    except ValueError as e:
        return {"ready": False, "model": None, "auto": False, "detail": str(e)}
    return {"ready": True, "model": cfg.name, "auto": bool(note), "detail": note}


@router.get("/problems")
async def problems(request: Request):
    """What is wrong with this install now, as an agent's self-check reads it
    (engine.health): the default model, the tools that keep failing."""
    return await health_report(request.app.state.stores.models,
                               request.app.state.tool_registry)


@router.get("/libraries")
async def libraries() -> list[dict]:
    """The optional pieces this server does without, one entry per capability
    (app.engine.libraries): ``{id, ready, missing, steps}``. A step is either a
    Python package this server can install itself or a command for the
    distribution's package manager."""
    return await asyncio.to_thread(library_state.catalog)


@router.post("/libraries/{library_id}/install")
async def install_library(library_id: str) -> dict:
    """Install the Python half of a capability in this process's venv. The
    answer carries what pip said and ``restart``: a module imported without its
    package stays without it until the server starts again."""
    try:
        done = await library_state.install(library_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    return {**done, "libraries": await asyncio.to_thread(library_state.catalog)}


@router.get("/activity")
async def activity(request: Request) -> list[dict]:
    """What each agent is doing right now, one entry per turn in flight:
    ``{session_id, agent_id, kind, source, since}``. ``kind`` is chat (web
    chat), job (background job), wake or task (autonomous wake, with or without
    a due task) or channel (a messaging channel, named by ``source``). An agent
    called inside another's turn is not listed: that turn is its caller's."""
    return turns_in_flight(request.app)


def turns_in_flight(app) -> list[dict]:
    """Every turn running now, one entry each: what a restart would cut."""
    live = getattr(app.state, "live", None)
    runs = {run["session_id"]: run for run in live.active()} if live else {}
    # A job's turn is a channel turn inside a live run, which already says it.
    return [*runs.values(), *(turn for turn in channel_turn.running()
                              if turn["session_id"] not in runs)]


@router.get("/settings")
async def get_settings():
    # Read config.settings live: update_settings rebinds it, so importing the
    # `settings` name directly would return a stale, pre-save snapshot.
    return config.settings.model_dump()


def _validated_workspace(raw: str) -> str:
    """The working directory as it will be stored: '' (= default) or an
    absolute, existing-or-creatable, writable directory. Created here so a
    typo is a 400 on save and not a tool failing on the next turn."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise HTTPException(status_code=400,
                            detail="The working folder must be an absolute path.")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise HTTPException(status_code=400,
                            detail="The working folder cannot be created.")
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise HTTPException(status_code=400,
                            detail="The working folder is not a writable directory.")
    return str(path)


@router.get("/browse")
async def browse(path: str = ""):
    """Subdirectories of `path` (default: the working directory), for the UI's
    folder picker. Folder names only, never file contents. Not confined to a
    root on purpose: whoever holds the API key already reaches the whole
    filesystem through the agents' shell tool, and the point is choosing a
    folder ANYWHERE."""
    if path.strip():
        base = Path(path.strip()).expanduser()
        if not base.is_absolute() or not base.is_dir():
            raise HTTPException(status_code=400,
                                detail="Not an absolute path to a directory.")
    else:
        # A workspace not created yet: start from its nearest existing parent.
        base = config.workspace_dir()
        while not base.is_dir() and base.parent != base:
            base = base.parent
    base = base.resolve()
    dirs, readable = [], True
    try:
        with os.scandir(base) as entries:
            for e in entries:
                if e.name.startswith("."):
                    continue
                # Per entry: one that cannot be stat'ed (EACCES on a
                # container's mount point, say) must not hide its siblings.
                try:
                    if e.is_dir(follow_symlinks=True):
                        dirs.append(e.name)
                except OSError:
                    continue
    except OSError:
        readable = False
    dirs.sort(key=str.lower)
    return {"path": str(base),
            "parent": str(base.parent) if base.parent != base else None,
            "home": str(Path.home()),
            "dirs": dirs,
            "readable": readable}


@router.put("/settings")
async def update_settings(new_settings: Settings, request: Request):
    # A remote embedder would send the CONTENT of every indexed document to a
    # third party, so it is refused rather than warned about. This is the
    # friendly half of the rule — the enforcing half is in
    # AgentExecutor.tool_env_overrides, which simply exports nothing for a
    # non-local model, so hand-editing settings.json cannot get around it.
    emb = new_settings.embedding_model_id
    if emb:
        raw = request.app.state.stores.models.get(emb) or {}
        if emb == embedding.LOCAL_ID and not raw:
            # The in-process backend: nothing to validate about a model that
            # does not exist as a config, but refuse if the package is missing
            # rather than accept a setting that can only ever do nothing.
            if not embedding.local_available():
                raise HTTPException(
                    status_code=400,
                    detail=("In-process embeddings need the optional "
                            "`fastembed` package. Install it with "
                            "`server/.venv/bin/pip install fastembed` (or "
                            "re-run install.sh and accept the optional "
                            "dependencies), then choose it again."))
            raw = None
        elif not raw:
            raise HTTPException(status_code=400,
                                detail=f"Unknown model '{emb}'")
        why = embedding.rejection_reason(raw) if raw else ""
        if why:
            raise HTTPException(
                status_code=400,
                detail=(f"'{raw.get('name') or emb}' cannot provide embeddings "
                        f"({why}). Register the embedder under Models with Kind = "
                        "Embedding; it must be local (Ollama or llama.cpp), because "
                        "indexing sends the CONTENTS of your documents to the "
                        "embedding endpoint, not just your question."))
    # The image generator has no such rule and that asymmetry is deliberate:
    # what leaves the machine is a sentence written to be turned into a picture,
    # not the user's documents, so remote is allowed (see app.engine.imagegen).
    # What is still refused is a setting that can only ever do nothing.
    img = new_settings.image_model_id
    if img:
        raw = request.app.state.stores.models.get(img) or {}
        if not raw:
            raise HTTPException(status_code=400, detail=f"Unknown model '{img}'")
        why = imagegen.rejection_reason(raw)
        if why:
            raise HTTPException(
                status_code=400,
                detail=(f"'{raw.get('name') or img}' cannot generate images "
                        f"({why}). Register the generator under Models with "
                        "Kind = Image."))
    # The demotion threshold is a fraction of the usable window. Below 0.5 the
    # payload is compressed on turns that fit comfortably, which throws away
    # context for nothing; above 0.95 there is no room left to land in and the
    # overflow it exists to prevent happens anyway.
    at = new_settings.context_compact_at
    if not (0.5 <= at <= 0.95):
        raise HTTPException(
            status_code=400,
            detail=(f"context_compact_at must be between 0.5 and 0.95 (got {at}): "
                    "below 0.5 it compresses turns that fit, above 0.95 there is "
                    "no room left to land in."))
    # Identity: trimmed, bounded, and the colour either a full #rrggbb or
    # empty. Normalised here rather than in the model so a hand-edited
    # settings.json with an odd value still loads — it just shows as-is until
    # the next save through the UI.
    name = (new_settings.instance_name or "").strip()
    if len(name) > INSTANCE_NAME_MAX:
        raise HTTPException(
            status_code=400,
            detail=(f"instance_name is too long ({len(name)} characters, max "
                    f"{INSTANCE_NAME_MAX}): it has to fit a navbar brand and a "
                    "browser tab."))
    color = (new_settings.instance_color or "").strip().lower()
    if color and not _HEX_COLOR.match(color):
        raise HTTPException(
            status_code=400,
            detail=(f"instance_color must be a #rrggbb colour or empty (got "
                    f"{color!r})."))
    # The working zone is checked HERE and not on the model: a name that this
    # machine does not know must not stop settings.json from loading, but it
    # must never get in through the UI either — a silent fallback to the host
    # zone is exactly the wrong date, delivered confidently.
    tz = (new_settings.timezone or "").strip()
    if not config.is_valid_timezone(tz):
        raise HTTPException(
            status_code=400,
            detail=(f"Unknown timezone {tz!r}. Use an IANA name such as "
                    "'Europe/Rome', or leave it empty to follow this machine."))
    # A voice name is only compared with the installed files, never joined to
    # a path: this keeps settings.json readable, it does not guard the disk.
    for lang, voice in new_settings.voices.items():
        if not re.fullmatch(r"[a-z]{2,3}", lang) or len(voice) > 100 \
                or voices.language_of(voice) != lang:
            raise HTTPException(
                status_code=400,
                detail=f"voices: {voice!r} is not a voice for the language {lang!r}.")
    new_settings.timezone = tz
    new_settings.workspace_dir = _validated_workspace(new_settings.workspace_dir)
    new_settings.instance_name = name
    new_settings.instance_color = color
    save_settings(new_settings)
    config.settings = new_settings
    # The default model and the backend URLs are exactly what the fallback
    # resolver keys on: choosing one here must take effect on the next turn.
    default_model.invalidate()
    return new_settings.model_dump()


# --- Debug trace --------------------------------------------------------------
# The switch lives in Settings (a plain bool on the Settings model, so PUT
# /settings already saves it); these three routes are what makes it USABLE:
# without a way to see the file's size, read it and clear it, "debug is on"
# tells the user nothing and leaves full chat content growing on disk unseen.


@router.get("/debug")
async def debug_status():
    """The switch, and both trace files. TWO of them because they answer
    different questions: debug.log is the turn's narrative, api.log.md is every
    model call verbatim — including the ones made outside a turn, like the
    classifier that picks which agent answers."""
    files = []
    for key, path in config.debug_files().items():
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        files.append({"key": key, "path": str(path), "size": size})
    return {"enabled": config.debug_enabled(),
            "max_bytes": config.DEBUG_MAX_BYTES, "files": files}


def _debug_file(key: str):
    path = config.debug_files().get(key)
    if path is None:
        raise HTTPException(status_code=404, detail=f"Unknown log '{key}'")
    return path


@router.get("/debug/log/{key}")
async def debug_log(key: str, tail: int = 400):
    """The last *tail* lines, newest last. A tail and not the whole file: these
    hold every prompt and every reply verbatim, and a 20 MB response would hang
    the browser that asked for it."""
    try:
        with open(_debug_file(key), "r", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return {"lines": [], "truncated": False, "total": 0}
    tail = max(1, min(int(tail or 400), 5000))
    return {"lines": [ln.rstrip("\n") for ln in lines[-tail:]],
            "truncated": len(lines) > tail, "total": len(lines)}


@router.delete("/debug/log/{key}")
async def debug_clear(key: str):
    """Empty one trace, rotated generation included. The point of the button is
    that these files hold full conversations: having turned tracing on to look
    at something, you need one click to not keep it."""
    path = _debug_file(key)
    for p in (path, path.with_suffix(path.suffix + ".1")):
        try:
            p.unlink(missing_ok=True)
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"Could not clear: {e}")
    return {"ok": True}


# --- API key -----------------------------------------------------------------
# The key is returned IN CLEAR, unlike every other stored secret (model API
# keys, MCP bearers, bot tokens — those are masked by routers/secrets.py). It is
# the opposite kind of secret: not a credential for a third party that the UI
# merely carries, but the credential of THIS server, which the caller has just
# presented to get here. Masking it would only stop the user from copying it to
# their phone, which is the whole reason to look at it. When no key is set there
# is nothing to leak and the API is open by definition.

@router.get("/api-key")
async def get_api_key():
    return config.api_key_status()


@router.get("/sandbox")
async def get_sandbox():
    """Whether Agent.sandbox can work here, for the agent form. ``api_key``
    is part of the answer: with the API open on loopback a sandboxed tool can
    still call it, so the form warns when the two do not go together."""
    reason = await sandbox.unavailable()
    return {"available": reason is None, "reason": reason,
            "api_key": bool(config.get_api_key())}


@router.put("/api-key")
async def set_api_key(req: ApiKeyUpdate):
    _require_editable()
    key = secrets_mod.token_hex(24) if req.generate else (req.key or "").strip()
    if not key:
        raise HTTPException(400, "Provide a key, or generate: true "
                                "(use DELETE to turn authentication off)")
    if len(key) < API_KEY_MIN_LEN:
        raise HTTPException(400, f"Key too short (minimum {API_KEY_MIN_LEN} characters)")
    if any(c.isspace() for c in key) or not key.isprintable():
        # It travels in an HTTP header and in a URL query parameter: whitespace
        # would be silently mangled by one or the other, so the key would work
        # in one client and 401 in the next.
        raise HTTPException(400, "Key must not contain spaces or control characters")
    config.set_api_key(key)
    return config.api_key_status()


@router.delete("/api-key")
async def delete_api_key():
    """Turn authentication off. The caller has the current key, so this is
    theirs to decide — but it leaves the whole API (agents, shell tools) open to
    anyone who can reach the port, hence the confirmation in the UI."""
    _require_editable()
    config.set_api_key("")
    return config.api_key_status()


def _require_editable() -> None:
    if not config.api_key_status()["editable"]:
        raise HTTPException(
            409,
            "The API key is pinned by the MYAGENT_API_KEY environment variable; "
            "unset it (e.g. in the systemd drop-in) to manage the key from here",
        )


# --- Restart ---------------------------------------------------------------- #

def can_restart(app) -> bool:
    """Only when started through main.py: under another runner (uvicorn's
    CLI, a test client) there is no server handle and nothing to re-exec."""
    return getattr(app.state, "server", None) is not None


def restart_status(request: Request) -> dict:
    """Whether this process can restart itself, and what a restart would cut."""
    return {
        "can_restart": can_restart(request.app),
        "active_runs": len(turns_in_flight(request.app)),
    }


class RestartReq(BaseModel):
    # Restart even while answers are being generated (they are cut).
    force: bool = False
    # Restart once no answer is being generated, the caller's own included.
    when_idle: bool = False


@router.post("/restart", status_code=202)
async def restart(request: Request, req: RestartReq | None = None):
    """Stop gracefully and start again in place (see the end of main.py).
    The caller waits for /system/info to report a new boot_id."""
    req = req or RestartReq()
    status = restart_status(request)
    if not status["can_restart"]:
        raise HTTPException(409, "This server cannot restart itself; restart it "
                                 "from the terminal or the service manager")
    if req.when_idle:
        restart_when_idle(request.app)
        return {"restarting": True, "waiting_for": status["active_runs"]}
    if status["active_runs"] and not req.force:
        raise HTTPException(409, f"{status['active_runs']} answer(s) are being "
                                 "generated; retry with force or when_idle")
    request_restart(request.app)
    return {"restarting": True, "waiting_for": 0}


# How often a restart waiting for the turns in flight looks again.
IDLE_POLL_SECONDS = 2.0


def restart_when_idle(app) -> None:
    """Restart as soon as no turn is running. The turn that asked for it (an
    agent applying a change to the code) gets to finish its answer, and so
    does every other. Asked twice, it still restarts once."""
    if getattr(app.state, "idle_restart", None) is not None:
        return

    async def wait() -> None:
        while turns_in_flight(app):
            await asyncio.sleep(IDLE_POLL_SECONDS)
        request_restart(app)

    app.state.idle_restart = asyncio.create_task(wait())


def request_restart(app) -> None:
    """Stop gracefully; main.py starts the server again in place. Only when
    restart_status says ``can_restart``."""
    app.state.restart_requested = True
    app.state.server.config.timeout_graceful_shutdown = RESTART_GRACE_SECONDS
    app.state.server.should_exit = True


# --- Updates from Settings -------------------------------------------------- #
#
# The work is update.sh's, in the git checkout the install came from
# (config.SOURCE_DIR): it compares with GitHub by ancestry, refuses to touch
# local work, and reinstalls. These routes only run it and report.

UPDATE_UNIT = "myagent-update"
UPDATE_CHECK_TIMEOUT = 90  # a git fetch over a slow link, not more
# update.sh exit codes: 2 = it would overwrite local work, 3 = this version
# changes the service unit, which only root can rewrite (--code-only).
UPDATE_BLOCKED, UPDATE_NEEDS_ROOT = 2, 3


def _own_service() -> tuple[str, str]:
    """("user" | "system", unit name) of the systemd service this process runs
    in, ("", "") outside one. Read from our own cgroup (".../user@1000.service/
    app.slice/myagent.service", "0::/system.slice/myagent.service"), not from
    what the install mode should have been."""
    try:
        cgroup = Path("/proc/self/cgroup").read_text().strip()
    except OSError:
        return "", ""
    if not cgroup.endswith(".service"):
        return "", ""
    name = cgroup.rsplit("/", 1)[-1]
    if "/user@" in cgroup:
        return "user", name
    if "/system.slice/" in cgroup:
        return "system", name
    return "", ""


def _update_command() -> str:
    """The command the page shows. The service account's unit is rewritten only
    by root, and update.sh under sudo runs git as the checkout's owner, so
    there it is `sudo ./update.sh`. A user's system unit (myagent-<user>) is
    reinstalled by install.sh run as that user, which takes sudo itself."""
    sudo = "sudo " if _own_service() == ("system", "myagent.service") else ""
    return f"cd {config.SOURCE_DIR} && {sudo}./update.sh"


def _install_way(app) -> tuple[str, str]:
    """How "install" runs from here, or why it cannot: (way, blocker), one of
    the two empty. The install must outlive the restart it causes.

    - "unit": a `systemctl --user` service. update.sh runs in a transient user
      unit of its own (`systemd-run --user`), outside the service's cgroup, and
      reinstalls and restarts the service, unit included.
    - "in_place": a system unit that runs as us, not as root (a service
      account, or a user without a systemd session). We can neither rewrite
      nor restart that unit, but we own the code: `update.sh --code-only`
      refreshes it as our child and the server restarts itself in place
      (os.execv keeps the pid and the cgroup). A version that changes the unit
      is refused, and the page shows the command.

    Root is never "in_place": its update would run code from a checkout that
    agents may have written to, as root, with no one looking."""
    src = config.SOURCE_DIR
    if not (src / "update.sh").is_file() or not (src / ".git").exists():
        return "", "no_checkout"
    try:
        if src.stat().st_uid != os.getuid():
            return "", "not_owner"
    except OSError:
        return "", "no_checkout"
    kind, _ = _own_service()
    if kind == "user":
        return ("unit", "") if shutil.which("systemd-run") else ("", "no_systemd_run")
    if kind == "system" and os.getuid() != 0 and can_restart(app):
        return "in_place", ""
    return "", "no_service"


async def _unit_active(unit: str) -> bool:
    if not shutil.which("systemctl"):
        return False
    proc = await asyncio.create_subprocess_exec(
        "systemctl", "--user", "is-active", "--quiet", unit,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    return await proc.wait() == 0


async def _update_running(app, way: str) -> bool:
    """An update under way: its user unit, or our child and the restart after
    it (until this process is gone, so a poll during the shutdown is not taken
    for an update that stopped)."""
    if way == "unit":
        return await _unit_active(UPDATE_UNIT)
    task = getattr(app.state, "update_task", None)
    return (task is not None and not task.done()) or getattr(app.state, "restart_requested", False)


def _update_exit() -> int | None:
    """The last update's exit code, None while it runs or if it never ended
    (killed, or the machine stopped)."""
    try:
        return int(config.UPDATE_EXIT_FILE.read_text())
    except (OSError, ValueError):
        return None


def _update_log_tail(limit: int = 6000) -> str:
    try:
        return config.UPDATE_LOG_FILE.read_text(errors="replace")[-limit:]
    except OSError:
        return ""


def _update_env() -> dict:
    # No terminal to ask for credentials: a prompt would hang until the timeout.
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


async def _check_update(app, way: str) -> dict:
    """`update.sh --check`, which fetches and changes nothing: {state, output,
    checked_at}. Kept as the last check (app.state.update_checked), so the page
    and the menu show it without fetching again."""
    # --code-only: told the way it would install, update.sh also says whether
    # the version in the checkout needs root (exit 3).
    args = ["--check", "--code-only"] if way == "in_place" else ["--check"]
    proc = await asyncio.create_subprocess_exec(
        "bash", "update.sh", *args, cwd=config.SOURCE_DIR, env=_update_env(),
        stdin=asyncio.subprocess.DEVNULL, start_new_session=True,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), UPDATE_CHECK_TIMEOUT)
        text = out.decode(errors="replace")
    except asyncio.TimeoutError:
        text = "timed out (network?)"
    finally:
        # Timed out, or the server stops during the startup check. The group:
        # the git fetch under update.sh is what hangs.
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
    if proc.returncode == UPDATE_BLOCKED:
        state = "blocked"
    elif proc.returncode == UPDATE_NEEDS_ROOT:
        state = "needs_root"
    elif proc.returncode != 0:
        state = "error"
    elif "would fast-forward" in text or "would redeploy" in text:
        state = "available"
    else:
        state = "up_to_date"
    app.state.update_checked = {"state": state, "output": text, "checked_at": now_iso()}
    return app.state.update_checked


def update_available(app) -> bool:
    """A newer version, as the last check found it. needs_root counts: the
    version is there, only the command to install it differs."""
    checked = getattr(app.state, "update_checked", None)
    return bool(checked) and checked["state"] in ("available", "needs_root")


def check_at_startup(app) -> asyncio.Task | None:
    """Settings -> check_updates: one check once the server is up, in the
    background. Not while the update that restarted us is still finishing
    (update.sh outlives the restart in a user unit)."""
    if not config.settings.check_updates:
        return None
    way, blocker = _install_way(app)
    if blocker == "no_checkout":
        return None

    async def check() -> None:
        try:
            if not await _update_running(app, way):
                await _check_update(app, way)
        except Exception:
            log.exception("checking for updates at startup failed")

    return asyncio.create_task(check())


@router.get("/update")
async def update_check(request: Request, check: bool = True):
    """Is there a newer version on GitHub? Runs `update.sh --check`.

    state: up_to_date | available | blocked (local commits or edits that the
    update would overwrite, so it refuses) | needs_root (the version changes
    the service unit, which only root can rewrite) | running | error |
    unsupported. With check=false nothing is run and state is running | idle:
    the cheap poll the page uses while an update is under way, ``last_exit``
    then saying how it ended (0 = installed), and ``last_check`` the last
    check's {state, output, checked_at} (at startup or from the page), or
    null."""
    app = request.app
    way, blocker = _install_way(app)
    result = {
        "source_dir": str(config.SOURCE_DIR),
        "command": _update_command(),
        "install_way": way,
        "install_blocker": blocker,
        "output": "",
        "last_log": _update_log_tail(),
        "last_exit": _update_exit(),
    }
    if blocker == "no_checkout":
        return {**result, "state": "unsupported"}
    if await _update_running(app, way):
        return {**result, "state": "running"}
    if not check:
        return {**result, "state": "idle", "last_check": getattr(app.state, "update_checked", None)}
    return {**result, **await _check_update(app, way)}


async def _update_in_place(app) -> None:
    """`update.sh --code-only` as our child, its output in the update log, then
    a restart in place once no answer is being generated. Not installed (exit
    non-zero): no restart, the log says why."""
    with open(config.UPDATE_LOG_FILE, "wb") as out:
        try:
            proc = await asyncio.create_subprocess_exec(
                "bash", "update.sh", "--code-only", cwd=config.SOURCE_DIR, env=_update_env(),
                stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=asyncio.subprocess.STDOUT)
        except OSError as error:
            out.write(f"could not start update.sh: {error}\n".encode())
            return
        code = await proc.wait()
    config.UPDATE_EXIT_FILE.write_text(str(code))
    if code == 0:
        restart_when_idle(app)
        await app.state.idle_restart


@router.post("/update", status_code=202)
async def update_install(request: Request):
    """Start the update and return at once: it restarts this service, so the
    caller polls GET /system/update until it no longer runs, then reads
    ``last_exit``. Its output goes to logs/update.log, its exit code to
    logs/update.exit. update.sh itself refuses to
    overwrite local work, so the worst case of a stale "available" is an update
    that stops and says why."""
    app = request.app
    way, blocker = _install_way(app)
    if blocker:
        raise HTTPException(409, f"Updating from here is not possible ({blocker}); "
                                 f"run: {_update_command()}")
    if await _update_running(app, way):
        raise HTTPException(409, "An update is already running")
    log = config.UPDATE_LOG_FILE
    log.parent.mkdir(parents=True, exist_ok=True)
    config.UPDATE_EXIT_FILE.unlink(missing_ok=True)
    if way == "in_place":
        app.state.update_task = asyncio.create_task(_update_in_place(app))
        return {"started": True}
    cmd = ["systemd-run", "--user", "--unit", UPDATE_UNIT, "--collect", "--quiet",
           f"--working-directory={config.SOURCE_DIR}", "-E", "GIT_TERMINAL_PROMPT=0"]
    if os.environ.get("MYAGENT_HOME"):
        # So the reinstall writes the same state root into the unit.
        cmd += ["-E", f"MYAGENT_HOME={os.environ['MYAGENT_HOME']}"]
    # The paths ride as $1 and $2, never inside the script text.
    cmd += ["/bin/bash", "-c", 'bash ./update.sh >"$1" 2>&1 </dev/null; echo $? >"$2"',
            "update", str(log), str(config.UPDATE_EXIT_FILE)]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        raise HTTPException(409, out.decode(errors="replace").strip()
                            or "could not start the update")
    return {"started": True}
