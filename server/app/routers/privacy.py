"""Settings → Privacy: the dictionary of values masked on their way to a
model, the address-book switch, and the Try box (app.engine.privacy).

Which models mask is not here: it is each model's own flag
(``ModelConfig.masking``), set on the model's page."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.engine import masking, privacy

router = APIRouter()


class PrivacySettings(BaseModel):
    dictionary: list[dict] = []
    contacts: bool = True


class PreviewRequest(BaseModel):
    text: str = Field(max_length=200_000)


@router.get("")
async def get_privacy() -> dict:
    return {**privacy.load(), "kinds": list(masking.DICTIONARY_KINDS)}


@router.put("")
async def put_privacy(body: PrivacySettings) -> dict:
    try:
        saved = await asyncio.to_thread(privacy.save, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {**saved, "kinds": list(masking.DICTIONARY_KINDS)}


@router.post("/preview")
async def preview(body: PreviewRequest) -> dict:
    """What ``text`` looks like on its way to a model that masks: the way to
    trust the dictionary without switching the debug trace on."""
    return await asyncio.to_thread(privacy.preview, body.text)
