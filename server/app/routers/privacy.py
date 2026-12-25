"""Settings -> Privacy: the dictionary of values masked on their way to a
model, the address-book switch, the detectors ticked (the rules, the models
that find what no list names), those models' download, removal and memory,
the detectors' proposals, and the Try box (app.engine.privacy).

Which models mask is not here: it is each model's own flag
(``ModelConfig.masking``), set on the model's page."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.engine import masking, pii_detect, pii_formats, pii_ner, privacy

router = APIRouter()


class PrivacySettings(BaseModel):
    #: Every field is optional and None means "not named": the router dumps what
    #: the request carried alone (``exclude_unset``), and privacy.save keeps what
    #: is stored for a field it does not see. A page sends them all; a script
    #: that changes one switch must not empty the dictionary.
    dictionary: list[dict] | None = None
    #: The rules of the user's: a pattern, the kind of placeholder it earns and
    #: the check that tells a value from a look-alike (pii_formats.user_rule).
    rules: list[dict] | None = None
    contacts: bool | None = None
    detectors: list[str] | None = None
    detector_model: str | None = None
    unload_idle: bool | None = None
    places: bool | None = None
    #: Whether the names written in a picture are covered too, as they are in
    #: the text. Off, a masked call sends its pictures as they are.
    pictures: bool | None = None
    #: Whether the faces in a picture are covered as well. Off by default: it
    #: is the one part of the promise this server keeps only with OpenCV
    #: installed, and with it on and no detector the picture is not sent.
    faces: bool | None = None


class PreviewRequest(BaseModel):
    text: str = Field(max_length=200_000)


class SuggestionRequest(BaseModel):
    text: str = Field(max_length=500)
    action: str


def _out(settings: dict) -> dict:
    """The settings, with what the page needs to offer them: the kinds and the
    checks a rule may name, the in-process models with their downloads, whether
    their packages are there, and the detectors' last problem."""
    return {**settings, "kinds": list(masking.DICTIONARY_KINDS),
            "checks": list(pii_formats.CHECKS),
            "ner_models": pii_ner.catalog(), "ner_packages": pii_ner.packages_ok(),
            "problem": pii_detect.problem()}


@router.get("")
async def get_privacy() -> dict:
    return _out(await asyncio.to_thread(privacy.load))


@router.put("")
async def put_privacy(body: PrivacySettings) -> dict:
    try:
        saved = await asyncio.to_thread(privacy.save,
                                        body.model_dump(exclude_unset=True))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _out(saved)


def _model_or_404(model_id: str) -> None:
    if model_id not in pii_ner.MODELS:
        raise HTTPException(404, f"unknown model '{model_id}'")


@router.post("/models/{model_id}/download", status_code=202)
async def download_model(model_id: str) -> dict:
    """Fetch a model's files without ticking it: ticking saves and downloads
    too, this is for having one ready (a big one) before choosing it. The
    page follows the progress in ``ner_models``."""
    _model_or_404(model_id)
    pii_ner.start_download(model_id)
    return _out(await asyncio.to_thread(privacy.load))


@router.post("/models/{model_id}/unload")
async def unload_model(model_id: str) -> dict:
    """Give a loaded model's memory back, its files kept: the next call that
    needs it loads it again in a few seconds. Not a Delete: the files stay,
    so this is no change to what is ticked."""
    _model_or_404(model_id)
    await asyncio.to_thread(pii_ner.unload, model_id)
    return _out(await asyncio.to_thread(privacy.load))


@router.delete("/models/{model_id}")
async def delete_model(model_id: str) -> dict:
    """Give a model's disk space back. 409 while it is ticked or downloading:
    untick it, or wait for the download to end."""
    _model_or_404(model_id)
    try:
        await asyncio.to_thread(pii_ner.remove, model_id)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return _out(await asyncio.to_thread(privacy.load))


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


class FileRequest(BaseModel):
    #: A data: URI, the shape an attached file has — a picture, a PDF, a sheet.
    #: Nothing is stored: the answer exists for as long as the window that
    #: asked for it.
    data: str = Field(max_length=40_000_000)
    #: Its name, read for the extension that picks the reader alone.
    name: str = Field(default="", max_length=255)


@router.post("/file")
async def file(body: FileRequest, request: Request) -> dict:
    """The same Try box for a file of any kind: a picture comes back with the
    values written in it covered, any other file as the text its reader takes
    out of it, masked like any text."""
    registry = request.app.state.tool_registry
    try:
        return await privacy.file_preview(body.data, body.name,
                                          registry.tool_env_for_index())
    except ValueError as e:
        raise HTTPException(400, str(e))
