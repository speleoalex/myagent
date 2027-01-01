import asyncio
import base64
import functools
import logging
import mimetypes
import os
import re
import sys
from contextlib import asynccontextmanager

import boot_guard

if __name__ == "__main__":
    # Before anything of `app` is imported: the code on trial may be what
    # breaks the import, and the guard is what puts the old code back.
    boot_guard.guard()

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from app import config
from app.config import (
    APP_DIR,
    PROJECT_ROOT,
    CONFIG_DIR,
    DEFAULT_CONFIG_DIR,
    CACHE_DIR,
    MCP_CACHE_DIR,
    MCP_DIR,
    TOOLS_DIR,
    DEFAULT_TOOLS_DIR,
    SESSIONS_DIR,
    MEMORY_DIR,
    AUTONOMY_DIR,
    ensure_tools_dir,
    ensure_workspace,
    ensure_sessions,
    ensure_memory,
    ensure_autonomy,
)
from app.engine.autonomy import AutonomyService, migrate_live_switch
from app.engine.jobs import JobRunner
from app.engine.index_service import IndexService
from app.engine.executor import Stores
from app.engine.device_tools import DeviceCalls, remote_devices
from app.engine.live import LiveRunManager
from app.engine.presence import Presence
from app.mcp.manager import McpManager
from app.skills import ensure_skills_dir
from app.storage.store import JsonStore
from app.storage.archived_chats import ArchivedChats
from app.storage.sessions import SessionStore
from app.storage.channel_sessions import NamedSessionStore
from app.storage.memory import MemoryStore
from app.storage.tasks import TaskStore
from app.tools.registry import ToolRegistry
from app.tools.code_tools import manage_code_handler
from app.tools.integration_tools import manage_addons_handler, manage_mcp_handler
from app.tools.conversation_tools import recall_conversation_handler
from app.tools.notify_tools import notify_agent_owner, notify_user_handler
from app.tools.task_tools import autonomy_control_handler, manage_tasks_handler
from app.tools.delegation_tools import call_agent_handler, recall_delegation_handler
from app.tools.activate_tools import activate_tools_handler
from app.tools.notify_recipients import notify_targets
from app.tools.memory_tools import (
    memory_search_handler,
    memory_read_handler,
    memory_note_handler,
)
from app.icon_tint import icon_bytes
from app.plugins import load_plugins, start_plugins, stop_plugins
from app.routers import (addons, agents, tools, llm_models, chat, mcp, system, sessions,
                         autonomy, browser, files, index, memory, plugins,
                         presence as presence_router,
                         privacy as privacy_router, readers as readers_router,
                         restore, skills, tasks, voices as voices_router, webdav)
from app.engine import privacy
from app.storage.attachments import prune_views, remove_orphan_chat_files

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("myagent")

# How long shutdown waits for MCP connections to close. A hung server must not
# wedge `systemctl restart`.
MCP_SHUTDOWN_TIMEOUT = float(os.environ.get("MYAGENT_MCP_SHUTDOWN_TIMEOUT", "10"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: launch the autonomy scheduler (its loop must live inside the
    running event loop). Shutdown: stop in-flight wakes, then the MCP servers
    (stdio ones are child processes). Everything else is still wired at import
    time below; app.state is read here at call time, so startup ordering is
    unaffected.
    """
    app.state.autonomy.start()
    # Builds the semantic indexes the search tools ask for, and only those:
    # it scans one directory for request files and does nothing when there are
    # none, so an install that never uses semantic search never starts a run.
    app.state.index.start()
    # Plugins start last and stop first: they are PRODUCERS of agent turns (an
    # inbound message drives the executor and may schedule a wake), so the
    # engines they feed must be up before them and still up while they drain.
    await start_plugins(app)
    # Started this far: a change to the code on trial survives the boot guard.
    trial_watch = restore.watch_trial(app)
    update_check = system.check_at_startup(app)
    yield
    trial_watch.cancel()
    if update_check:
        update_check.cancel()
    await stop_plugins(app)
    try:
        await app.state.autonomy.aclose()
    except Exception as e:
        log.warning("Autonomy shutdown did not complete cleanly: %s", e)
    try:
        # An indexer is a child process: it must not outlive us. Its work is
        # committed one file at a time, so being cut off costs nothing.
        await app.state.index.aclose()
    except Exception as e:
        log.warning("Index service shutdown did not complete cleanly: %s", e)
    manager = getattr(app.state, "mcp", None)
    if manager is not None:
        try:
            await asyncio.wait_for(manager.aclose(), timeout=MCP_SHUTDOWN_TIMEOUT)
        except Exception as e:
            log.warning("MCP shutdown did not complete cleanly: %s", e)


app = FastAPI(title="MyAgent", version="0.1.0", lifespan=lifespan)

# API paths that carry their OWN authentication (e.g. the connectors plugin's
# device inbound, gated by a per-binding shared key): the global API-key
# middleware skips them. A plugin adds its prefix in register(); the set is
# read at request time, so registration order does not matter. INVARIANT: a
# prefix listed here MUST enforce its own credential — this is an auth
# handoff, never an auth exemption.
app.state.self_authenticated_prefixes = {
    # The OAuth callback is a browser navigation and cannot carry the key: its
    # credential is the `state` this server generated and holds in memory
    # (app/mcp/manager.py). Nothing else is mounted under this prefix, so the
    # startswith match below exempts this one route and 404s everything else.
    "/api/mcp/oauth/callback",
}

# Optional API-key gate. When a key is set, it protects the API and the OpenAPI
# docs; the static UI stays public (it holds no data — it prompts for the key on
# the first 401). The key is accepted as a Bearer header, as an ?api_key=
# query parameter (for plain GET links and header-less clients), or as HTTP
# Basic's password (WebDAV clients speak nothing else).
#
# Registered UNCONDITIONALLY, and the key is resolved per request
# (config.get_api_key(), mtime-cached): the key can be created, rotated or
# removed at runtime from Settings, and middleware cannot be added once the app
# is serving. No key = every request passes, i.e. today's open localhost install.
def _presented_key(request: Request) -> str:
    """The key this request carries, in whichever of the three forms."""
    auth = request.headers.get("authorization", "")
    lowered = auth.lower()
    if lowered.startswith("bearer "):
        return auth[7:]
    if lowered.startswith("basic "):
        # WebDAV clients (Finder, Windows' redirector, davfs2) have no other
        # scheme: the username is ignored, the password is the key. Base64 is
        # not encryption — the Files page says to use TLS off loopback.
        try:
            _user, _, password = base64.b64decode(auth[6:]).decode(
                "utf-8", "replace").partition(":")
            return password
        except ValueError:
            return ""
    return request.query_params.get("api_key", "")


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") or path in ("/docs", "/redoc", "/openapi.json"):
        self_auth = getattr(app.state, "self_authenticated_prefixes", ())
        if not any(path.startswith(p) for p in self_auth):
            if not config.api_key_matches(_presented_key(request)):
                # A WebDAV client only retries with credentials after a
                # challenge; the API's own callers get just the reason.
                challenge = ({"WWW-Authenticate": 'Basic realm="MyAgent"'}
                             if path.startswith("/api/webdav") else None)
                return JSONResponse({"detail": "Invalid or missing API key"},
                                    status_code=401, headers=challenge)
    return await call_next(request)

# The ?api_key= form exists for what cannot send a header — an <img> or a
# download link in the UI — and the access log printed every one of those URLs
# whole: on the Orin, 2026-12-03, the journal held the key in clear 155 times in
# one day, readable by anyone who can read the logs.
_API_KEY_IN_URL = re.compile(r"(api_key=)[^&\s\"]+")
# The OAuth callback carries the authorization code and the state in its query,
# and the access log prints the whole URL: a code is single-use and short-lived,
# but it is still a credential in the journal.
_OAUTH_PARAMS = re.compile(r"((?:code|state)=)[^&\s\"]+")


def _redact_secrets(record: logging.LogRecord) -> bool:
    """Mask credentials in an access-log line; never drops the line."""
    if isinstance(record.args, tuple):
        record.args = tuple(
            _OAUTH_PARAMS.sub(r"\1***", _API_KEY_IN_URL.sub(r"\1***", a))
            if isinstance(a, str) else a
            for a in record.args)
    return True


# The access log is a second place the key shows up, because the UI appends it
# to image and download URLs. The filter is attached HERE, at module level, and
# not only under __main__: `uvicorn server.main:app` (which the install guard
# now detects, see config.bind_host) configures the same access logger, and a
# key in the journal is a key in the journal whichever way the process started.
logging.getLogger("uvicorn.access").addFilter(_redact_secrets)


@app.middleware("http")
async def require_known_host(request: Request, call_next):
    """Answer only the names this server was installed under.

    The DNS-rebinding defense (config.host_allowed): a page can resolve its own
    name to 127.0.0.1, and the browser then sends ``Host: that-name`` — a
    same-origin request it will happily make and read. Nothing else in the
    request distinguishes it, so the name is the check. Registered after the
    key gate on purpose: the last middleware added is the outermost, and an
    unknown name should not even reach the key comparison."""
    if not config.host_allowed(request.headers.get("host", "")):
        return JSONResponse(
            {"detail": "Unknown Host. Add this server's name to "
                       "MYAGENT_ALLOWED_HOSTS if it is served behind a proxy."},
            status_code=403)
    return await call_next(request)


# The UI is static HTML and holds no data, but it keeps the API key in
# localStorage. One policy for the whole shell, so a future page cannot be the
# one that forgot it: scripts and styles only from this origin (nothing is
# inlined in index.html), images also data:/blob: (favicon, previews), the API
# of a "MyAgent server" hosted elsewhere (Settings) is http/https and ws/wss, the
# extension's side panel frames the UI from chrome-extension:// or moz-extension://,
# the VS Code extension from a webview. Every ancestor counts, so its window
# (vscode-file://) is named too. No web page can have any of these schemes.
_SHELL_CSP = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "media-src 'self' blob:",
    "connect-src 'self' http: https: ws: wss:",
    "frame-src 'self'",
    "worker-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'self' chrome-extension: moz-extension: vscode-webview: vscode-file:",
))


@app.middleware("http")
async def shell_headers(request: Request, call_next):
    """Security headers on everything that is not the API.

    ``/api/files`` sets its own CSP (``sandbox allow-scripts``, an opaque
    origin for generated pages) and must keep it: setdefault, never overwrite,
    and the API is skipped anyway."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers.setdefault("Content-Security-Policy", _SHELL_CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
    return response


# Compression for everything the server sends: index.html pulls ~2 MB of
# HTML, CSS and JS on a first load (and again after a release, when the ?v=
# stamps move), which is ~360 KB gzipped — the largest single saving in the
# frontend. Registered BEFORE CORS so that CORS stays the outermost layer (the
# last one added is), because a preflight OPTIONS must be answered before any
# other layer looks at it. Level 6 rather than the default 9 because it costs a
# fraction of the CPU for a percent of size.
class _GZip(GZipMiddleware):
    """GZipMiddleware that leaves partial content alone.

    A 206 promises, in Content-Range, a slice of the plain bytes; compressing
    the slice makes that promise false and breaks seeking in a video or
    resuming a download (verified: `Range: bytes=0-99` came back gzipped).
    A request that asks for a range is answered by the identity path, which is
    what the middleware does anyway for a client that cannot decode gzip.
    text/event-stream is already left alone by the middleware itself, so the
    chat's stream is never buffered."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and any(k.lower() == b"range" for k, _ in scope["headers"]):
            scope = dict(scope, headers=[(k, v) for k, v in scope["headers"]
                                         if k.lower() != b"accept-encoding"])
        await super().__call__(scope, receive, send)


app.add_middleware(_GZip, minimum_size=1024, compresslevel=6)

# Optional CORS consent (MYAGENT_CORS_ORIGINS) for a UI hosted off this server:
# the frontend is static HTML, so Apache/nginx can carry it and point back here
# (Settings → "MyAgent server"), but the browser only allows that cross-origin
# traffic if we say so. Unset = no CORS layer, same-origin only. Added AFTER the
# API-key middleware on purpose: Starlette runs the last-added middleware
# OUTERMOST, and the preflight OPTIONS carries no Authorization header — the
# key check would 401 it before CORS could answer. allow_headers covers the
# Bearer header, so key auth and CORS compose.
if config.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    log.info("CORS enabled for origins: %s", ", ".join(config.CORS_ORIGINS))

# Seed the config dir from the bundled defaults on first run, then re-read the
# settings the seed just wrote. Done HERE rather than as an import side effect
# of app.config: importing that module must not write to the user's home.
# CONFIG_SEEDED is read through the module (not imported by value) because it
# is only set by the call on the line above.
config.ensure_config_dir()
config.reload_settings()
if config.CONFIG_SEEDED:
    log.info("Initialized config directory %s from defaults (%s)", CONFIG_DIR, DEFAULT_CONFIG_DIR)
else:
    log.info("Config directory: %s", CONFIG_DIR)
# Per-agent long-term memory (memory.md + Markdown chunks). Opt-in per agent
# via Agent.memory_enabled — nothing is written for agents that don't enable it.
ensure_memory()
log.info("Memory directory: %s", MEMORY_DIR)
memory_store = MemoryStore(MEMORY_DIR)

stores = Stores(
    agents=JsonStore(CONFIG_DIR / "agents"),
    models=JsonStore(CONFIG_DIR / "models"),
    memory=memory_store,
)

# Working directory for agent file operations (created under the user's home)
ensure_workspace()
log.info("Agent working directory: %s", config.workspace_dir())

# Initialize tool registry: the bundled catalog (read-only, always present)
# overlaid by the user dir, which holds custom tools and copy-on-write
# overrides of edited native tools — those survive redeploys.
ensure_tools_dir()
# The user layer of the skills, beside the tools' (app/skills.py): created, never seeded.
ensure_skills_dir()
log.info("Tools: user dir %s over bundled catalog %s", TOOLS_DIR, DEFAULT_TOOLS_DIR)
tool_registry = ToolRegistry(TOOLS_DIR, workdir=config.workspace_dir, app_dir=APP_DIR,
                             bundled_dir=DEFAULT_TOOLS_DIR,
                             tool_env=config.tool_env(), state_dir=config.STATE_DIR)
# call_agent is registered further down, once the job runner it hands
# background delegations to exists.
# The other half of delegation: what a sub-agent reported in a PAST turn is
# nowhere in conversation[] (a `tool` message never survives the scaffolding
# filter), so it is read back from the session on demand.
tool_registry.register_internal("recall_delegation", recall_delegation_handler)
# The gate of Agent.lazy_tools. Registered unconditionally and granted to
# nobody: the executor injects it into the turn of the agents that asked for
# lazy tools, which is why it is hidden from the tool picker.
tool_registry.register_internal("activate_tools", activate_tools_handler)
tool_registry.register_internal("memory_read", memory_read_handler)
tool_registry.register_internal("memory_note", memory_note_handler)

# External MCP servers: their tools join the registry as a second source. No
# connection is opened here — servers are started lazily, only for the agents
# that actually reference their tools (see ToolRegistry.ensure_mcp). The
# manager OWNS its config store (save_config/delete_config reload the cache),
# so the store is not exposed on app.state — the router goes through the manager.
mcp_manager = McpManager(JsonStore(MCP_DIR), JsonStore(MCP_CACHE_DIR))
tool_registry.mcp_manager = mcp_manager
if mcp_manager.server_ids():
    log.info("MCP servers configured: %s", ", ".join(sorted(mcp_manager.server_ids())))

# Chat sessions on disk (one file per chat under the user's home)
ensure_sessions()
log.info("Chat sessions directory: %s", SESSIONS_DIR)
session_store = SessionStore(SESSIONS_DIR)
# The files of a temporary chat whose end the server did not live to finish.
remove_orphan_chat_files(session_store.exists)
# The superseded frames of the desktop screens (a VIEW): debug leftovers, not
# something a chat refers to any more.
prune_views()

# Channel-scoped sessions: independent, persistent conversations addressed by
# an external key (one per messaging chat), used by external connectors.
# Namespaced under sessions/channels/, kept separate from the web UI's
# current/history flow. The web store is handed over as the archive target:
# rotation (save_rotating) and /reset both park closed logs in the web history.
named_sessions = NamedSessionStore(SESSIONS_DIR, archive=session_store)

# Manages background (client-decoupled) chat generations for resume/stop
live_runs = LiveRunManager()
# The chat pages open now: each hears of the turns the others start
device_calls = DeviceCalls()
presence = Presence(session_store.slot_of, device_calls)
live_runs.on_start = presence.turn_started

# Autonomy: the scheduled-task list + the scheduler that runs the due tasks of
# enabled agents. Tasks live in CONFIG_DIR (user intent, backed up with the rest);
# AUTONOMY_DIR holds only the scheduler's runtime state. Constructed here,
# started in the lifespan.
ensure_autonomy()
task_store = TaskStore(CONFIG_DIR / "tasks")
migrate_live_switch(stores.agents, task_store)
autonomy_service = AutonomyService(
    stores, tool_registry, named_sessions,
    live_runs, task_store, AUTONOMY_DIR,
)
# Background jobs: call_agent with `background` saves a task the scheduler's
# loop hands to this runner, which reports to the session that launched it. A
# tool call that outruns its timeout (tool.json background_timeout) too.
job_runner = JobRunner(stores, tool_registry, session_store, named_sessions,
                       live_runs, task_store, state=app.state)
autonomy_service.jobs = job_runner
tool_registry.jobs = job_runner
tool_registry.register_internal(
    "call_agent", functools.partial(call_agent_handler, _jobs=job_runner))
# The semantic-index builder. Constructed here, started in the lifespan, and
# deliberately given the registry rather than the tool path: semindex.py ships
# INSIDE local_search, which the user may have overridden copy-on-write, and
# the registry is what already resolves that.
index_service = IndexService(CACHE_DIR, tool_registry, stores.models)

# notify_user is registered here, not with the others above: besides sending, it
# appends the message to the target chat's OWN conversation, so it needs the named
# session store (which only exists further down). Without that append the user sees
# the notification in Telegram but the agent does not — ask it to repeat and it
# repeats the turn BEFORE the notification.
# _state is app.state itself, not a snapshot of it: a connectors plugin puts its
# services there further down (load_plugins), so the lookup has to happen when
# the tool runs, not when it is bound.
tool_registry.register_internal(
    "notify_user",
    functools.partial(notify_user_handler, _named=named_sessions, _state=app.state),
)
# recall_conversation reads both session stores, and asks the connectors plugin
# (same late app.state lookup as notify_user) which chats belong to one person.
tool_registry.register_internal(
    "recall_conversation",
    functools.partial(recall_conversation_handler, _sessions=session_store,
                      _named=named_sessions, _state=app.state),
)
# memory_search reads the same chats, only to point at them (see the handler).
tool_registry.register_internal(
    "memory_search",
    functools.partial(memory_search_handler, _sessions=session_store,
                      _named=named_sessions, _state=app.state),
)
# The other half of notify_user: the executor pins the tool's 'to' parameter to the
# names in the address book, so it needs to READ that book while it builds a turn's
# tool definitions. Same late, lazy app.state closure as above — the plugin that
# owns the contacts is loaded further down.
tool_registry.notify_targets = lambda: notify_targets(app.state)
# The devices whose tools agents may call from any turn (satellites, Device
# channels): same late lookup, the connectors plugin owns them.
tool_registry.remote_devices = lambda agent: remote_devices(app.state, agent)
# manage_tasks needs the task store: bound here (underscore name so a model
# hallucinating a "_tasks" argument can't collide silently — it just errors).
tool_registry.register_internal(
    "manage_tasks", functools.partial(manage_tasks_handler, _tasks=task_store)
)
# autonomy_control is the "Autonomous" switch from a chat: the agent's
# self-check on/off ("start yourself" / "stop yourself" / "are you active?").
tool_registry.register_internal(
    "autonomy_control",
    functools.partial(autonomy_control_handler, _autonomy=autonomy_service,
                      _tasks=task_store),
)
# The scheduler's own voice. An agent whose wakes keep failing cannot report it
# (it never runs), so the SERVICE says it, through that agent's configured notify
# target. Same late, lazy app.state closure as notify_user above: the connectors
# plugin that delivers is loaded further down.
autonomy_service.send_notification = functools.partial(
    notify_agent_owner, named=named_sessions, state=app.state)
# app.state.server exists only when main.py runs uvicorn (not under tests).
autonomy_service.stopping = lambda: getattr(
    getattr(app.state, "server", None), "should_exit", False)
# manage_code restarts the server (app itself) and tells the user of a
# proposal it saved unattended (the scheduler's own voice, above).
tool_registry.register_internal(
    "manage_code",
    functools.partial(manage_code_handler, _app=app,
                      _notify=autonomy_service.send_notification),
)
# The second half of /init: the manager installs an add-on (marks the registry
# dirty when the install ends) and adds an MCP server (the live pool).
tool_registry.register_internal(
    "manage_addons", functools.partial(manage_addons_handler, _registry=tool_registry))
tool_registry.register_internal(
    "manage_mcp", functools.partial(manage_mcp_handler, _mcp=mcp_manager))

# Store in app state
app.state.stores = stores
app.state.tool_registry = tool_registry
app.state.mcp = mcp_manager
app.state.sessions = session_store
app.state.archived_chats = ArchivedChats(SESSIONS_DIR)
app.state.named_sessions = named_sessions
app.state.live = live_runs
app.state.presence = presence
app.state.device_calls = device_calls
app.state.memory = memory_store
app.state.tasks = task_store
app.state.autonomy = autonomy_service
app.state.jobs = job_runner
app.state.index = index_service
# Masking reads its sources (stored keys, the connectors' address book) from
# here, at call time: the plugin registers itself later.
privacy.bind(app.state)

# Include API routers
app.include_router(agents.router, prefix="/api/agents", tags=["agents"])
app.include_router(memory.router, prefix="/api/agents", tags=["memory"])
app.include_router(tools.router, prefix="/api/tools", tags=["tools"])
app.include_router(llm_models.router, prefix="/api/models", tags=["models"])
app.include_router(chat.router, prefix="/api/chat", tags=["chat"])
app.include_router(presence_router.router, prefix="/api/chat", tags=["chat"])
app.include_router(mcp.router, prefix="/api/mcp", tags=["mcp"])
app.include_router(sessions.router, prefix="/api/sessions", tags=["sessions"])
app.include_router(privacy_router.router, prefix="/api/system/privacy", tags=["privacy"])
app.include_router(voices_router.router, prefix="/api/system/voices", tags=["voices"])
app.include_router(system.router, prefix="/api/system", tags=["system"])
app.include_router(autonomy.router, prefix="/api/autonomy", tags=["autonomy"])
app.include_router(index.router, prefix="/api/index", tags=["index"])
app.include_router(tasks.router, prefix="/api/tasks", tags=["tasks"])
app.include_router(files.router, prefix="/api/files", tags=["files"])
app.include_router(browser.router, prefix="/api/browse", tags=["browse"])
app.include_router(webdav.router, prefix="/api/webdav", tags=["webdav"])
app.include_router(plugins.router, prefix="/api/plugins", tags=["plugins"])
app.include_router(addons.router, prefix="/api/addons", tags=["addons"])
app.include_router(skills.router, prefix="/api/skills", tags=["skills"])
app.include_router(readers_router.router, prefix="/api/readers", tags=["readers"])
app.include_router(restore.router, prefix="/api/restore", tags=["restore"])

# Optional plugins installed under ~/myagent/plugins (see docs/PLUGINS.md).
# Mounted HERE, after the core routers and BEFORE the static catch-all below:
# Starlette matches routes in registration order, so anything registered after
# the "/" mount is unreachable — and it fails as a 404, indistinguishable from
# "this plugin is not installed".
app.state.plugins = load_plugins(app)
if app.state.plugins:
    log.info("Plugins: %s", ", ".join(
        f"{p.id}{'' if p.loaded else ' (FAILED)'}" for p in app.state.plugins.values()
    ))

# Serve the frontend (static UI lives in <root>/ui, separate from the server).
# The web-app manifest makes the UI installable; Python's mimetypes table does
# not know the extension, so StaticFiles would guess and browsers reject a
# manifest served as text/plain.
mimetypes.add_type("application/manifest+json", ".webmanifest")
STATIC_DIR = PROJECT_ROOT / "ui"


class _ShellStaticFiles(StaticFiles):
    """StaticFiles that tells the browser how long the PWA entry points live.

    Without Cache-Control the browser applies heuristic freshness (a share of
    the time since Last-Modified, which rsync preserves from the checkout), so
    after an update a client could keep loading the OLD index.html — and with
    it the old ?v= stamps — for days, defeating sw.js's network-first design.
    Everything else in ui/ is versioned by its ?v= and needs no header."""
    _CACHE_CONTROL = {
        "sw.js": "no-store",
        "index.html": "no-cache",
        "manifest.webmanifest": "no-cache",
    }

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        policy = self._CACHE_CONTROL.get(os.path.basename(full_path))
        if policy:
            response.headers["Cache-Control"] = policy
        return response


if STATIC_DIR.is_dir():
    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest():
        """The static manifest with THIS server's name and color stamped in.

        Two MyAgent servers installed as apps on the same phone would both be
        called "MyAgent" — the manifest's name is the installed app's name, and
        the only place it can be told apart is here, when the browser fetches it
        during installation. So the file on disk is a template: `instance_name`
        from Settings, or the host name when none is set (the same fallback the
        navbar badge uses, so an unnamed server is still not anonymous), goes
        into `name`/`short_name`, and `instance_color` into `theme_color` (the
        title bar of the installed app on Android) and into the icon URLs as
        `?c=rrggbb`: the icons themselves are repainted by the route below,
        and a new URL is what makes a browser fetch them again — and what
        Chrome compares to decide that an installed app's icon changed. The
        instance name comes
        first: on a phone with two installs it is the part that differs.
        `short_name` is what the launcher prints under the icon, about twelve
        characters, so it is the name alone.
        Registered before the static mount because the mount would otherwise
        answer first. Same no-cache policy as _ShellStaticFiles, so a rename
        reaches the browser on the next visit.
        """
        import json
        import socket
        raw = (STATIC_DIR / "manifest.webmanifest").read_text(encoding="utf-8")
        name = ((getattr(config.settings, "instance_name", "") or "").strip()
                or socket.gethostname().split(".")[0])
        color = (getattr(config.settings, "instance_color", "") or "").strip()
        try:
            data = json.loads(raw)
            data["name"] = f"{name} · MyAgent"
            data["short_name"] = name[:12]
            if color:
                data["theme_color"] = color
                icons = data.get("icons", []) + [
                    icon for shortcut in data.get("shortcuts", [])
                    for icon in shortcut.get("icons", [])]
                for icon in icons:
                    icon["src"] = f"{icon['src']}?c={color.lstrip('#')}"
            raw = json.dumps(data, ensure_ascii=False, indent=2)
        except ValueError:
            pass  # a hand-edited, broken manifest is served as it is
        return Response(raw, media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})

    ICONS_DIR = STATIC_DIR / "icons"

    @app.get("/icons/{name}", include_in_schema=False)
    async def icon(name: str):
        """An app icon in THIS server's `instance_color` (app/icon_tint.py).

        Painted with the color in Settings, never with the `?c=` of the URL:
        that query is only a cache key (see manifest() above), and honoring it
        would let anyone make the server repaint icons in arbitrary colors.
        The set of names is the directory listing, so nothing outside it is
        reachable."""
        if name not in {p.name for p in ICONS_DIR.glob("*.png")}:
            return Response(status_code=404)
        color = (getattr(config.settings, "instance_color", "") or "").strip()
        body = await asyncio.to_thread(icon_bytes, ICONS_DIR / name, color)
        return Response(body, media_type="image/png",
                        headers={"Cache-Control": "no-cache"})

    app.mount("/", _ShellStaticFiles(directory=STATIC_DIR, html=True), name="static")
else:
    # Deliberately NOT mkdir'd. An empty directory mounts happily and then
    # answers 404 for every page, which reads as "the UI is broken" when what
    # actually happened is that the install is incomplete. The API is fully
    # usable without it (connectors, satellite, a UI hosted elsewhere), so this
    # is a loud line in the log rather than a refusal to start.
    log.error("UI directory not found: %s — the API is up, but this server "
              "serves no web interface. Re-run the installer, or point a "
              "browser at a UI hosted elsewhere (Settings → MyAgent server).",
              STATIC_DIR)

def _tls_files():
    """(certfile, keyfile) for uvicorn, validated — or (None, None) for plain http.

    Serving TLS here removes the need for a reverse proxy, and the reason to
    want it is usually the browser rather than the wire: an installable UI
    (see ui/js/pwa.js) requires a secure context, which localhost satisfies but
    a LAN or VPN address in plain http does not.

    The key is optional: ssl.load_cert_chain reads it from the certificate file
    when that file is a combined PEM, which is what several ACME clients emit.
    """
    certfile = os.environ.get("MYAGENT_SSL_CERTFILE", "").strip() or None
    keyfile = os.environ.get("MYAGENT_SSL_KEYFILE", "").strip() or None
    if keyfile and not certfile:
        raise SystemExit("MYAGENT_SSL_KEYFILE is set without MYAGENT_SSL_CERTFILE")
    # Checked here rather than left to uvicorn: a typo in a path surfaces as a
    # bare FileNotFoundError from inside the ssl module, at which point it is
    # not obvious which of the two settings is wrong.
    for var, path in (("MYAGENT_SSL_CERTFILE", certfile), ("MYAGENT_SSL_KEYFILE", keyfile)):
        if path and not os.path.isfile(path):
            raise SystemExit(f"{var}: no such file: {path}")
    return certfile, keyfile


if __name__ == "__main__":
    # Bind to localhost by default: the API has no authentication and ships
    # tools that execute shell commands. Set MYAGENT_HOST=0.0.0.0 only on a
    # trusted network (or put an authenticating reverse proxy in front).
    host = os.environ.get("MYAGENT_HOST", "127.0.0.1")
    port = config.PORT
    ssl_certfile, ssl_keyfile = _tls_files()
    log.info("Starting MyAgent on %s://%s:%d",
             "https" if ssl_certfile else "http", host, port)
    # A Server object rather than uvicorn.run(): POST /api/system/restart needs
    # a handle to ask for a graceful stop (app.state.server), and what happens
    # AFTER that stop is decided here.
    uv_config = uvicorn.Config(
        app, host=host, port=port,
        ssl_certfile=ssl_certfile, ssl_keyfile=ssl_keyfile)
    # After Config(): building it is what (re)configures uvicorn's loggers.
    # Already filtered at module level; repeated here because that
    # reconfiguration is allowed to drop what was attached before it, and a
    # filter applied twice only rewrites "api_key=***" with itself.
    logging.getLogger("uvicorn.access").addFilter(_redact_secrets)
    server = uvicorn.Server(uv_config)
    app.state.server = server
    server.run()
    if not server.started:
        # Same exit code uvicorn.run() uses (port taken, lifespan failure), so
        # the service manager still sees a failed start.
        sys.exit(3)
    if getattr(app.state, "restart_requested", False):
        # Restart IN PLACE, after the full graceful shutdown above: same pid,
        # same unit, same environment. This is what lets a newly installed
        # plugin be picked up in every install mode — a system unit cannot
        # `systemctl restart` itself without sudo, and a --dev run has no
        # service manager at all. Not a signal: uvicorn re-raises a captured
        # SIGTERM with the default handler, and systemd's Restart=on-failure
        # reads that death as a clean stop and leaves the service down.
        log.info("Restarting in place")
        os.execv(sys.executable, [sys.executable, *sys.argv])
