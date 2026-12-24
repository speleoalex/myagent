import asyncio
import base64
import binascii
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import agent_package, config, skills
from app.ids import is_valid_id
from app.models import Agent
from app.engine.agent_router import AUTO as RESERVED_AGENT_ID
from app.engine.default_model import resolve_model_for_agent
from app.engine.llm_provider import LLMProvider
from app.tools.registry import ToolRegistry
from app.routers.crud import get_or_404, require_absent, require_exists
from app.storage.sessions import read_json

router = APIRouter()


def _store(request: Request):
    return request.app.state.stores.agents


def _public(data: dict) -> dict:
    """Stored agent as the frontend should see it: normalized through the
    model, so omitted fields surface with their real server-side defaults
    (the UI must never have to re-hardcode them). Malformed data is handed
    back as-is rather than 500."""
    try:
        return Agent(**data).model_dump()
    except Exception:
        return data


async def _with_status(data: dict, registry: ToolRegistry, tasks) -> dict:
    """``_public`` plus read-only states, never stored (the PUT body ignores
    them):

    - ``avatar``: the mtime of the agent's picture file, "" when it has none
      (see the avatar block below).
    - ``folder_missing``: the agent's working folder is unreachable right now.
      A disk down for a minute is not a configuration error, but it must not
      stay invisible until a tool fails — observed on the Orin, an agent
      pointed at an unmounted NAS for days.
    - ``skill_warnings``: what is wrong with its pinned skills
      (skills.pin_warnings); a skill deleted or switched off would otherwise
      vanish from the prompt without a word.
    - ``live``: it runs tasks on its own (TaskStore.is_live).
    - ``autonomous_on``: its self-check is switched on (the "Autonomous"
      switch, TaskStore.set_introspection)."""
    out = _public(data)
    out["live"] = tasks.is_live(data)
    check = tasks.introspection(data.get("id", "")) if isinstance(data.get("id"), str) else None
    out["autonomous_on"] = bool(check and check.get("enabled", True))
    agent_id = out.get("id") if isinstance(out.get("id"), str) else ""
    out["avatar"] = _avatar_stamp(agent_id)
    try:
        agent = Agent(**data)
    except Exception:
        return out
    out["folder_missing"] = bool(agent.folder) and await agent.folder.missing()
    out["skill_warnings"] = (skills.pin_warnings(
        agent.skills, set(registry.expand_tool_ids(agent.tools))) if agent.skills else [])
    return out


# --------------------------------------------------------------------- avatar
# One image per agent, named after it (config.AVATARS_DIR). The FILE is the
# state: an agent JSON carries no pointer that a clone or a package import
# could leave dangling, and the API exposes the file's mtime as ``avatar`` so
# the UI gets a new URL — and drops the browser's copy — when the picture
# changes. Raster only, sniffed by magic bytes: an SVG served from this origin
# is script when opened directly, and ``?api_key=`` would be in its URL.
# A native agent's picture ships in config.DEFAULT_AVATARS_DIR, read under the
# user's: uploading replaces it, removing the upload brings it back. Its .svg
# sources sit next to the PNGs and are never served (raster only, as above).

_AVATAR_TYPES = {".png": "image/png", ".jpg": "image/jpeg",
                 ".webp": "image/webp", ".gif": "image/gif"}
_AVATAR_MAGIC = ((b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"),
                 (b"GIF87a", ".gif"), (b"GIF89a", ".gif"))
# The UI sends a 256x256 PNG (a few hundred KB at most). Generous, not open.
AVATAR_MAX_BYTES = 1024 * 1024


def _avatar_path(agent_id: str) -> Path | None:
    if not is_valid_id(agent_id):
        return None
    for folder in (config.AVATARS_DIR, config.DEFAULT_AVATARS_DIR):
        for ext in _AVATAR_TYPES:
            path = folder / f"{agent_id}{ext}"
            if path.is_file():
                return path
    return None


def _avatar_stamp(agent_id: str) -> str:
    path = _avatar_path(agent_id)
    return str(int(path.stat().st_mtime)) if path else ""


def _sniff_avatar(blob: bytes) -> str | None:
    for magic, ext in _AVATAR_MAGIC:
        if blob.startswith(magic):
            return ext
    # WebP: a RIFF container whose form type is WEBP (four bytes in).
    return ".webp" if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP" else None


def _decode_avatar(data: str) -> bytes:
    """The uploaded payload, from a ``data:`` URI or bare base64."""
    payload = (data or "").strip()
    if payload.startswith("data:"):
        _, _, payload = payload.partition(",")
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "Malformed image data")


def _remove_avatar(agent_id: str) -> None:
    for ext in _AVATAR_TYPES:
        (config.AVATARS_DIR / f"{agent_id}{ext}").unlink(missing_ok=True)


class AvatarUpload(BaseModel):
    data: str  # data: URI or bare base64


@router.get("/{agent_id}/avatar")
async def get_avatar(agent_id: str, request: Request):
    get_or_404(_store(request), agent_id, "Agent")
    path = _avatar_path(agent_id)
    if path is None:
        raise HTTPException(404, "No avatar")
    return FileResponse(path, media_type=_AVATAR_TYPES[path.suffix], headers={
        "X-Content-Type-Options": "nosniff",
        # The URL carries the mtime, so one picture is one immutable URL.
        "Cache-Control": "private, max-age=31536000, immutable",
    })


@router.put("/{agent_id}/avatar")
async def set_avatar(agent_id: str, body: AvatarUpload, request: Request):
    get_or_404(_store(request), agent_id, "Agent")
    blob = _decode_avatar(body.data)
    if len(blob) > AVATAR_MAX_BYTES:
        raise HTTPException(413, "Image too large (max 1 MB)")
    ext = _sniff_avatar(blob)
    if ext is None:
        raise HTTPException(400, "Unsupported image: use PNG, JPEG, WebP or GIF")
    config.AVATARS_DIR.mkdir(parents=True, exist_ok=True)
    target = config.AVATARS_DIR / f"{agent_id}{ext}"
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(blob)
    # After the write, never before: a failed upload must leave the old
    # picture in place rather than none.
    _remove_avatar(agent_id)
    tmp.replace(target)
    return {"avatar": _avatar_stamp(agent_id)}


@router.delete("/{agent_id}/avatar")
async def delete_avatar(agent_id: str, request: Request):
    get_or_404(_store(request), agent_id, "Agent")
    _remove_avatar(agent_id)
    # A native agent falls back to its bundled picture, not to none.
    return {"avatar": _avatar_stamp(agent_id)}


def _native_agents_dir() -> Path:
    return config.DEFAULT_CONFIG_DIR / "agents"


def _agent_fingerprint(data: dict) -> dict:
    """Normalize an agent dict through the Agent model for comparison, so that
    omitted defaults and key ordering don't register as spurious differences.
    Falls back to the raw dict if the data doesn't validate."""
    try:
        return Agent(**data).model_dump()
    except Exception:
        return dict(data)


class AgentImportRequest(BaseModel):
    # False = one-time import (fails if already installed).
    # True  = re-import / reset to original, discarding local edits.
    overwrite: bool = False


@router.get("")
async def list_agents(request: Request, selectable: bool = False):
    """List agents. With ``selectable=true`` return only the agents a *user* can
    pick as a conversation entrypoint (i.e. ``enabled``) — used by the chat and
    connector pickers. The admin management list omits the param and also sees
    disabled agents.

    ``selectable`` also drops ``system_prompt``: no picker shows it, it is the
    bulk of the payload (about 1.7 KB per agent, 23 KB of the 29 KB the home
    and the chat's agent menu download on every mount), and the one page that
    edits it asks ``GET /{agent_id}`` for the agent alone.

    ``callable`` is deliberately NOT applied here: it gates agent→agent
    delegation only (see ``turn.permissions.agent_can_call``). A task-specific
    agent may well be one the user drives directly from chat or Telegram while
    no other agent is allowed to delegate to it."""
    agents = _store(request).list_all()
    if selectable:
        agents = [a for a in agents if a.get("enabled", True)]
    # Concurrently: each check may wait out its timeout on a dead mount.
    registry, tasks = request.app.state.tool_registry, request.app.state.tasks
    out = list(await asyncio.gather(*(_with_status(a, registry, tasks) for a in agents)))
    # Stripped after _with_status, not before, so the status checks keep
    # reading the whole stored agent.
    if selectable:
        for row in out:
            row.pop("system_prompt", None)
    return out


# --- Native agent catalog ------------------------------------------------
# The bundled agents (config.DEFAULT_CONFIG_DIR/agents) are the "native"
# originals. On first run they seed the user's data dir wholesale; these
# endpoints let the user import a single native agent later, or re-import it to
# reset local edits. Declared before "/{agent_id}" so "native" isn't captured
# as a dynamic path segment.


@router.get("/native")
async def list_native_agents(request: Request):
    """List the native agent catalog, annotating install/modification state."""
    native = _native_agents_dir()
    store = _store(request)
    out = []
    if not native.is_dir():
        return out
    for f in sorted(native.glob("*.json")):
        meta = read_json(f)
        if meta is None:
            continue
        aid = f.stem
        installed_data = store.get(aid)
        installed = installed_data is not None
        modified = bool(
            installed and _agent_fingerprint(installed_data) != _agent_fingerprint(meta)
        )
        out.append({
            "id": meta.get("id", aid),
            "name": meta.get("name", aid),
            "description": meta.get("description", ""),
            "model_id": meta.get("model_id", ""),
            "installed": installed,
            "modified": modified,
        })
    return out


@router.post("/native/{agent_id}/import")
async def import_native_agent(agent_id: str, req: AgentImportRequest, request: Request):
    """Copy a native agent into the user's data dir.

    ``overwrite=false`` (default) imports it and fails if it already exists.
    ``overwrite=true`` re-imports it, restoring the original and discarding any
    local edits.
    """
    if not is_valid_id(agent_id):
        raise HTTPException(400, "Invalid agent ID")

    data = read_json(_native_agents_dir() / f"{agent_id}.json")
    if data is None:
        raise HTTPException(404, f"Native agent not found: {agent_id}")

    store = _store(request)
    installed = store.get(agent_id)
    if installed is not None and not req.overwrite:
        raise HTTPException(409, f"Agent already installed: {agent_id}")

    data["id"] = agent_id
    try:
        agent = Agent(**data)
    except Exception as e:
        raise HTTPException(422, f"Native agent is malformed: {e}")
    store.save(agent_id, agent.model_dump())
    return agent.model_dump()


@router.post("/import")
async def import_agent(request: Request, overwrite: bool = False):
    """Install an agent package (app/agent_package.py) sent as the raw request
    body. A raw body, not a multipart form, so no extra dependency is needed.
    409 lists what already exists; ``overwrite=true`` replaces it."""
    blob = await request.body()
    if len(blob) > agent_package.MAX_PACKAGE_BYTES:
        raise HTTPException(413, "the package is too large")
    state = request.app.state
    try:
        return agent_package.import_agent(blob, state.stores, state.tasks,
                                          state.tool_registry, overwrite=overwrite)
    except agent_package.Conflict as e:
        # Structured, so a client can name the items in its own language.
        raise HTTPException(409, {"message": str(e), "conflicts": e.items})
    except agent_package.PackageError as e:
        raise HTTPException(400, str(e))


class ContextPreviewRequest(BaseModel):
    model_id: str = ""
    tools: list[str] = []


@router.post("/context-preview")
async def context_preview(req: ContextPreviewRequest, request: Request):
    """How much room the model leaves to the messages (``fit``) with these
    tools, for the form's share sentences. Measured the way a turn measures
    it (resolve the model, schemas in OpenAI format, context_state), so the
    numbers shown are the ones the executor enforces."""
    stores = request.app.state.stores
    draft = Agent(id="preview", name="preview", model_id=req.model_id, tools=req.tools)
    cfg, _ = await resolve_model_for_agent(draft, stores)
    defs = request.app.state.tool_registry.get_definitions_for_agent(req.tools)
    provider = LLMProvider(cfg)
    try:
        state = await provider.context_state(
            [], ToolRegistry.to_openai_format(defs) if defs else None)
    finally:
        await provider.close()
    return {"model_name": cfg.name or cfg.id, "window": state["window"],
            "fit": state["fit"]}


@router.get("/{agent_id}/export")
async def export_agent(agent_id: str, request: Request):
    """The agent as one .tar.gz: definition, tasks, user tools, tool settings
    without secrets. See app/agent_package.py for what is left out and why."""
    state = request.app.state
    try:
        blob = agent_package.export_agent(agent_id, state.stores, state.tasks,
                                          state.tool_registry)
    except KeyError:
        raise HTTPException(404, f"Agent not found: {agent_id}")
    return Response(blob, media_type="application/gzip", headers={
        "Content-Disposition": f'attachment; filename="myagent-{agent_id}.tar.gz"'})


@router.get("/{agent_id}")
async def get_agent(agent_id: str, request: Request):
    return await _with_status(get_or_404(_store(request), agent_id, "Agent"),
                              request.app.state.tool_registry, request.app.state.tasks)


def _check_timezone(agent: Agent) -> None:
    """Refuse a working zone this machine cannot resolve, on the way IN.

    Not a model validator: a bad name hand-written into an agent's .json must
    still load (config.now_in_timezone degrades to the host zone and logs), or
    one typo would take the agent off the air. But accepting one through the
    API would inject a confidently wrong date into every prompt, which is the
    failure the date block exists to prevent."""
    tz = (agent.timezone or "").strip()
    if not config.is_valid_timezone(tz):
        raise HTTPException(
            400, f"Unknown timezone {tz!r}. Use an IANA name such as "
                 "'Europe/Rome', or leave it empty to follow the app settings.")
    agent.timezone = tz


def _check_budgets(agent: Agent, previous: dict | None = None) -> None:
    """Refuse a tool budget the round budget can never spend.

    The two limits measure different things — rounds are model calls, tool calls
    are actions — but a round usually carries ONE call, so N iterations reach
    about N actions. With `max_iterations` below `max_tool_calls` the turn stops
    at the smaller number and part of the tool budget is unreachable, silently.
    Measured on a production install, 2026-11-27: an agent at 10 / 20 spent ten
    rounds on reading, ended with the file it had composed unwritten, and could
    not tell which limit had stopped it.

    Not a model validator, for the reason _check_timezone is not one: an agent
    file already on disk with those numbers must keep loading. But a NEW one is
    refused, and so is an EDIT OF THE BUDGETS — `previous` is the stored agent,
    and an untouched pair passes, so opening an old agent and changing its
    prompt never fails on numbers the user did not touch.

    No tools means no tool calls: there the iteration budget IS the budget
    (a conversation agent), and the rule does not apply."""
    if not agent.tools:
        return
    if agent.max_tool_calls <= agent.max_iterations:
        return
    if previous is not None:
        same_rounds = previous.get("max_iterations") == agent.max_iterations
        same_calls = previous.get("max_tool_calls") == agent.max_tool_calls
        if same_rounds and same_calls:
            return
    raise HTTPException(
        400,
        f"max_tool_calls ({agent.max_tool_calls}) is larger than max_iterations "
        f"({agent.max_iterations}). A round usually carries one tool call, so "
        f"this turn would stop after about {agent.max_iterations} actions and "
        f"part of the tool budget could never be spent — it would end with work "
        f"still to do. Raise max_iterations to at least {agent.max_tool_calls}, "
        f"or lower max_tool_calls if a tighter limit is what you want.")


@router.post("", status_code=201)
async def create_agent(agent: Agent, request: Request):
    store = _store(request)
    if agent.id == RESERVED_AGENT_ID:
        # The chat's routing sentinel: a real agent with this id would switch
        # Auto off silently (literal beats sentinel in agent_router).
        raise HTTPException(400, f"'{RESERVED_AGENT_ID}' is reserved for automatic agent selection")
    require_absent(store, agent.id, "Agent")
    _check_timezone(agent)
    _check_budgets(agent)
    store.save(agent.id, agent.model_dump())
    return agent.model_dump()


@router.put("/{agent_id}")
async def update_agent(agent_id: str, agent: Agent, request: Request):
    store = _store(request)
    require_exists(store, agent_id, "Agent")
    previous = store.get(agent_id)
    agent.id = agent_id
    _check_timezone(agent)
    _check_budgets(agent, previous)
    store.save(agent_id, agent.model_dump())
    return agent.model_dump()


@router.delete("/{agent_id}")
async def delete_agent(agent_id: str, request: Request):
    store = _store(request)
    if not store.delete(agent_id):
        raise HTTPException(404, f"Agent not found: {agent_id}")
    # The avatar is the agent's, not the state's: a new agent with the same
    # id must not open on the old one's face.
    _remove_avatar(agent_id)
    # Autonomy state (scheduler state, scheduled tasks) is operational data of
    # the deleted agent: remove it — drop_agent owns the on-disk layout. Deep
    # memory is deliberately KEPT: an agent recreated with the same id finds
    # its memory again.
    autonomy = getattr(request.app.state, "autonomy", None)
    if autonomy is not None:
        await autonomy.stop(agent_id)
        autonomy.drop_agent(agent_id)
    return {"ok": True}
