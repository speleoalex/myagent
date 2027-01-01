import hmac
import json
import logging
import os
import re
import shutil
import socket
import sys
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.models import Settings

# Directory layout (anchored by absolute paths, independent of the cwd):
#   <root>/server/            -> APP_DIR: the self-contained Python backend
#       app/  main.py  .venv/  requirements.txt  config/  tools/
#   <root>/ui/                -> the static frontend
# config.py is <root>/server/app/config.py, so APP_DIR is two levels up and the
# project root one more. The bundled seed templates (config/, tools/) live
# inside server/, so they are anchored to APP_DIR; the UI lives at the project
# root.
APP_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = APP_DIR.parent
# The git checkout this install was copied from, which is where update.sh
# lives: install.sh records it in the unit (MYAGENT_SOURCE_DIR), because the
# installed copy (~/myagent/bin) carries no .git and no update.sh. An in-place
# install (--dev, macOS) runs from the checkout itself, hence the fallback.
SOURCE_DIR = Path(os.environ.get("MYAGENT_SOURCE_DIR") or PROJECT_ROOT).expanduser()

# --------------------------------------------------------------------------- #
# Runtime layout — everything the user owns, under ONE root
#
# It all lives outside the app install dir, so a redeploy (rsync --delete) can
# never touch it. MYAGENT_HOME moves the whole tree with a single variable — a
# container, a second instance, a test run that must not see the real data —
# and each directory keeps its own override for the cases where just one of
# them belongs elsewhere (the library is the common one: it grows to tens of
# gigabytes and usually lives on another disk).
#
# This module is the ONLY place these paths are computed. Tools are
# subprocesses and used to re-derive them from $HOME, which silently made them
# read a different library than the one the UI was showing; they now receive
# the resolved values (see tool_env below).
# --------------------------------------------------------------------------- #
HOME_DIR = Path(
    os.environ.get("MYAGENT_HOME") or (Path.home() / "myagent")
).expanduser()


def _runtime_dir(var: str, name: str) -> Path:
    """``<MYAGENT_HOME>/<name>``, overridable with its own env var."""
    return Path(os.environ.get(var) or (HOME_DIR / name)).expanduser()


# User configuration (agents, models, settings). This is the small, precious
# directory to back up.
CONFIG_DIR = _runtime_dir("MYAGENT_CONFIG", "config")
SETTINGS_FILE = CONFIG_DIR / "settings.json"

# Defaults shipped inside the app. On first run (when CONFIG_DIR doesn't exist
# yet) the runtime config dir is seeded from here.
DEFAULT_CONFIG_DIR = APP_DIR / "config"

# Set to True by ensure_config_dir() when it seeds CONFIG_DIR from the defaults,
# so the entrypoint can log a clear first-run message.
CONFIG_SEEDED = False


def ensure_config_dir() -> Path:
    """On first run, initialize CONFIG_DIR from the app's bundled defaults.

    If CONFIG_DIR already exists it is left untouched (never overwrites user
    data). If the bundled defaults are missing, just creates an empty CONFIG_DIR.
    """
    global CONFIG_SEEDED
    if not CONFIG_DIR.exists():
        if DEFAULT_CONFIG_DIR.is_dir() and DEFAULT_CONFIG_DIR.resolve() != CONFIG_DIR.resolve():
            shutil.copytree(DEFAULT_CONFIG_DIR, CONFIG_DIR)
            CONFIG_SEEDED = True
            # copytree preserves the repo's file modes; settings.json may
            # later hold secrets (model API keys), so normalize it to the
            # same 0600 every save_settings() write uses.
            try:
                os.chmod(CONFIG_DIR / "settings.json", 0o600)
            except OSError:
                pass
        else:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return CONFIG_DIR

# MCP server definitions (one JSON file per server) and the cached tool
# catalogue discovered from them. Part of the config dir, so it rides
# MYAGENT_CONFIG and is covered by the same backup story.
MCP_DIR = CONFIG_DIR / "mcp"
MCP_CACHE_DIR = MCP_DIR / "cache"
# OAuth tokens, one file per server. NOT inside the server's own JSON: the
# manager reconnects when a server's config changes, and a token written into
# it would force a reconnect on every refresh. 0600 like every other secret.
MCP_TOKENS_DIR = MCP_DIR / "tokens"

# Server presets shipped with the app (one folder each: preset.json + icon),
# read in place and never copied, like the bundled tools, skills and readers.
DEFAULT_MCP_PRESETS_DIR = APP_DIR / "mcp-presets"

# Tools the user (or the AI itself) creates or edits. This dir is the OVERLAY
# on the bundled catalog: native tools are served straight from
# DEFAULT_TOOLS_DIR with no install step, editing one copies it here first
# (copy-on-write), and deleting the copy restores the original.
TOOLS_DIR = _runtime_dir("MYAGENT_TOOLS", "tools")

# Bundled native tool catalog shipped with the app (read-only underlay).
DEFAULT_TOOLS_DIR = APP_DIR / "tools"

# Skills: SKILL.md instructions the agent reads on demand (app/skills.py), with
# the SAME two-layer overlay as the tools and for the same reason: nothing is
# copied, and a user folder with the id of a bundled skill replaces it. Unlike
# TOOLS_DIR the user dir is never created: absent = no user skills.
DEFAULT_SKILLS_DIR = APP_DIR / "skills"
SKILLS_DIR = _runtime_dir("MYAGENT_SKILLS", "skills")

# Readers: what turns each file format into text for the `file_read` tool and the
# library (readers/readerkit.py). The same two-layer overlay again: a user
# folder with the name of a bundled reader replaces it, and an extension the
# user layer claims is its own. Never created here: absent = no user readers.
DEFAULT_READERS_DIR = APP_DIR / "readers"
READERS_DIR = _runtime_dir("MYAGENT_READERS", "readers")

# The app's own manual, shipped beside the code. A SKILL.md names it as
# {docs_dir} (app/skills.py): every install mode puts it somewhere else.
DOCS_DIR = PROJECT_ROOT / "docs"

# The face detector the picture masking paints over (engine/face_detect.py).
# Shipped, not downloaded like the PII models: it is 230 KB, and a masked chat
# has to cover a face with no network at all. The one file that lives in
# `server/models/`, which is code's neighbour on purpose — `app/models` is the
# Pydantic module and a directory of that name would shadow it.
FACE_MODEL = APP_DIR / "models" / "yunet.onnx"

# Restore points (app/restore_points.py): archives of the code, the user's
# tools and skills, and CONFIG_DIR. They hold every credential CONFIG_DIR
# holds, hence 0700 and a place in the sandbox's hidden folders.
RESTORE_DIR = _runtime_dir("MYAGENT_RESTORE", "restore")

def ensure_tools_dir() -> Path:
    """Make sure TOOLS_DIR exists. Nothing is seeded: the bundled catalog
    (DEFAULT_TOOLS_DIR) is served directly as the read-only underlay of the
    registry's overlay, and this dir only holds user/AI-created tools plus
    copy-on-write overrides of edited native tools."""
    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    return TOOLS_DIR


# Working directory for the agents' file operations. Relative paths used by
# file/shell tools resolve here (see ToolRegistry / AgentExecutor).
# This is the DEFAULT: read the live value through workspace_dir().
WORKSPACE_DIR = _runtime_dir("MYAGENT_WORKSPACE", "workspace")


def workspace_pinned() -> bool:
    """MYAGENT_WORKSPACE set = deployment pin: it wins over Settings, and the UI
    shows the field read-only (same precedence as the API key)."""
    return bool(os.environ.get("MYAGENT_WORKSPACE"))


def workspace_dir() -> Path:
    """The working directory in use right now: env pin, else Settings ->
    workspace_dir, else WORKSPACE_DIR. Resolved on every call like
    debug_enabled(): changing it from the UI must not need a restart."""
    if not workspace_pinned():
        custom = (getattr(settings, "workspace_dir", "") or "").strip()
        if custom:
            return Path(custom).expanduser()
    return WORKSPACE_DIR


def ensure_workspace() -> Path:
    """Create the working directory if it doesn't exist and return it."""
    ws = workspace_dir()
    ws.mkdir(parents=True, exist_ok=True)
    return ws


# Chat sessions live on disk (decoupled from the browser). One file per chat:
# the active chat is sessions/current.json; starting a new chat archives it
# into sessions/history/.
SESSIONS_DIR = _runtime_dir("MYAGENT_SESSIONS", "sessions")


def ensure_sessions() -> Path:
    """Create the sessions directory (and its history subdir)."""
    (SESSIONS_DIR / "history").mkdir(parents=True, exist_ok=True)
    return SESSIONS_DIR


# Agent avatars: one image per agent, named by its id. Alongside config/
# rather than inside it (a picture is not configuration and would bloat every
# backup of the small precious directory) and outside the workspace, so no
# agent tool can rewrite one. The FILE is the state: no field in the agent's
# JSON to go stale, and a cloned or imported agent cannot carry a pointer to
# somebody else's picture.
AVATARS_DIR = _runtime_dir("MYAGENT_AVATARS", "avatars")
# The native agents' pictures, under AVATARS_DIR like the tools' two layers:
# served in place, never copied, and a user picture with the same id wins.
# Not inside DEFAULT_CONFIG_DIR, which the first run copies wholesale.
DEFAULT_AVATARS_DIR = APP_DIR / "avatars"


# Per-agent long-term memory (memory.md + Markdown summary chunks). Written
# by the memory compactor and read by the memory_* tools; strictly one
# subdirectory per agent id.
MEMORY_DIR = _runtime_dir("MYAGENT_MEMORY", "memory")


def ensure_memory() -> Path:
    """Create the deep-memory directory if it doesn't exist and return it."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    return MEMORY_DIR


# Autonomy runtime state (event queues + per-agent scheduler state), one
# subdirectory per live agent.
AUTONOMY_DIR = _runtime_dir("MYAGENT_AUTONOMY", "autonomy")


def ensure_autonomy() -> Path:
    """Create the autonomy state directory if it doesn't exist and return it."""
    AUTONOMY_DIR.mkdir(parents=True, exist_ok=True)
    return AUTONOMY_DIR


# Optional plugins: one directory per plugin, each with a plugin.py exposing
# register(app) (see docs/PLUGINS.md and app/plugins.py).
#
# There is deliberately NO bundled underlay here, unlike TOOLS_DIR: a plugin
# shipped inside the app would be code for an optional online service sitting
# in an install that is meant to work offline. Plugins are installed
# separately, and an install without this directory is the normal case — the
# loader treats it as "no plugins", not as an error, so nothing creates it.
PLUGINS_DIR = _runtime_dir("MYAGENT_PLUGINS", "plugins")
# The catalog of installable packages (app/plugin_installer.py). Read from
# GitHub so entries published after this install show up; the copy shipped in
# the install dir is the offline fallback. The override is for a fork or a
# mirror on the local network.
PLUGIN_INDEX_FILE = APP_DIR / "plugins-index.json"
PLUGIN_INDEX_URL = os.environ.get("MYAGENT_PLUGIN_INDEX") or (
    "https://raw.githubusercontent.com/speleoalex/myagent/main/server/plugins-index.json"
)

# Offline knowledge for the library/* tools: ZIM archives plus the user's own
# documents. Placed by the user and only ever READ by the app, so nothing
# creates it. This is the directory most often pointed at another disk.
LIBRARY_DIR = _runtime_dir("MYAGENT_LIBRARY", "library")

# Derived data, safe to delete: currently the PDF text layers the library
# search extracts. Losing it costs one re-extraction, never information.
CACHE_DIR = _runtime_dir("MYAGENT_CACHE", "cache")
# Piper voices (<name>.onnx + <name>.onnx.json) the chat reads replies with.
# Downloaded models like the others in the cache: deleting one costs a fetch.
VOICES_DIR = CACHE_DIR / "voices"
# The in-process detectors of the privacy masking, one folder per model of
# engine/pii_ner.py's catalog.
PII_MODELS_DIR = CACHE_DIR / "models" / "pii"

# What a tool must remember from one run to the next (ids already seen, a
# cursor), one subfolder per tool, handed to it as MYAGENT_STATE_DIR. Not the
# workspace, which holds the user's files, and not the cache: deleting this
# makes a recurring tool report everything as new again.
STATE_DIR = _runtime_dir("MYAGENT_STATE", "state")

# Values of the settings a tool declares in the "config" block of its
# tool.json, one 0600 file per tool (they may be credentials). Under CONFIG_DIR
# because they are configuration, backed up with the rest of it.
TOOL_CONFIG_DIR = CONFIG_DIR / "tools"

# The privacy dictionary (values masked on their way to a model) and its
# switches: app.engine.privacy. 0600, like every file that names a person.
PRIVACY_FILE = CONFIG_DIR / "privacy.json"


# The port the API listens on. Defined here and not in main.py because the
# tools receive it too (tool_env below).
PORT = int(os.environ.get("MYAGENT_PORT") or 8888)


def tool_env() -> dict[str, str]:
    """Resolved runtime paths exported to every tool subprocess.

    A tool must never re-derive a path from ``$HOME``: the server may have been
    pointed elsewhere (MYAGENT_HOME, or a per-directory override) and the tool
    would then read a different library than the one the UI is showing. Passing
    the RESOLVED values keeps the fallbacks inside the tools for the one case
    they are meant for — running a tool by hand from a terminal.
    """
    return {
        "MYAGENT_HOME": str(HOME_DIR),
        "MYAGENT_LIBRARY": str(LIBRARY_DIR),
        "MYAGENT_CACHE": str(CACHE_DIR),
        "MYAGENT_READERS": str(READERS_DIR),
        # Not a path: http_request refuses this server's own API by it.
        "MYAGENT_PORT": str(PORT),
    }


# A channel (connector) session is one perpetual file — unlike web chats it is
# never rotated by "new chat", and since it records the same full format
# (traces, attachments) it would grow without bound. Once the file exceeds
# this size, the session is archived into the web history and restarted with
# the same compact LLM conversation (the bot keeps its context).
CHANNEL_ROTATE_BYTES = int(
    os.environ.get("MYAGENT_CHANNEL_ROTATE_BYTES") or 2 * 1024 * 1024
)


# Where this server listens, and the names it answers to. Both live here
# because two decisions depend on them and neither may guess: whether an
# unreadable key file means "lock the door" (off loopback) or "let the user
# back into their own machine" (loopback), and whether a request's Host is one
# this server answers to.
#
# The Host check is the DNS-rebinding defense. A page served from evil.example
# can point its own name at 127.0.0.1; the browser then sends `Host:
# evil.example` here, and the request is same-origin from the browser's point
# of view, so Origin/Referer cannot tell it apart from a local one. Only a list
# of names this server knows can.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _uvicorn_host() -> str:
    """``--host`` as typed on uvicorn's command line, when it was started so."""
    argv = sys.argv[1:]
    for i, arg in enumerate(argv):
        if arg == "--host" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--host="):
            return arg.partition("=")[2]
    return ""


def bind_host() -> str:
    """The address this server was actually started on.

    MYAGENT_HOST first (what main.py binds and what install.sh writes into the
    unit), then uvicorn's own ``--host``: `uvicorn server.main:app --host
    0.0.0.0` bypasses main.py entirely, and reading only the variable made the
    install guard below believe such a server was on loopback."""
    return (os.environ.get("MYAGENT_HOST") or _uvicorn_host() or "127.0.0.1").strip()


def bound_off_loopback() -> bool:
    """Whether anything but this machine can reach the port."""
    return bind_host().strip("[]").lower() not in ("",) + LOOPBACK_HOSTS


# Names this server answers to besides the loopback ones: a LAN address, a
# reverse proxy's public name (Caddy, nginx), a container's host name. Comma
# separated; "*" accepts any. A proxy forwards the Host the browser sent, so
# an install behind one must list that name here.
ALLOWED_HOSTS = [
    h.strip() for h in os.environ.get("MYAGENT_ALLOWED_HOSTS", "").split(",")
    if h.strip()
]
# The machine's own name, long and short form: reached by name on loopback, the
# usual way on a desktop. Not attacker-controlled — it is what `hostname` says.
_MACHINE_NAMES = {n.strip("[]").rstrip(".") for n in (
    socket.gethostname().lower(),
    socket.gethostname().lower().partition(".")[0])}


def api_key_matches(candidate: str) -> bool:
    """Whether ``candidate`` opens the API: always, with no key set."""
    key = get_api_key()
    return not key or hmac.compare_digest(candidate.encode(), key.encode())


def host_allowed(host_header: str) -> bool:
    """Whether a request carrying this ``Host`` may be answered at all."""
    host = (host_header or "").strip().lower().rstrip(".")
    if not host:
        return False
    # A port is not part of the name; an IPv6 literal keeps its brackets.
    if host.startswith("["):
        host = host.partition("]")[0] + "]"
    elif host.count(":") == 1:
        host = host.partition(":")[0]
    host = host.strip("[]")
    names = {h.strip("[]").rstrip(".") for h in
             (n.lower() for n in ALLOWED_HOSTS + list(LOOPBACK_HOSTS))}
    if "*" in names or host in names or host in _MACHINE_NAMES:
        return True
    bind = bind_host().strip("[]").lower().rstrip(".")
    # Bound to every interface with no list given: there is no sensible default
    # (this machine's addresses are not knowable here) and the server is
    # reachable directly anyway, so rebinding adds nothing an attacker did not
    # already have. A key is what closes that install.
    if not ALLOWED_HOSTS and bind in ("0.0.0.0", "::"):
        return True
    return bool(bind) and host == bind


# Optional API key protecting the whole /api surface. Empty (default) = no
# authentication — fine for a private localhost install. When set, every /api
# request must present it, either as "Authorization: Bearer <key>" or as an
# "api_key" query parameter (usable in plain GET links and by clients that
# cannot set headers). The web UI accepts ?api_key=... in the page URL once
# and stores it locally.
#
# TWO sources, because they answer different needs: MYAGENT_API_KEY is the
# deployment-level pin (systemd drop-in, container env, read-only install) and
# CONFIG_DIR/api_key is the runtime one, so the key can be created, rotated or
# removed from the UI — no sudo, no restart (a restart would kill in-flight
# turns), and it survives redeploys like the rest of CONFIG_DIR. The env var
# WINS when set: whoever launched the process must be able to fix the
# credential, and an API call that could overwrite it would be a way around
# that decision — hence api_key_status()["editable"], which the UI honors by
# showing the field read-only instead of offering a button that would 409.
API_KEY_ENV = os.environ.get("MYAGENT_API_KEY", "")
API_KEY_FILE = CONFIG_DIR / "api_key"

# (mtime_ns, key) of the last read file, so the gate can resolve the key on
# EVERY request without a read per request. Invalidated explicitly by
# set_api_key(): mtime has finite resolution and two rotations inside one tick
# would otherwise keep serving the old key.
_api_key_cache: tuple[int, str] | None = None

# A value nobody holds. The gate compares against it when the key file exists
# but cannot be read on a server reachable from the network: refusing every
# request is the only safe answer there, and an empty string would instead open
# the API. On loopback the old choice stands (fail open), because the user
# would otherwise be locked out of their own machine with no way back in.
_UNREADABLE_KEY = "unreadable-" + uuid.uuid4().hex


def get_api_key() -> str:
    """The key the gate must compare against, right now ("" = no auth)."""
    global _api_key_cache
    if API_KEY_ENV:
        return API_KEY_ENV
    try:
        mtime = API_KEY_FILE.stat().st_mtime_ns
    except OSError:
        _api_key_cache = None
        return ""
    cached = _api_key_cache
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        key = API_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError as e:
        if bound_off_loopback():
            logging.getLogger(__name__).error(
                "api_key file unreadable (%s): every /api request is refused "
                "on %s until it is readable again", e, bind_host())
            return _UNREADABLE_KEY
        logging.getLogger(__name__).warning(
            "api_key file unreadable (%s): API left unauthenticated", e)
        return ""
    _api_key_cache = (mtime, key)
    return key


def set_api_key(key: str) -> str:
    """Store (or, with an empty key, remove) the runtime API key. Returns it."""
    global _api_key_cache
    key = (key or "").strip()
    ensure_config_dir()
    if key:
        # 0600 from the moment it exists: O_CREAT's mode only applies when the
        # file is created, so chmod covers a pre-existing looser one too.
        fd = os.open(API_KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key + "\n")
        os.chmod(API_KEY_FILE, 0o600)
    else:
        API_KEY_FILE.unlink(missing_ok=True)
    _api_key_cache = None
    return key


def api_key_status() -> dict:
    """What the UI needs to render the key box: value, origin, editability."""
    key = get_api_key()
    return {
        "key": key,
        "configured": bool(key),
        "source": "env" if API_KEY_ENV else ("file" if key else None),
        "editable": not API_KEY_ENV,
        "env_var": "MYAGENT_API_KEY",
    }

# Browser origins allowed to call the API cross-origin (CORS), for when the
# static UI is hosted by another web server (Apache, nginx — it is plain HTML)
# and pointed back at this API via Settings → "MyAgent server". Comma-separated
# origins, e.g. "https://intranet.example.com,http://pc2:8080"; "*" allows any.
# Empty (default) adds no CORS layer at all: same-origin only, today's
# behavior. Non-browser clients (curl, connectors) are never affected — CORS
# is a browser rule, not authentication; that is what MYAGENT_API_KEY is for.
CORS_ORIGINS = [
    o.strip()
    for o in os.environ.get("MYAGENT_CORS_ORIGINS", "").split(",")
    if o.strip()
]

# Verbose per-iteration executor tracing (the complete payload sent to the LLM,
# the tool schemas, every tool result, dedup decisions). Off by default: it
# writes full chat content to disk, so it is opt-in and lands under the user's
# home rather than /tmp, which is world-readable. Path: MYAGENT_DEBUG_FILE.
#
# ONE source: settings.json `debug`, owned by Settings → Debug trace. There is
# deliberately no environment override — the switch is a development aid you
# reach for mid-incident, and a second way to set it only creates the question
# "why is it on when the UI says off".
#
# Resolved on EVERY call, never cached at import: a debug switch that needs a
# restart is useless exactly when you want it.
def debug_enabled() -> bool:
    """Whether executor tracing is on right now."""
    return bool(getattr(settings, "debug", False))


# settings.json `ai_marking` (Settings → AI-generated marking): file_write
# marks the HTML pages it writes. Resolved on every call, like debug_enabled().
AI_MARKING = '<meta name="generator" content="MyAgent — AI-generated content">'


def ai_marking_enabled() -> bool:
    return bool(getattr(settings, "ai_marking", False))


# The zone an agent works in. Two levels, both opt-in, resolved in this order:
#   agent.timezone  -> settings.timezone  -> the machine's zone
# and it exists because the machine's zone is an accident of where the server
# was installed, not a statement about who uses it. The production node runs on
# Etc/UTC; the people it answers are on Europe/Rome. Between 22:00 and midnight
# their "today" and the server's "today" are different days, so an agent told
# the host date would file yesterday's report and never mention the doubt.
#
# Per-agent rather than per-install alone because one install serves agents that
# do not share a clock: an assistant answering an Italian team and a scheduled
# job reporting to a US account want different answers to "yesterday".
#
# Resolved on EVERY call like debug_enabled(), never cached: settings change
# from the UI without a restart, and a clock that needs one is the bug.
def timezone_name(preferred: str = "") -> str:
    """The configured zone name, '' when nothing is set (= the machine's)."""
    return (preferred or getattr(settings, "timezone", "") or "").strip()


def is_valid_timezone(name: str) -> bool:
    """Whether the IANA zone name exists on THIS machine. Empty is valid: it
    means 'the machine's zone', which is the default, not a missing value."""
    if not name or not name.strip():
        return True
    try:
        ZoneInfo(name.strip())
        return True
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False


def now_in_timezone(preferred: str = "") -> datetime:
    """An AWARE 'now' in the resolved zone — the single definition of what time
    it is for an agent.

    Aware and never naive: %Z on a naive datetime prints nothing, and an hour
    with no zone beside it is worse than no hour at all. A name that does not
    resolve (a zone removed from the system, a hand-edited config) degrades to
    the machine's zone rather than raising: a bad string in a config file must
    not take the turn down with it — the save path is what rejects those.
    """
    name = timezone_name(preferred)
    if name:
        try:
            return datetime.now(ZoneInfo(name))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            logging.getLogger(__name__).warning(
                "Unknown timezone %r: falling back to the system zone", name)
    # astimezone() attaches the SYSTEM zone to a naive now().
    return datetime.now().astimezone()


def now_local() -> datetime:
    """The clock of every stored timestamp: naive, in the installation's zone
    (settings.timezone, else the machine's).

    Naive because they are compared as now_iso() strings. In the installation's
    zone, not the machine's, because a cron "0 8 * * *" or an `at` an agent
    writes means 08:00 where its people are: on a node kept on Etc/UTC the
    machine's clock ran every task an hour or two late, and the UI showed those
    hours as local ones."""
    return now_in_timezone().replace(tzinfo=None)


DEBUG_LOG_FILE = Path(
    os.environ.get("MYAGENT_DEBUG_FILE") or (HOME_DIR / "logs" / "debug.log")
).expanduser()
# The raw model calls go to their OWN file. One switch turns both on, but the
# two answer different questions: debug.log is the turn's narrative (which
# iteration, which tool, which decision), api.log.md is every request payload and
# reply verbatim — including the calls made OUTSIDE a turn, like the classifier
# that picks which agent answers. Interleaved they drowned each other.
API_LOG_FILE = DEBUG_LOG_FILE.with_name("api.log.md")
# Output of the last update started from Settings. Overwritten by each run:
# it answers "how did the update go", not "what happened last month".
UPDATE_LOG_FILE = HOME_DIR / "logs" / "update.log"
# Its exit code, written when it ends: how the page following it knows it
# installed, even one opened in the middle of it.
UPDATE_EXIT_FILE = UPDATE_LOG_FILE.with_name("update.exit")
PLUGIN_LOG_FILE = HOME_DIR / "logs" / "plugins.log"

# A trace file truncated every turn cannot answer "what did it do an hour ago",
# which is most of what tracing is for. It APPENDS, and over this size keeps
# its newest half. A constant, not a knob: nobody tunes this, and a trace is
# not an archive.
DEBUG_MAX_BYTES = 10 * 1024 * 1024


def ensure_debug_dir() -> None:
    """The executor's debug writes are wrapped in try/except and would fail
    silently, so the directory is created before the first one."""
    try:
        DEBUG_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def trim_debug_log(path: Path) -> int:
    """Keep a trace bounded: over DEBUG_MAX_BYTES only its newest half stays,
    from the first whole entry. No older copy: these hold full chat content
    nobody should keep by accident. Returns the size of the file now."""
    size = path.stat().st_size if path.exists() else 0
    if size <= DEBUG_MAX_BYTES:
        return size
    with open(path, "rb") as f:
        f.seek(size - DEBUG_MAX_BYTES // 2)
        tail = f.read()
    # A turn of debug.log, a call of api.log.md; else the next whole line.
    start = re.search(rb"\n(?=## |=== )", tail) or re.search(rb"\n", tail)
    if start:
        tail = tail[start.end():]
    part = path.with_suffix(path.suffix + ".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(tail)
    os.replace(part, path)
    # The previous generation that versions before 2027-01 kept.
    path.with_suffix(path.suffix + ".1").unlink(missing_ok=True)
    return len(tail)


def debug_files() -> dict[str, Path]:
    """The trace files, by the key the UI and the routes address them with."""
    return {"debug": DEBUG_LOG_FILE, "api": API_LOG_FILE}


def load_settings() -> Settings:
    """Load settings, degrading to defaults on ANY problem. This runs at
    import time: a truncated/corrupt settings.json must never keep the whole
    server from booting (every other JSON reader in the app is tolerant)."""
    if SETTINGS_FILE.exists():
        try:
            with open(SETTINGS_FILE) as f:
                return Settings(**json.load(f))
        except Exception as e:
            logging.getLogger(__name__).warning(
                "settings.json unreadable (%s): starting with defaults", e)
    return Settings()


def save_settings(s: Settings) -> None:
    # Atomic + 0600, like JsonStore: settings may hold model API keys,
    # and a crash mid-write must not leave a truncated file behind.
    # Imported here so config keeps zero app imports at module-load time
    # (everything imports config first; a future storage->config import
    # must not become a cycle).
    from app.storage.sessions import write_json
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_json(SETTINGS_FILE, s.model_dump(), mode=0o600)


def reload_settings() -> Settings:
    """Re-read settings.json into the module global and return it.

    Callers always read ``config.settings`` as an attribute at call time (never
    ``from app.config import settings``), so rebinding it here is visible
    everywhere — the same mechanism routers/system.py uses when the user saves
    new settings.
    """
    global settings
    settings = load_settings()
    return settings


# Whatever is on disk right now. The config dir is deliberately NOT seeded at
# import: importing this module must never write to the user's home, or a
# script that only wants to print a path (or a test that forgot to point
# MYAGENT_HOME at a temp dir) would create and seed a whole runtime tree as a
# side effect. The entrypoint does it explicitly — server/main.py calls
# ensure_config_dir() and then reload_settings(), which is what makes the
# freshly seeded settings.json take effect on a first run.
settings = load_settings()
