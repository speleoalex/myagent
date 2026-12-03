"""``GET /api/skills``: the skills this install has, for the agent form.

Read-only on purpose. A skill is a folder on disk (app/skills.py, docs/SKILLS.md)
and is written with an editor or by an agent with file tools; the form only
needs to list them so an agent can pin some.
"""

from __future__ import annotations

from fastapi import APIRouter

from app import config, skills

router = APIRouter()


@router.get("")
async def list_skills():
    out = []
    for sid, s in sorted(skills.load_skills().items()):
        try:
            size = s.file.stat().st_size
        except OSError:
            size = 0
        out.append({
            "id": sid,
            "description": s.description,
            "tools": list(s.tools),
            "layer": "user" if s.dir.parent == config.SKILLS_DIR else "bundled",
            "size": size,
            "pinnable": size <= skills.MAX_PINNED_BYTES,
        })
    return out
