"""``/api/restore``: the restore points (app/restore_points.py), for the
Restore points section of Settings.

Putting back the code or the configuration ends with a restart in place: the
running server holds the old code in memory, and connections opened from the
old configuration (MCP servers, the scheduler's view of the tasks) would go on
as if nothing had changed.

Also the trial after a change to the code (server/boot_guard.py): its state,
keeping the change or undoing it, and the deadline, watched by ``watch_trial``.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

import boot_guard
from app import restore_points
from app.routers.system import (BOOT_ID, request_restart, restart_status,
                                restart_when_idle)

log = logging.getLogger(__name__)

router = APIRouter()

# Parts whose restore takes effect only in a new process.
RESTART_PARTS = {"code", "config"}


class PointCreate(BaseModel):
    label: str = ""


class PointRestore(BaseModel):
    parts: list[str]
    # Restore even while answers are being generated (the restart cuts them).
    force: bool = False


def _listing(request: Request) -> dict:
    points = restore_points.list_points()
    for point in points:
        point["restorable"] = restore_points.restorable(point)
        # Hundreds of entries per point, for changed_since: not for the page.
        point.pop("files", None)
    return {"points": points, "code_blocker": restore_points.code_blocker(),
            "restart_parts": sorted(RESTART_PARTS), **restart_status(request),
            **restore_points.trial_status()}


@router.get("")
async def list_points(request: Request):
    return await asyncio.to_thread(_listing, request)


# Fixed routes before /{point_id}.
@router.get("/trial")
async def trial(request: Request):
    """The trial in progress, if any, and the last automatic rollback.
    ``boot_id`` tells the page when the server it waits for is a new one."""
    return {**await asyncio.to_thread(restore_points.trial_status), "boot_id": BOOT_ID}


@router.post("/trial/keep")
async def keep_trial():
    refused = await asyncio.to_thread(restore_points.keep_trial)
    if refused == "none":
        raise HTTPException(404, "No change to the code is on trial")
    if refused:
        raise HTTPException(409, "The server is not running with the change yet")
    return {"kept": True}


@router.post("/trial/undo")
async def undo_trial(request: Request):
    """Put the code from before back now; the restart waits for the turns in
    flight. ``restart_needed`` when this server cannot restart itself."""
    if not await undo(request.app, "undone"):
        raise HTTPException(404, "No change to the code is on trial")
    restarting = restart_status(request)["can_restart"]
    return {"restarting": restarting, "restart_needed": not restarting, "boot_id": BOOT_ID}


async def undo(app, cause: str) -> bool:
    """Roll the trial back and restart once no turn is running. False when
    there is no trial."""
    if not await asyncio.to_thread(restore_points.roll_back_trial, cause):
        return False
    log.warning("code put back: %s", boot_guard.CAUSES[cause])
    app.state.tool_registry.mark_dirty()
    if getattr(app.state, "server", None) is not None:
        restart_when_idle(app)
    return True


# How often the deadline of a timed trial is looked at.
TRIAL_POLL_SECONDS = 5.0


def watch_trial(app) -> asyncio.Task:
    """The server is ready: tell the boot guard, then hold a timed trial to
    its deadline. A change not kept in time is undone: nobody confirmed that
    the server still works, and the person who could is perhaps unable to
    reach it any more."""
    boot_guard.mark_ready()

    async def watch() -> None:
        while True:
            await asyncio.sleep(TRIAL_POLL_SECONDS)
            try:
                state = (await asyncio.to_thread(restore_points.trial_status))["trial"]
                if state and state["remaining_s"] == 0:
                    await undo(app, "expired")
            except Exception:
                log.exception("watching the code trial failed")

    return asyncio.create_task(watch())


@router.post("")
async def create_point(req: PointCreate):
    """Take a point now. ``created`` is false when nothing changed since the
    newest one, which is then the point returned."""
    point, created = await asyncio.to_thread(restore_points.create, "manual", req.label)
    point.pop("files", None)
    return {"point": point, "created": created}


@router.post("/{point_id}/restore")
async def restore_point(point_id: str, req: PointRestore, request: Request):
    status = restart_status(request)
    restart = bool(RESTART_PARTS & set(req.parts))
    if restart and status["active_runs"] and not req.force:
        raise HTTPException(409, f"{status['active_runs']} answer(s) are being "
                                 "generated; retry with force to cut them")
    try:
        result = await asyncio.to_thread(restore_points.restore, point_id, req.parts)
    except KeyError:
        raise HTTPException(404, "Restore point not found")
    except ValueError as error:
        raise HTTPException(409, str(error))
    request.app.state.tool_registry.mark_dirty()
    restarting = restart and status["can_restart"]
    if restarting:
        if "code" in result["restored"]:
            # Only the guard, no deadline: a restore is often the way out of
            # broken code, and a timer would put that code back. A start that
            # fails returns to the code of the safety point.
            await asyncio.to_thread(restore_points.start_trial, result["safety_point"], 0,
                                    f"restore of {point_id}")
        request_restart(request.app)
    return {**result, "restarting": restarting, "restart_needed": restart and not restarting}


@router.delete("/{point_id}")
async def delete_point(point_id: str):
    try:
        found = await asyncio.to_thread(restore_points.delete, point_id)
    except ValueError:
        found = False
    if not found:
        raise HTTPException(404, "Restore point not found")
    return {"deleted": point_id}
