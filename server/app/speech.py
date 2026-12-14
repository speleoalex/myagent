"""Speech for the server: to text for every path that receives a voice
message (the chat's microphone, ``POST /api/chat/transcribe``, the voice
satellite and Telegram voice notes, through the connectors plugin), and from
text for the chat's spoken replies (``POST /api/chat/speak``).

The work is done by the bundled ``document_extract`` tool, which the registry
runs as a subprocess with a timeout and a guaranteed kill: faster-whisper sits
on a heavy native library (ctranslate2), and a segfault in the server process
would take down every chat. Called directly rather than through an agent's
granted tools, because this is transport plumbing, like the executor writing
attachments to disk, not something a model decided to do.
"""
from __future__ import annotations

import importlib.util
import io
import threading
import wave
from pathlib import Path

from app import config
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


async def transcribe(tool_registry, content: bytes, name: str,
                     language: str | None = None) -> str:
    """The text spoken in ``content``, or "" when no speech was recognized.
    ``language`` is the one the speaker most likely uses; a confident
    detection of another wins. Raises RuntimeError when the transcription
    itself fails."""
    path = store_attachment(content, name, "audio")
    if not path:
        raise RuntimeError("could not store the audio file")
    args = {"path": path}
    if language:
        args["language"] = language
    out = await tool_registry.execute("document_extract", args)
    if out.startswith("ERROR"):
        raise RuntimeError(out[:200])
    # Output is "# <name>\n\n_Audio transcription…_\n\n<text>": keep the text.
    parts = out.split("\n\n", 2)
    text = (parts[2] if len(parts) > 2 else out).strip()
    return "" if text == _NO_SPEECH else text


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


def voice_languages() -> list[str]:
    """The languages a reply can be read in here: those with a Piper voice
    installed, when the package is there too. Empty = the browser reads."""
    if importlib.util.find_spec("piper") is None:
        return []
    return sorted({p.name.split("_")[0].lower()
                   for p in config.VOICES_DIR.glob("*.onnx")})


def _voice_for(language: str) -> Path | None:
    """The first voice, by name, whose locale starts with ``language``
    (it_IT-paola-medium for "it"). Piper names voices <lang>_<REGION>-..."""
    lang = (language or "").split("-")[0].lower()
    for path in sorted(config.VOICES_DIR.glob("*.onnx")):
        if path.name.split("_")[0].lower() == lang:
            return path
    return None


def _release_voice() -> None:
    global _voice, _voice_path
    with _voice_lock:
        _voice, _voice_path = None, None


def synthesize(text: str, language: str) -> bytes:
    """``text`` read aloud as a WAV file, in the voice installed for
    ``language``. Blocking (run it in a thread). Raises LookupError when no
    voice speaks that language."""
    global _voice, _voice_path, _idle_timer
    path = _voice_for(language)
    if path is None:
        raise LookupError(f"no voice for language {language!r}")
    buf = io.BytesIO()
    with _voice_lock:
        if _voice_path != path:
            from piper import PiperVoice
            _voice, _voice_path = PiperVoice.load(str(path)), path
        with wave.open(buf, "wb") as out:
            _voice.synthesize_wav(text, out)
        if _idle_timer is not None:
            _idle_timer.cancel()
        _idle_timer = threading.Timer(VOICE_IDLE_S, _release_voice)
        _idle_timer.daemon = True
        _idle_timer.start()
    return buf.getvalue()
