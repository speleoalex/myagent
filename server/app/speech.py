"""Speech to text for every path that receives a voice message: the chat's
microphone (``POST /api/chat/transcribe``), the voice satellite and Telegram
voice notes (the connectors plugin calls this module).

The work is done by the bundled ``document_extract`` tool, which the registry
runs as a subprocess with a timeout and a guaranteed kill: faster-whisper sits
on a heavy native library (ctranslate2), and a segfault in the server process
would take down every chat. Called directly rather than through an agent's
granted tools, because this is transport plumbing, like the executor writing
attachments to disk, not something a model decided to do.
"""
from __future__ import annotations

import importlib.util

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
