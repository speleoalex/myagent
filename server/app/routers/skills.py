"""``/api/skills``: list and manage the skills, the Skills page under Tools.

Same rules as the tools (routers/tools.py), because skills have the same two
layers: editing a shipped skill writes a copy into the user layer and the
original is never touched; reset deletes that copy; a shipped skill cannot be
deleted, only switched off. Every write goes through app/skills.py.

Only SKILL.md is edited here. Other files of a skill (a template) are listed
and stay as they are: they are written with the file tools or an editor.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import skills

router = APIRouter()


class SkillCreate(BaseModel):
    id: str
    content: str


class SkillUpdate(BaseModel):
    content: str


class SkillEnabled(BaseModel):
    enabled: bool


def _check_id(sid: str) -> None:
    # The id becomes a folder name under skills/: reject anything else.
    if not skills.is_skill_id(sid):
        raise HTTPException(400, "Invalid skill id: lowercase letters, digits, - and _")


def _entry(sid: str) -> dict:
    for entry in skills.inventory():
        if entry["id"] == sid:
            return entry
    raise HTTPException(404, f"Skill not found: {sid}")


def _check_content(text: str) -> None:
    error = skills.content_error(text)
    if error:
        raise HTTPException(400, error)


@router.get("")
async def list_skills():
    return skills.inventory()


@router.get("/{sid}")
async def get_skill(sid: str):
    _check_id(sid)
    entry = _entry(sid)
    return {**entry, "content": skills.read_skill(sid)}


@router.post("", status_code=201)
async def create_skill(req: SkillCreate):
    _check_id(req.id)
    _check_content(req.content)
    try:
        skills.create_skill(req.id, req.content)
    except FileExistsError:
        raise HTTPException(409, f"Skill already exists: {req.id}") from None
    return _entry(req.id)


@router.put("/{sid}")
async def update_skill(sid: str, req: SkillUpdate):
    _check_id(sid)
    _check_content(req.content)
    try:
        skills.save_skill(sid, req.content)
    except FileNotFoundError:
        raise HTTPException(404, f"Skill not found: {sid}") from None
    return _entry(sid)


@router.put("/{sid}/enabled")
async def set_enabled(sid: str, req: SkillEnabled):
    _check_id(sid)
    try:
        skills.set_enabled(sid, req.enabled)
    except FileNotFoundError:
        raise HTTPException(404, f"Skill not found: {sid}") from None
    return _entry(sid)


@router.post("/{sid}/reset")
async def reset_skill(sid: str):
    """Discard the user copy of a shipped skill: the original shows through."""
    _check_id(sid)
    if skills.native_dir(sid) is None:
        raise HTTPException(400 if skills.user_dir(sid) else 404,
                            "Not a shipped skill: delete it instead")
    try:
        skills.remove_user_copy(sid)
    except FileNotFoundError:
        raise HTTPException(400, "Nothing to reset: no local copy") from None
    return _entry(sid)


@router.delete("/{sid}")
async def delete_skill(sid: str):
    """Delete a skill of your own. Shipped skills cannot be deleted: switch
    them off, or reset your copy."""
    _check_id(sid)
    if skills.native_dir(sid) is not None:
        raise HTTPException(400, "Shipped skills cannot be deleted; switch it off "
                                 "or reset your copy")
    try:
        skills.remove_user_copy(sid)
    except FileNotFoundError:
        raise HTTPException(404, f"Skill not found: {sid}") from None
    return {"ok": True}
