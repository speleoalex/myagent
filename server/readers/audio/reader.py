"""Audio as text: the speech transcribed by faster-whisper, one segment a line.

Also the server's transcriber (readerkit.py --serve, app/speech.py): the
microphone of the chat, the satellites and voice messages go through
``transcribe`` here, with whisper loaded once for the life of the worker.
"""
import os
import tempfile
from pathlib import Path

from readerkit import Document, ReaderError, Section, have, lines, run_cmd

# Detection above this wins over the caller's preferred language. Whisper is
# confident on real foreign speech (Italian TTS: it 0.998) and unsure on short
# clips, where it guesses wrong: "Ciao, come stai?" over 6 s came out as
# Portuguese at 0.70, and a 2.4 s "Ciao!" put Italian at 0.04.
CONFIDENT_DETECTION = 0.9

_whisper = None


def pick_language(detected: str, probability: float, preferred: str | None,
                  supported) -> str | None:
    """The language to transcribe in when it is not the detected one, else
    None. ``preferred`` is a hint (the UI's language, a Telegram user's app
    language), never a command: whisper forced into the wrong language does
    not fail, it translates, so a confident detection overrides it."""
    preferred = (preferred or "").split("-")[0].strip().lower()
    if (not preferred or preferred not in supported or preferred == detected
            or probability >= CONFIDENT_DETECTION):
        return None
    return preferred


def whisper_model():
    """The whisper model, loaded once per process."""
    global _whisper
    if _whisper is None:
        try:
            from faster_whisper import WhisperModel
        except Exception as e:
            raise ReaderError(f"faster-whisper is not installed ({e}); to install it: "
                              f"<app>/server/.venv/bin/pip install faster-whisper") from e
        # Every core: ctranslate2 takes 4 by default, and on the i7-1360P (16)
        # a 3 s sentence went from 5.7 s to 4.2 s with all of them.
        _whisper = WhisperModel(os.environ.get("MYAGENT_WHISPER_MODEL", "small"),
                                device="cpu", compute_type="int8",
                                cpu_threads=os.cpu_count() or 0)
    return _whisper


def transcribe(path: Path, language: str | None = None) -> tuple[str, str]:
    """``(text, language)``, one speech segment a line. Any codec is first
    turned into 16 kHz mono WAV by ffmpeg, so whisper's own decoder does not
    have to know every container."""
    with tempfile.TemporaryDirectory(prefix="myagent_transcribe_") as tmp:
        audio = str(path)
        if have("ffmpeg"):
            wav = Path(tmp) / "audio.16k.wav"
            rc, _, _ = run_cmd(["ffmpeg", "-nostdin", "-y", "-i", str(path), "-vn",
                                "-ar", "16000", "-ac", "1", str(wav)], timeout=600)
            if rc == 0 and wav.exists():
                audio = str(wav)
        model = whisper_model()
        # The VAD filter drops what is not speech. Without it whisper does not
        # return nothing on silence, it returns a stock phrase from its
        # training subtitles ("Sottotitoli e revisione a cura di QTSS").
        segments, info = model.transcribe(audio, vad_filter=True)
        # Detection happens before returning and decoding is lazy, so a second
        # call costs one detection, not a transcription.
        preferred = pick_language(info.language, info.language_probability,
                                  language, model.supported_languages)
        if preferred:
            segments, info = model.transcribe(audio, language=preferred, vad_filter=True)
        text = "\n".join(seg.text.strip() for seg in segments if seg.text.strip())
    return text, getattr(info, "language", "") or ""


def duration(path: Path) -> str:
    rc, out, _ = run_cmd(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)], timeout=30)
    try:
        seconds = int(float(out.decode().strip())) if rc == 0 else 0
    except ValueError:
        return ""
    return f"{seconds // 60}:{seconds % 60:02d}" if seconds else ""


def read(path: Path, ctx) -> Document:
    def compute() -> str:
        text, language = transcribe(path, ctx.language)
        return f"{language}\n{text}"

    language, _, text = ctx.cached(path, "transcript", compute).partition("\n")
    length = duration(path) if have("ffprobe") else ""
    summary = "audio" + (f" {length}" if length else "") + (f", language {language}" if language else "")
    numbered = lines(text) if text.strip() else []
    notes = ["Transcript:" if numbered else "No speech recognized."]
    return Document(kind="audio", sections=[Section(load=lambda: numbered)],
                    summary=summary, notes=notes)
