"""Settings -> Privacy: the dictionary of values masked on their way to a
model, the address-book switch, the detectors ticked (the rules, the models
that find what no list names), the detectors' proposals, and the Try box
(app.engine.privacy).

Which models mask is not here: it is each model's own flag
(``ModelConfig.masking``), set on the model's page."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.engine import masking, pii_detect, pii_ner, privacy

router = APIRouter()


class PrivacySettings(BaseModel):
    dictionary: list[dict] = []
    contacts: bool = True
    detectors: list[str] = ["rules"]
    detector_model: str = ""
    places: bool = False


class PreviewRequest(BaseModel):
    text: str = Field(max_length=200_000)


class SuggestionRequest(BaseModel):
    text: str = Field(max_length=500)
    action: str


def _out(settings: dict) -> dict:
    """The settings, with what the page needs to offer them: the kinds, the
    in-process models with their downloads, whether their packages are
    there, and the detectors' last problem."""
    return {**settings, "kinds": list(masking.DICTIONARY_KINDS),
            "ner_models": pii_ner.catalog(), "ner_packages": pii_ner.packages_ok(),
            "problem": pii_detect.problem()}


@router.get("")
async def get_privacy() -> dict:
    return _out(await asyncio.to_thread(privacy.load))


@router.put("")
async def put_privacy(body: PrivacySettings) -> dict:
    try:
        saved = await asyncio.to_thread(privacy.save, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _out(saved)


@router.post("/suggestions")
async def resolve_suggestion(body: SuggestionRequest) -> dict:
    """A detector's proposal added to the dictionary, or ignored for good."""
    try:
        return _out(await asyncio.to_thread(privacy.resolve, body.text, body.action))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/preview")
async def preview(body: PreviewRequest) -> dict:
    """What ``text`` looks like on its way to a model that masks: the way to
    trust the dictionary and the detectors without switching the debug trace on."""
    return await privacy.preview(body.text)
