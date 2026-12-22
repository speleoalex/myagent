"""A picture: its size and the text written in it (OCR).

What it shows is not described: that needs a model with vision.
"""
from pathlib import Path

from readerkit import Document, Section, have, lines, run_cmd

OCR_LANGUAGES = "eng+ita"


def read(path: Path, ctx) -> Document:
    summary = "image"
    if have("identify"):
        rc, out, _ = run_cmd(["identify", "-format", "%wx%h ", str(path)], timeout=20)
        if rc == 0 and out.strip():
            summary += f" {out.decode(errors='replace').split()[0]} px"
    notes = []
    text = ""
    if have("tesseract"):
        def compute() -> str:
            rc, out, _ = run_cmd(["tesseract", str(path), "stdout", "-l", OCR_LANGUAGES],
                                 timeout=120)
            return out.decode(errors="replace").strip() if rc == 0 else ""
        text = ctx.cached(path, "ocr", compute)
        notes.append("Text found by OCR:" if text else "No text found in the picture.")
    else:
        notes.append("The text in the picture cannot be read: OCR is not installed (tesseract).")
    numbered = lines(text) if text else []
    return Document(kind="image", sections=[Section(load=lambda: numbered)],
                    summary=summary, notes=notes)
