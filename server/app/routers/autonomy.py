"""Runtime control of the agents that run tasks on their own.

An agent is live when it has an enabled task (TaskStore.is_live); the one
switch here is "Autonomous", its self-check task. The rest is the scheduler's
runtime state and the manual levers: wake now, stop the in-flight wake, retry
now after a failure.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


def _autonomy(request: Request):
    return request.app.state.autonomy


@router.get("/status")
async def autonomy_status(request: Request):
    """Per-agent scheduler state: {agent_id: {state: idle|running|rate_limited|
    retrying|error|disabled, last_wake, last_result, next_wake, retry_after,
    ...}}. ``retrying`` = failing but still inside its error backoff."""
    return _autonomy(request).status()


class Switch(BaseModel):
    enabled: bool


@router.put("/{agent_id}/introspection")
async def set_introspection(agent_id: str, body: Switch, request: Request):
    """The "Autonomous" switch: the agent's self-check task on or off, created
    hourly on first use (TaskStore.set_introspection). Returns the task, null
    when switching off one that never existed."""
    if request.app.state.stores.agents.get(agent_id) is None:
        raise HTTPException(404, f"Agent not found: {agent_id}")
    return {"task": request.app.state.tasks.set_introspection(agent_id, body.enabled)}


@router.post("/{agent_id}/wake")
async def wake_agent(agent_id: str, request: Request):
    """Trigger a wake immediately (bypasses schedule, rate limit and the wait
    after a failure).
    Works for any enabled agent — the main testing lever."""
    if request.app.state.stores.agents.get(agent_id) is None:
        raise HTTPException(404, f"Agent not found: {agent_id}")
    started = await _autonomy(request).wake_now(agent_id)
    if not started:
        raise HTTPException(409, "A wake is already running for this agent "
                                 "(or the agent is disabled)")
    return {"ok": True}


@router.post("/{agent_id}/stop")
async def stop_agent_wake(agent_id: str, request: Request):
    """Cancel the wake currently in flight (the partial turn is persisted)."""
    stopped = await _autonomy(request).stop(agent_id)
    return {"stopped": stopped}


@router.post("/{agent_id}/resume")
async def resume_agent(agent_id: str, request: Request):
    """Retry now: clear the error backoff and the consecutive-error streak.

    Failing wakes are retried on their own with a growing delay, so this only
    skips the wait — there is no paused state left to lift."""
    if request.app.state.stores.agents.get(agent_id) is None:
        raise HTTPException(404, f"Agent not found: {agent_id}")
    await _autonomy(request).resume(agent_id)
    return {"ok": True}
