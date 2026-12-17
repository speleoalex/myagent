"""Add-ons (app/addons.py) from the Tools area: what is installed, the catalog,
installing and removing. Tools and skills are found by scanning, so nothing
here needs a restart. The install runs as the one background job of
app/plugin_installer.py, and under the same guard as a plugin: an add-on's
tool is code the agents will run."""
import asyncio

from fastapi import APIRouter, HTTPException, Request

from app import addons, plugin_installer
from app.plugin_installer import JOB, InstallError
from app.routers.plugins import InstallReq, require_protected

router = APIRouter()


@router.get("")
async def list_addons():
    return {"addons": addons.installed(), "job": JOB.status()}


@router.get("/catalog")
async def get_catalog():
    """Installable add-ons. Fetches the index from GitHub (bundled copy when
    offline), so it is asked for on demand, never on page load."""
    return await asyncio.to_thread(addons.catalog)


@router.post("/install", status_code=202)
async def install_addon(req: InstallReq, request: Request):
    """Start an install and return at once; GET /api/addons reports the job."""
    require_protected()
    try:
        if req.repo:
            source = plugin_installer.github_source(req.repo, req.ref, req.subdir)
            expect, target = "", source["repo"]
        else:
            source = await asyncio.to_thread(
                plugin_installer.find_entry, addons.KIND, req.id)
            expect = target = source["id"]
    except InstallError as e:
        raise HTTPException(400, str(e))
    registry, loop = request.app.state.tool_registry, asyncio.get_running_loop()

    def work(say):
        try:
            addons.install(source, expect_id=expect, say=say)
        finally:
            # The registry's caches belong to the event loop.
            loop.call_soon_threadsafe(registry.mark_dirty)

    try:
        JOB.start(target, work)
    except InstallError as e:
        raise HTTPException(409, str(e))
    return {"started": True}


def _change(request: Request, change, addon_id: str) -> None:
    require_protected()
    try:
        change(addon_id)
    except InstallError as e:
        raise HTTPException(404, str(e))
    request.app.state.tool_registry.mark_dirty()


@router.delete("/{addon_id}")
async def uninstall_addon(addon_id: str, request: Request):
    """Remove the tools and skills the add-on installed."""
    _change(request, addons.uninstall, addon_id)
    return {"removed": True}


@router.post("/{addon_id}/rollback")
async def rollback_addon(addon_id: str, request: Request):
    """Put back what the last install replaced."""
    _change(request, addons.rollback, addon_id)
    return {"rolled_back": True}
