"""A picture: its size and the text written in it (OCR).

What it shows is not described: that needs a model with vision.

HEIC (the photos of an iPhone) is first turned into a PNG, which tesseract
and identify can open, by the first converter installed that manages it.
"""
from pathlib import Path

from readerkit import Document, Section, have, lines, run_cmd

OCR_LANGUAGES = "eng+ita"
CONVERTED = {".heic", ".heif"}
# heif-dec is libheif's own (heif-convert before 1.17), sips is macOS's, and
# ffmpeg reads HEIC from 7.0 on, where it decodes HEVC in software: the
# Jetson's build decodes it only in hardware, and fails on a picture.
CONVERTERS = (["heif-dec", "{src}", "{dst}"], ["heif-convert", "{src}", "{dst}"],
              ["magick", "{src}[0]", "{dst}"], ["convert", "{src}[0]", "{dst}"],
              ["sips", "-s", "format", "png", "{src}", "--out", "{dst}"],
              ["ffmpeg", "-v", "error", "-y", "-i", "{src}", "-frames:v", "1", "{dst}"])


def as_png(path: Path, ctx) -> Path | None:
    """``path`` as a PNG, kept while the file is unchanged; None when no
    converter manages it."""
    done = ctx.kept(path, "png") / f"{path.stem}.png"
    for command in CONVERTERS:
        if done.is_file() and done.stat().st_size:
            return done
        if have(command[0]):
            rc, _, _ = run_cmd([arg.replace("{src}", str(path)).replace("{dst}", str(done))
                                for arg in command], timeout=120)
            if rc:
                done.unlink(missing_ok=True)  # half written: not for the next one
    return done if done.is_file() and done.stat().st_size else None


def read(path: Path, ctx) -> Document:
    summary = "image"
    picture = as_png(path, ctx) if path.suffix.lower() in CONVERTED else path
    if picture is None:
        return Document(kind="image", sections=[Section(load=list)], summary=summary,
                        notes=["The picture cannot be opened: HEIC needs heif-dec "
                               "(libheif-examples) or ImageMagick."])
    if have("identify"):
        rc, out, _ = run_cmd(["identify", "-format", "%wx%h ", str(picture)], timeout=20)
        if rc == 0 and out.strip():
            summary += f" {out.decode(errors='replace').split()[0]} px"
    notes = []
    text = ""
    if have("tesseract"):
        def compute() -> str:
            rc, out, _ = run_cmd(["tesseract", str(picture), "stdout", "-l", OCR_LANGUAGES],
                                 timeout=120)
            return out.decode(errors="replace").strip() if rc == 0 else ""
        text = ctx.cached(path, "ocr", compute)
        notes.append("Text found by OCR:" if text else "No text found in the picture.")
    else:
        notes.append("The text in the picture cannot be read: OCR is not installed (tesseract).")
    numbered = lines(text) if text else []
    return Document(kind="image", sections=[Section(load=lambda: numbered)],
                    summary=summary, notes=notes)
