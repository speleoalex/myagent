"""The voices that read replies aloud (Settings -> General -> Voice): the ones
installed and the download job, the catalog on Hugging Face, and
deleting one. Which voice reads each language is a setting
(``Settings.voices``), saved with the page. Everything else is in app/voices.py.
"""
import asyncio
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import speech, voices

log = logging.getLogger(__name__)
router = APIRouter()


class DownloadRequest(BaseModel):
    name: str


@router.get("")
async def list_voices() -> dict:
    return {"available": voices.available(), "installed": voices.installed(),
            "download": voices.job()}


@router.get("/catalog")
async def voice_catalog() -> list[dict]:
    try:
        return await asyncio.to_thread(voices.catalog)
    except (OSError, ValueError) as e:
        log.warning("Voice catalog unavailable: %r", e)
        raise HTTPException(502, f"The voice catalog could not be read: {voices.reason(e)}")


@router.post("/download")
async def download_voice(req: DownloadRequest) -> dict:
    if not voices.available():
        raise HTTPException(503, "Speech synthesis is not installed")
    try:
        return voices.start_download(req.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@router.delete("/{name}")
async def delete_voice(name: str) -> dict:
    try:
        removed = voices.remove(name)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    if not removed:
        raise HTTPException(404, f"No voice named {name!r}")
    speech.release_voice()
    return {"ok": True}
