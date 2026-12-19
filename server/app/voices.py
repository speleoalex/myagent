"""Piper voices: the ones installed, the one that reads each language, the
catalog on Hugging Face and the download. This is the only place on the server
that knows how a voice is named and fetched. Settings -> General -> Voice uses it,
and so does install.sh for the first voice (``python -m app.voices``). The
voice satellite keeps a copy of its own, because a standalone client cannot
import the app.

A voice is <name>.onnx + <name>.onnx.json in ``config.VOICES_DIR``, found by
its .onnx. ``Settings.voices`` holds the choice for each language. With no
choice, or when the chosen voice was deleted, the first voice by name reads.
That is a fallback: the setting is never rewritten.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from app import config

log = logging.getLogger(__name__)

BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
CATALOG_URL = BASE_URL + "/voices.json"
# <lang>_<REGION>-<speaker>-<quality>, as rhasspy/piper-voices names them. The
# speaker may hold any letter (pt_PT-tugão-medium) but never a dot, a slash or a
# hyphen, so a valid name is also a safe file name.
NAME = re.compile(r"([a-z]{2,3})_[A-Z]{2,4}-\w+-(x_low|low|medium|high)")
# The largest voice in the catalog is 137 MB, and voices.json is 260 KB. These
# caps leave room for growth and only stop a runaway response.
MAX_VOICE_BYTES = 400 * 1024 * 1024
MAX_CATALOG_BYTES = 8 * 1024 * 1024
TIMEOUT_S = 60

Progress = Callable[[int, int], None]


def valid(name: str) -> bool:
    return bool(NAME.fullmatch(name or ""))


def language_of(name: str) -> str:
    """it_IT-paola-medium -> it. A voice dropped in by hand with another kind
    of name still gets whatever comes before its first underscore."""
    return name.split("_", 1)[0].lower()


def available() -> bool:
    """Whether this server can read with a voice: the piper package is there."""
    return importlib.util.find_spec("piper") is not None


def _installed() -> list[Path]:
    return sorted(config.VOICES_DIR.glob("*.onnx"))


def languages() -> list[str]:
    """The languages a reply can be read in here. Empty means the browser reads."""
    if not available():
        return []
    return sorted({language_of(path.stem) for path in _installed()})


def path_of(name: str) -> Path | None:
    """An installed voice found by its name. None for anything else, a path
    included: the name is matched against the files and never joined to a path."""
    return next((path for path in _installed() if path.stem == name), None)


def voice_for(language: str) -> Path | None:
    """The voice that reads ``language`` ("it", or "it-IT" as browsers write
    it): the chosen one, else the first by name."""
    lang = (language or "").split("-")[0].lower()
    paths = [path for path in _installed() if language_of(path.stem) == lang]
    chosen = config.settings.voices.get(lang)
    return next((path for path in paths if path.stem == chosen), paths[0] if paths else None)


def installed() -> list[dict]:
    """The installed voices. Which one reads each language follows the
    settings, and the page applies voice_for's rule to its unsaved draft."""
    out = []
    for path in _installed():
        try:
            size = path.stat().st_size
        except OSError:  # deleted since the listing
            continue
        out.append({"name": path.stem, "language": language_of(path.stem), "size": size})
    return out


def remove(name: str) -> bool:
    """Delete an installed voice. False when there is none by that name.
    Raises RuntimeError while that voice is still being downloaded."""
    path = path_of(name)
    if path is None:
        return False
    with _job_lock:
        if _job["state"] == "running" and _job["name"] == name:
            raise RuntimeError(f"{name} is still downloading")
    path.unlink(missing_ok=True)
    path.with_suffix(".onnx.json").unlink(missing_ok=True)
    return True


def reason(error: Exception) -> str:
    """Why a request to Hugging Face or a download failed, for the page:
    without the local path an OSError carries."""
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, urllib.error.URLError):
        return str(error.reason)
    if isinstance(error, OSError):
        return error.strerror or type(error).__name__
    return str(error) or type(error).__name__


# ------------------------------------------------------------------ catalog

def _url(name: str) -> str:
    """it_IT-paola-medium -> BASE_URL/it/it_IT/paola/medium/it_IT-paola-medium.
    The caller has validated the name, so it splits into exactly three parts."""
    locale, speaker, quality = name.split("-")
    parts = (language_of(name), locale, speaker, quality, name)
    return BASE_URL + "/" + "/".join(urllib.parse.quote(part) for part in parts)


def _open(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "myagent"})
    return urllib.request.urlopen(request, timeout=TIMEOUT_S)


def catalog() -> list[dict]:
    """The voices published on Hugging Face, one compact entry per voice.
    This is a request to a third party, so it runs only when the user asks for
    it (the "Add a voice" button) and never at startup or on a timer. Raises
    OSError or ValueError when the catalog cannot be read."""
    with _open(CATALOG_URL) as response:
        raw = response.read(MAX_CATALOG_BYTES + 1)
    if len(raw) > MAX_CATALOG_BYTES:
        raise ValueError("the voice catalog is too large")
    out = []
    for name, voice in json.loads(raw).items():
        if not valid(name) or not isinstance(voice, dict):
            continue
        files = voice.get("files") if isinstance(voice.get("files"), dict) else {}
        size = next((entry.get("size_bytes") for path, entry in files.items()
                     if path.endswith(".onnx") and isinstance(entry, dict)), None)
        out.append({"name": name, "language": language_of(name),
                    "quality": NAME.fullmatch(name).group(2),
                    "size": size if isinstance(size, int) else None,
                    # Played by the page straight from Hugging Face, when the
                    # user asks to listen before downloading.
                    "sample": _url(name).rsplit("/", 1)[0] + "/samples/speaker_0.mp3"})
    return sorted(out, key=lambda voice: voice["name"])


# ----------------------------------------------------------------- download

def download(name: str, progress: Progress | None = None) -> Path:
    """Fetch a voice into ``config.VOICES_DIR``. This call blocks.

    The .json comes first because it is tiny: a wrong name fails there in a
    second, not after 60 MB. The .onnx goes through a .part file, because a
    voice is found by its .onnx and an interrupted download must never leave
    one behind."""
    if not valid(name):
        raise ValueError(f"not a Piper voice name: {name!r} (for example it_IT-paola-medium)")
    target = config.VOICES_DIR / f"{name}.onnx"
    url = _url(name)
    config.VOICES_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _fetch(url + ".onnx.json", target.with_suffix(".onnx.json"))
        _fetch(url + ".onnx", target, progress)
    except BaseException:
        if not target.exists():
            target.with_suffix(".onnx.json").unlink(missing_ok=True)
        raise
    return target


def _fetch(url: str, dest: Path, progress: Progress | None = None) -> None:
    part = dest.with_name(dest.name + ".part")
    try:
        with _open(url) as response, open(part, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while chunk := response.read(1 << 20):
                done += len(chunk)
                if done > MAX_VOICE_BYTES:
                    raise ValueError(f"{dest.name} is larger than {MAX_VOICE_BYTES >> 20} MB")
                out.write(chunk)
                if progress:
                    progress(done, total)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


# One download at a time, in the background. A voice is 20-140 MB, so the
# request that starts it returns at once and the page polls job().
_job = {"state": "idle", "name": "", "done": 0, "total": 0, "error": ""}
_job_lock = threading.Lock()


def job() -> dict:
    with _job_lock:
        return dict(_job)


def start_download(name: str) -> dict:
    """Start downloading ``name`` in the background. Raises ValueError for a
    name that is not a Piper voice, and RuntimeError while another voice is
    still downloading."""
    if not valid(name):
        raise ValueError(f"not a Piper voice name: {name!r}")
    with _job_lock:
        if _job["state"] == "running":
            raise RuntimeError(f"{_job['name']} is still downloading")
        _job.update(state="running", name=name, done=0, total=0, error="")
    threading.Thread(target=_run, args=(name,), daemon=True, name="voice-download").start()
    return job()


def _progress(done: int, total: int) -> None:
    with _job_lock:
        _job.update(done=done, total=total)


def _run(name: str) -> None:
    try:
        download(name, _progress)
        outcome = {"state": "done"}
    except Exception as e:  # the network, the disk, a wrong name
        log.warning("voice %s: download failed: %r", name, e)
        outcome = {"state": "error", "error": reason(e)}
    with _job_lock:
        _job.update(outcome)


if __name__ == "__main__":
    # install.sh: ``python -m app.voices check|download <name>``, run from
    # server/ as the service user, so the files land in its MYAGENT_HOME.
    import sys
    if len(sys.argv) != 3 or sys.argv[1] not in ("check", "download"):
        sys.exit("usage: python -m app.voices check|download <name>")
    command, voice_name = sys.argv[1:]
    if command == "check":
        sys.exit(0 if path_of(voice_name) else 1)
    try:
        download(voice_name)
    except (OSError, ValueError) as e:
        sys.exit(f"  Download failed: {reason(e)}")
