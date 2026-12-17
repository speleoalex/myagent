"""Scheduled tasks: the CRUD behind the Tasks page and any external producer.

A "poke from outside" (a webhook, a script, another service) is just a task
with no schedule: POST one with neither ``cron`` nor ``at`` and it is due
immediately, runs once, and disables itself.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app import config
from app.engine import cron as cron_parser, prompts, task_check
from app.models import INTROSPECTION, Task
from app.routers.crud import get_or_404, require_absent, require_exists

router = APIRouter()


def _tasks(request: Request):
    return request.app.state.tasks


def _with_state(request: Request, task: dict) -> dict:
    """A task plus ``running_since``: when the wake running it started, "" when
    idle. Read from the scheduler, never stored. ``POST /run`` answers at once,
    so without this a caller can only poll the task file to see a run happen.
    A self-check also gets ``default_prompt``, what it asks while its own
    prompt is empty."""
    since = request.app.state.autonomy.running_since(task.get("agent_id", ""),
                                                     task.get("id", ""))
    out = {**task, "running_since": since}
    if task.get("kind") == INTROSPECTION:
        out["default_prompt"] = prompts.INTROSPECTION
    return out


@router.get("")
async def list_tasks(request: Request, agent_id: str = ""):
    """Every task, soonest first; optionally only one agent's."""
    return [_with_state(request, t) for t in _tasks(request).list_all(agent_id)]


# Fixed routes BEFORE /{task_id}, or "preview" is captured as an id.
@router.get("/preview")
async def preview_cron(cron: str, n: int = 3):
    """The next occurrences of a cron expression, so the form can show what an
    expression actually means. Here and not in JS: one parser, one behaviour."""
    try:
        cron_parser.parse(cron)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"cron": cron,
            "next": [d.isoformat(timespec="minutes")
                     for d in cron_parser.upcoming(cron, max(1, min(n, 10)), config.now_local())]}


@router.get("/{task_id}")
async def get_task(task_id: str, request: Request):
    return _with_state(request, get_or_404(_tasks(request).store, task_id, "Task"))


@router.get("/{task_id}/runs")
async def task_runs(task_id: str, request: Request):
    """The past runs of this task, newest first: start, duration, outcome,
    tool calls, the limit that cut it short."""
    task = get_or_404(_tasks(request).store, task_id, "Task")
    return request.app.state.autonomy.runs(task["agent_id"], task_id)


@router.post("", status_code=201)
async def create_task(task: Task, request: Request):
    store = _tasks(request)
    if task.job is not None:
        raise HTTPException(400, "A background job is started by call_agent, not here")
    if task.kind:
        # One per agent: the switch is what keeps it so.
        raise HTTPException(400, "A self-check is switched on with "
                                 "PUT /api/autonomy/{agent_id}/introspection")
    require_absent(store.store, task.id, "Task")
    _require_agent(request, task)
    return store.save(task)


@router.put("/{task_id}")
async def update_task(task_id: str, task: Task, request: Request):
    store = _tasks(request)
    require_exists(store.store, task_id, "Task")
    _refuse_job(store, task_id)
    if task.job is not None:
        raise HTTPException(400, "A background job is started by call_agent, not here")
    _require_agent(request, task)
    task.id = task_id                       # the path wins over the body
    # Runtime fields belong to the scheduler, not to the client: keep what is
    # on disk so a stale form cannot erase the last run's outcome. The kind
    # too: a task does not turn into the self-check, nor the other way round.
    stored = store.get(task_id) or {}
    data = task.model_dump()
    for key in ("kind", "last_run", "last_result", "last_reply", "created_at"):
        data[key] = stored.get(key, Task.model_fields[key].default)
    return store.save(Task(**data))


@router.delete("/{task_id}")
async def delete_task(task_id: str, request: Request):
    _refuse_job(_tasks(request), task_id)
    if not _tasks(request).delete(task_id):
        raise HTTPException(404, f"Task not found: {task_id}")
    return {"ok": True}


@router.post("/{task_id}/run")
async def run_task(task_id: str, request: Request):
    """Make a task due now, enabling it if it was not. A disabled agent runs
    nothing: say so instead of leaving the user watching a row that never
    changes.

    The run is started HERE and not left to the scheduler, which honours the
    wait after a failure and max_wakes_per_hour: a "run now" that silently
    waits for either is the button lying (on the Orin four wakes killed by
    service restarts used up the hour, and the task sat there, 2026-11-25).
    ``started`` is False when the agent is already running something: the task
    stays due and follows it."""
    _refuse_job(_tasks(request), task_id)
    data = _tasks(request).run_now(task_id)
    if data is None:
        raise HTTPException(404, f"Task not found: {task_id}")
    agent = request.app.state.stores.agents.get(data["agent_id"]) or {}
    enabled = bool(agent.get("enabled", True))
    started = enabled and await request.app.state.autonomy.wake_now(
        data["agent_id"], task_id)
    return {"ok": True, "next_at": data["next_at"], "agent_enabled": enabled,
            "started": started}


def _refuse_job(store, task_id: str) -> None:
    """A background job belongs to the job runner, which removes it once its
    result is delivered; it is stopped from the chat that launched it
    (POST /api/chat/stop with the job's session)."""
    if (store.get(task_id) or {}).get("job"):
        raise HTTPException(409, "A background job is managed by the scheduler: "
                                 "stop it from the chat that launched it")


def _require_agent(request: Request, task: Task) -> None:
    """The task's agent exists and may run the task's check."""
    agent = get_or_404(request.app.state.stores.agents, task.agent_id, "Agent")
    refused = task_check.problem(task.check, agent.get("tools", []),
                                 request.app.state.tool_registry)
    if refused:
        raise HTTPException(400, f"Invalid check: {refused}")
