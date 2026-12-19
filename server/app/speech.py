"""Speech for the server: to text for every path that receives a voice
message (the chat's microphone, ``POST /api/chat/transcribe``, the voice
satellite and Telegram voice notes, through the connectors plugin), and from
text for the chat's spoken replies (``POST /api/chat/speak``).

The transcription is the ``document_extract`` tool's (``extract_audio``), run
as ``extract.py --serve``: a process of its own that keeps whisper loaded
between messages. Its own, because faster-whisper sits on a heavy native
library (ctranslate2), and a segfault in the server process would take down
every chat. Started directly rather than through an agent's granted tools,
because this is transport plumbing, like the executor writing attachments to
disk, not something a model decided to do.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import io
import json
import os
import re
import signal
import sys
import threading
import wave
from pathlib import Path

from app import config, voices
from app.storage.attachments import store_attachment

# The largest recording accepted, decoded. Same reasoning as the Telegram
# channel's download cap: past this a voice message is a mistake, and a 15 MB
# recording would take whisper minutes on a CPU.
MAX_AUDIO = 15 * 1024 * 1024

# What document_extract writes when whisper heard nothing. It must not reach an
# agent as if the user had said it.
_NO_SPEECH = "_(no speech recognized)_"


def transcription_available(tool_registry) -> bool:
    """Whether a voice message can be transcribed here. The tool runs on the
    app's virtualenv, the same one this process runs on, so finding the
    package here means the tool finds it too."""
    return (tool_registry.get_definition("document_extract") is not None
            and importlib.util.find_spec("faster_whisper") is not None)


# Loading whisper and starting its process were 3 s of the 7 s a sentence
# took (i7-1360P, whisper small, 3 s of speech): a hands-free conversation paid
# them at every sentence. The worker is dropped after this long unused, for the
# Orin, where about 1 GB is free with the LLM loaded.
WHISPER_IDLE_S = 600
# The tool's own timeout. Past it the worker is stuck: killed, with ffmpeg.
TRANSCRIBE_TIMEOUT_S = 300

_worker: asyncio.subprocess.Process | None = None
_worker_lock = asyncio.Lock()
_worker_idle: asyncio.TimerHandle | None = None


async def transcribe(tool_registry, content: bytes, name: str,
                     language: str | None = None) -> str:
    """The text spoken in ``content``, or "" when no speech was recognized.
    ``language`` is the one the speaker most likely uses; a confident
    detection of another wins. Raises RuntimeError when the transcription
    itself fails."""
    return (await transcription(tool_registry, content, name, language))[0]


async def transcription(tool_registry, content: bytes, name: str,
                        language: str | None = None) -> tuple[str, str]:
    """``transcribe``, plus the language the speech was transcribed in ("" when
    unknown): the chat reads its reply in it, not in the UI's language."""
    path = store_attachment(content, name, "audio")
    if not path:
        raise RuntimeError("could not store the audio file")
    request = {"path": str(config.workspace_dir() / path), "language": language}
    # One at a time: whisper already uses every core, and a reply line is
    # matched to its request only by order.
    async with _worker_lock:
        out = await _ask_worker(tool_registry, request)
    # Output is "# <name>\n\n_Audio transcription · language: xx_\n\n<text>".
    parts = out.split("\n\n", 2)
    text = (parts[2] if len(parts) > 2 else out).strip()
    heard = re.search(r"language: ([a-z]{2,3})(?![a-z])", parts[1]) if len(parts) > 2 else None
    return ("" if text == _NO_SPEECH else text), (heard.group(1) if heard else "")


async def _ask_worker(tool_registry, request: dict) -> str:
    global _worker
    if _worker_idle is not None:
        _worker_idle.cancel()
    try:
        if _worker is None or _worker.returncode is not None:
            _worker = await _start_worker(tool_registry)
        _worker.stdin.write(json.dumps(request).encode() + b"\n")
        await _worker.stdin.drain()
        line = await asyncio.wait_for(_worker.stdout.readline(), TRANSCRIBE_TIMEOUT_S)
        reply = json.loads(line) if line else {"error": "the transcriber stopped (see the server log)"}
    except (asyncio.TimeoutError, OSError, ValueError) as e:
        _stop_worker()
        raise RuntimeError(f"transcription failed: {e or 'timed out'}") from e
    except BaseException:
        # Cancelled: the reply still to come would answer the next request.
        _stop_worker()
        raise
    if not line:
        _stop_worker()
    else:
        _schedule_idle_stop()
    if "error" in reply:
        raise RuntimeError(reply["error"][:200])
    return reply["text"]


async def _start_worker(tool_registry) -> asyncio.subprocess.Process:
    """``extract.py --serve`` from where the registry finds the tool, so a
    user's copy of it is the one that runs, with the tools' environment. Its
    stderr is the server's: a crash shows in the server log. A session of its
    own, so a kill takes its ffmpeg too."""
    folder = tool_registry.tool_dir("document_extract")
    script = Path(folder) / "extract.py" if folder else None
    if script is None or not script.exists():
        raise RuntimeError("document_extract not found")
    return await asyncio.create_subprocess_exec(
        sys.executable, str(script), "--serve",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        env={**os.environ, **tool_registry.tool_env_for_index()},
        # A reply is one line: an hour of voice note is some 300 KB of text.
        start_new_session=True, limit=4 * 1024 * 1024)


def _schedule_idle_stop() -> None:
    global _worker_idle
    _worker_idle = asyncio.get_running_loop().call_later(WHISPER_IDLE_S, _stop_worker)


def _stop_worker() -> None:
    global _worker
    proc, _worker = _worker, None
    if proc is not None and proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


# ------------------------------------------------------------------ synthesis
# Piper runs IN this process, unlike whisper: a reply is read one sentence at a
# time while it streams, and loading the voice costs 0.9 s against 0.3 s for a
# sentence, so a subprocess per sentence would triple the wait for the first
# word. onnxruntime on a fixed CPU model is not the crash risk ctranslate2 is.
# The voice is dropped after a quiet spell: on the Orin about 1 GB is free with
# the LLM loaded, and a speaker nobody uses should not hold 100 MB of it.
VOICE_IDLE_S = 600
# One request, one sentence or one reply read on demand: past this it is a
# mistake, and the synthesis would hold the voice for minutes.
MAX_SPEAK_CHARS = 4000

_voice = None
_voice_path: Path | None = None
_voice_lock = threading.Lock()
_idle_timer: threading.Timer | None = None


def release_voice() -> None:
    """Drop the loaded voice: the next sentence loads the voice it needs. Call
    it after deleting a voice, so a deleted file does not stay in memory."""
    global _voice, _voice_path
    with _voice_lock:
        _voice, _voice_path = None, None


def synthesize(text: str, language: str, voice: str = "") -> bytes:
    """``text`` read aloud as a WAV file, by ``voice`` when one is named (the
    Settings page trying a voice), else by the voice that reads ``language``.
    This call blocks, so run it in a thread. Raises LookupError when there is
    no such voice."""
    global _voice, _voice_path, _idle_timer
    path = voices.path_of(voice) if voice else voices.voice_for(language)
    if path is None:
        raise LookupError(f"no voice {voice!r}" if voice else f"no voice for language {language!r}")
    buf = io.BytesIO()
    with _voice_lock:
        if _voice_path != path:
            from piper import PiperVoice
            _voice, _voice_path = PiperVoice.load(str(path)), path
        with wave.open(buf, "wb") as out:
            _voice.synthesize_wav(text, out)
        if _idle_timer is not None:
            _idle_timer.cancel()
        _idle_timer = threading.Timer(VOICE_IDLE_S, release_voice)
        _idle_timer.daemon = True
        _idle_timer.start()
    return buf.getvalue()
