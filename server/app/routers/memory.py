"""``/api/agents/{id}/memory``: what an agent remembers, and forgetting one
subject of it (the Memory page of an agent).

Forgetting is two calls, both POST: the subject's name must not travel in a
query string, which ends in the access log. The logic is in
app/engine/memory_forget.py.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.engine import memory_forget
from app.routers.crud import get_or_404

router = APIRouter()


class ForgetPreview(BaseModel):
    topic: str = Field(min_length=1, max_length=60)
    # Empty = the words of the title.
    terms: list[str] = Field(default=[], max_length=10)


class ForgetRequest(ForgetPreview):
    chunks: list[str] = []
    # Session id -> what to do with it. A session not named here only loses
    # the summaries tied to the subject.
    sessions: dict[str, Literal["delete", "clear"]] = {}
    runs: list[str] = []      # `started` of the wakes to drop from the run log
    tasks: list[str] = []


@router.get("/{agent_id}/memory")
async def get_memory(agent_id: str, request: Request):
    """The agent's memory: what the model reads of it at every turn, and its
    subjects. Memory outlives the switch, so it is listed even when off."""
    agent = get_or_404(request.app.state.stores.agents, agent_id, "Agent")
    memory = request.app.state.memory
    topics = memory.topic_list(agent_id)
    for entry in topics:
        entry["chunks"] = len(entry["chunks"])
    return {"enabled": bool(agent.get("memory_enabled")),
            "prompt": memory.get_memory_md(agent_id), "topics": topics}


@router.post("/{agent_id}/memory/forget/preview")
async def preview_forget(agent_id: str, req: ForgetPreview, request: Request):
    """Everything that holds the subject, nothing written."""
    get_or_404(request.app.state.stores.agents, agent_id, "Agent")
    return await memory_forget.preview(request.app.state, agent_id, req.topic, req.terms)


@router.post("/{agent_id}/memory/forget")
async def forget(agent_id: str, req: ForgetRequest, request: Request):
    """Remove the subject and what was picked from the preview."""
    get_or_404(request.app.state.stores.agents, agent_id, "Agent")
    return await memory_forget.forget(
        request.app.state, agent_id, req.topic, terms=req.terms, chunks=req.chunks,
        sessions=req.sessions, runs=req.runs, tasks=req.tasks)
