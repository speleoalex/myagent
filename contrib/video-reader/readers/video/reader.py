"""A video as text: what is said (the bundled audio reader's transcript) and
what is written on screen (OCR of frames picked where the picture stands
still), plus a ``frames`` view that shows frames to the user.

Frames are picked where the picture does not move: text that slides in, as in
the animated captions of a reel, comes out of OCR in pixel order while it
moves and in the right order once it stops. After the still moments come the
frames just after a cut, then evenly spaced ones.

Some builds of ffmpeg decode video only in hardware (the one of a Jetson):
``MYAGENT_FFMPEG`` names another binary, and one in ``~/.local/bin`` is
preferred when it decodes in software.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import readerkit
from readerkit import (Document, ReaderError, Section, View, have, lines,
                       run_cmd, show_images)

OCR_LANGUAGES = "eng+ita"
# Samples a second for the motion profile, taken at 160 px wide: enough to
# see a still moment, cheap enough for a long video.
SAMPLE_FPS = 4.0
# A change score under this between two samples is a picture standing still.
STILL_SCORE = 0.002
# A change score over this is a cut.
CUT_SCORE = 0.30
# A frame this close to one already picked adds nothing.
MIN_GAP = 0.4
# OCR'd frames: one every 4 s of video, within these bounds.
MIN_OCR_FRAMES, MAX_OCR_FRAMES = 4, 16
# Fewer letters than this in an OCR result is noise, not text.
MIN_TEXT_CHARS = 8
SOFTWARE_DECODERS = ("h264", "hevc", "vp8", "vp9", "mpeg4", "av1")
HARDWARE_MARKS = ("cuvid", "nvv4l2", "nvenc", "vaapi", "v4l2m2m", "videotoolbox")

_ffmpeg: str | None = None


def _decodes_in_software(binary: str) -> bool:
    rc, out, err = run_cmd([binary, "-hide_banner", "-decoders"], timeout=30)
    if rc != 0:
        return False
    for line in (out + err).decode(errors="replace").splitlines():
        parts = line.split()
        if (len(parts) >= 2 and parts[0].startswith("V") and parts[1] in SOFTWARE_DECODERS
                and not any(mark in line for mark in HARDWARE_MARKS)):
            return True
    return False


def ffmpeg() -> str:
    """The ffmpeg that decodes video in software, else the first one found,
    else ''."""
    global _ffmpeg
    if _ffmpeg is None:
        found = [os.environ.get("MYAGENT_FFMPEG", ""),
                 os.path.expanduser("~/.local/bin/ffmpeg"), shutil.which("ffmpeg") or ""]
        found = list(dict.fromkeys(f for f in found if f and os.access(f, os.X_OK)))
        _ffmpeg = next((f for f in found if _decodes_in_software(f)), found[0] if found else "")
    return _ffmpeg


def ffprobe() -> str:
    beside = Path(ffmpeg()).with_name("ffprobe") if ffmpeg() else None
    if beside and os.access(beside, os.X_OK):
        return str(beside)
    return shutil.which("ffprobe") or ""


def clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def parse_clock(text: str) -> float | None:
    """"75", "1:15" or "0:01:15" as seconds."""
    if not re.fullmatch(r"\d+(?::\d{1,2}){0,2}(?:\.\d+)?", text.strip()):
        return None
    seconds = 0.0
    for part in text.strip().split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def probe(path: Path) -> dict:
    """Duration, size of the picture and whether there is sound."""
    if not ffprobe():
        raise ReaderError("ffprobe is not installed (ffmpeg)")
    rc, out, err = run_cmd([ffprobe(), "-v", "error", "-print_format", "json",
                            "-show_format", "-show_streams", str(path)], timeout=60)
    if rc != 0:
        raise ReaderError(f"not a video ffprobe can open: "
                          f"{err.decode(errors='replace').strip()[-200:]}")
    data = json.loads(out or b"{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    try:
        duration = float((data.get("format") or {}).get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return {"duration": duration, "width": video.get("width") or 0,
            "height": video.get("height") or 0, "video": bool(video),
            "audio": any(s.get("codec_type") == "audio" for s in streams)}


def motion(path: Path) -> list[tuple[float, float]]:
    """``[(time, change since the previous sample)]``."""
    vf = f"fps={SAMPLE_FPS},scale=160:-2,select='gte(scene,0)',metadata=print:file=-"
    rc, out, err = run_cmd([ffmpeg(), "-v", "error", "-nostats", "-i", str(path), "-an",
                            "-vf", vf, "-f", "null", "-"], timeout=900)
    text = (out + err).decode(errors="replace")
    times = [float(x) for x in re.findall(r"pts_time:([0-9.]+)", text)]
    scores = [float(x) for x in re.findall(r"scene_score=([0-9.]+)", text)]
    return list(zip(times, scores))


def still_moments(profile: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """``[(middle, length)]`` of the stretches where the picture stands still."""
    step = 1.0 / SAMPLE_FPS
    still = [t for (t, s), (_, after) in zip(profile, profile[1:])
             if s <= STILL_SCORE and after <= STILL_SCORE]
    groups: list[list[float]] = []
    for t in still:
        if groups and t - groups[-1][-1] <= step * 2.5:
            groups[-1].append(t)
        else:
            groups.append([t])
    return [((g[0] + g[-1]) / 2, g[-1] - g[0] + step) for g in groups]


def pick_times(profile: list[tuple[float, float]], start: float, end: float,
               count: int) -> list[float]:
    """``count`` moments in ``[start, end]``: the longest still stretches,
    then just after each cut, then evenly spaced."""
    inside = [(t, s) for t, s in profile if start <= t <= end]
    picked: list[float] = []

    def add(t: float) -> None:
        t = round(min(max(t, start + 0.1), max(end - 0.1, start)), 2)
        if len(picked) < count and all(abs(t - x) >= MIN_GAP for x in picked):
            picked.append(t)

    for middle, _ in sorted(still_moments(inside), key=lambda m: -m[1]):
        add(middle)
    for t, s in inside:
        if s >= CUT_SCORE:
            add(t + 0.45)
    n = count - len(picked)
    for i in range(n):
        add(start + (end - start) * (i + 1) / (n + 1))
    return sorted(picked)


def grab(path: Path, times: list[float], folder: Path) -> list[tuple[float, Path]]:
    """One JPEG for each moment, at most 1280 px wide."""
    made = []
    for i, t in enumerate(times, 1):
        dest = folder / f"frame-{i:02d}-{clock(t).replace(':', '-')}.jpg"
        for extra in (["-vf", "scale='min(1280,iw)':-2"], []):
            rc, _, _ = run_cmd([ffmpeg(), "-v", "error", "-y", "-ss", str(t), "-i", str(path),
                                "-frames:v", "1", *extra, str(dest)], timeout=240)
            if rc == 0 and dest.is_file() and dest.stat().st_size:
                made.append((t, dest))
                break
    return made


def ocr(image: Path) -> str:
    """The text of a frame, lines in reading order."""
    rc, out, _ = run_cmd(["tesseract", str(image), "stdout", "-l", OCR_LANGUAGES, "tsv"],
                         timeout=120)
    if rc != 0:
        return ""
    found: dict[tuple[int, int, int], list[tuple[int, str]]] = {}
    for row in out.decode(errors="replace").splitlines():
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        try:
            confident = float(cols[10]) >= 35
        except ValueError:
            continue
        word = "\t".join(cols[11:]).strip()
        if word and confident:
            found.setdefault((int(cols[2]), int(cols[3]), int(cols[4])), []).append(
                (int(cols[5]), word))
    return "\n".join(" ".join(w for _, w in sorted(found[k])) for k in sorted(found))


def screen_text(path: Path, info: dict, ctx) -> str:
    """``[m:ss] text`` for every frame whose text differs from the one
    before it."""
    def compute() -> str:
        duration = info["duration"]
        count = max(MIN_OCR_FRAMES, min(MAX_OCR_FRAMES, int(duration // 4)))
        times = pick_times(motion(path), 0.0, duration, count)
        out, previous = [], ""
        for t, frame in grab(path, times, ctx.scratch(path, "ocr-frames")):
            text = " / ".join(ocr(frame).splitlines()).strip()
            if len(re.sub(r"\W", "", text)) >= MIN_TEXT_CHARS and text != previous:
                out.append(f"[{clock(t)}] {text}")
                previous = text
        return "\n".join(out)
    return ctx.cached(path, "screen-text", compute)


def transcript(path: Path, ctx) -> Document | None:
    """The bundled audio reader's document for the sound of the video."""
    entry = readerkit.readers().get("audio")
    return readerkit.load(entry["folder"]).read(path, ctx) if entry else None


def frames_view(path: Path, info: dict) -> View:
    def run(ctx, rest: str) -> str:
        start, end = 0.0, info["duration"]
        if rest:
            bounds = [parse_clock(p) for p in re.split(r"\s*(?:-|–|to)\s*", rest.strip(), 1)]
            if None in bounds:
                return f"ERROR: '{rest}' is not a time: write frames 1:20 or frames 1:00-2:00."
            start = bounds[0]
            end = bounds[1] if len(bounds) == 2 else start
        if end <= start:
            times = [start]
        else:
            times = pick_times(motion(path), start, end, readerkit.MAX_IMAGES)
        made = dict((f, t) for t, f in grab(path, times, ctx.scratch(path, "frames")))
        if not made:
            return f"ERROR: ffmpeg wrote no frame of {path.name} ({ffmpeg()})."
        # A still picture gives the same frame twice: show_images keeps one.
        kept = readerkit.unique_files(list(made))
        when = ", ".join(clock(made[f]) for f in kept[:readerkit.MAX_IMAGES])
        head, _, markers = show_images(ctx, kept, path.name).partition("\n")
        return f"{head} At {when}.\n{markers}"
    return View("frames of the video shown to the user (frames 1:20 = that moment, "
                "frames 1:00-2:00 = that stretch)", run)


def read(path: Path, ctx) -> Document:
    if not ffmpeg():
        raise ReaderError("ffmpeg is not installed")
    info = probe(path)
    if not info["video"]:
        speech = transcript(path, ctx)
        if speech is None:
            raise ReaderError("no picture, and no audio reader for the sound")
        return speech
    summary = f"video {clock(info['duration'])}, {info['width']}x{info['height']}"
    sections, notes = [], []
    if not info["audio"]:
        notes.append("No sound.")
    else:
        # The audio reader raises when it cannot transcribe (whisper not
        # installed): that loses the speech, not the text on screen.
        try:
            speech = transcript(path, ctx)
            if speech is None:
                notes.append("The speech is not read: there is no audio reader.")
        except ReaderError as e:
            speech = None
            notes.append(f"The speech is not read: {e}.")
        if speech is not None:
            language = re.search(r"language (\w+)", speech.summary or "")
            summary += f", language {language.group(1)}" if language else ""
            said = speech.sections[0].blocks() if speech.sections else []
            if said:
                sections.append(Section(title="speech", heading="## Speech",
                                        load=lambda: said))
            else:
                notes.append("No speech recognized.")
    if have("tesseract"):
        sections.append(Section(title="text on screen", heading="## Text on screen",
                                load=lambda: lines(screen_text(path, info, ctx)
                                                or "No text found on screen.")))
    else:
        notes.append("The text on screen is not read: OCR is not installed (tesseract).")
    if len(sections) == 1:
        # A title is how `more` picks one of several parts, and the file_read tool
        # prints a lone part's title after the summary ("1 sheet "Costi"").
        sections[0].title = ""
    return Document(kind="video", sections=sections, unit="part", summary=summary,
                    notes=notes, views={"frames": frames_view(path, info)})
