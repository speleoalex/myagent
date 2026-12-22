"""A PDF, one section per page.

``pdftotext -layout`` keeps a table row on one line ("Clutch cover bolt
15-22  1.5-2.2"); plain pdftotext puts every cell on its own line and a
torque table stops saying which value belongs to which bolt. A page with no
text layer is a scan: it is read by OCR only when shown, and once.
"""
import re
from pathlib import Path

from readerkit import (count, MAX_IMAGES, VIEWABLE_IMAGES, Document, ReaderError, Section,
                       View, have, lines, run_cmd, show_images)

OCR_LANGUAGES = "eng+ita"
# Pages per pdfimages run of the images view: a scanned manual has one
# full-page picture per page, and extracting all 214 to show eight is waste.
IMAGE_STEP = 10


def normalize_layout(text: str) -> str:
    """``-layout`` pads with the page geometry (45% of a scanned manual was
    indentation): whitespace runs become two spaces, at most one blank line."""
    out, blank = [], 0
    for line in text.splitlines():
        line = re.sub(r"[ \t]{2,}", "  ", line).strip()
        if not line:
            blank += 1
            if blank == 1:
                out.append("")
            continue
        blank = 0
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def page_count(path: Path) -> int:
    rc, out, _ = run_cmd(["pdfinfo", str(path)])
    m = re.search(r"^Pages:\s+(\d+)", out.decode(errors="replace"), re.M) if rc == 0 else None
    return int(m.group(1)) if m else 0


def ocr_page(path: Path, number: int, ctx) -> str:
    def compute() -> str:
        folder = ctx.scratch(path, f"ocr-{number}")
        base = folder / "page"
        run_cmd(["pdftoppm", "-png", "-r", "150", "-f", str(number), "-l", str(number),
                 str(path), str(base)], timeout=60)
        rendered = sorted(folder.glob("page*.png"))
        if not rendered:
            return ""
        rc, out, _ = run_cmd(["tesseract", str(rendered[0]), "stdout", "-l", OCR_LANGUAGES],
                             timeout=120)
        return out.decode(errors="replace").strip() if rc == 0 else ""
    return ctx.cached(path, f"ocr-{number}", compute)


def _image_view(path: Path, total: int) -> View | None:
    rc, out, _ = run_cmd(["pdfimages", "-list", str(path)])
    if rc != 0 or len(out.splitlines()) <= 2:
        return None

    def run(ctx, rest: str) -> str:
        m = re.match(r"(\d+)(?:\s*-\s*(\d+))?", rest.strip())
        first = int(m.group(1)) if m else 1
        last = min(total, int(m.group(2))) if m and m.group(2) else total
        if not 1 <= first <= total:
            return f"ERROR: page {first} does not exist: the PDF has {total} pages."
        folder = ctx.scratch(path, f"images-{first}")
        files, page = [], first
        while page <= last and len(files) < MAX_IMAGES:
            end = min(last, page + IMAGE_STEP - 1)
            files += _extract_images(path, folder, page, end)
            page = end + 1
        title = f"{path.name}, page {first}" + (f"-{page - 1}" if page - 1 > first else "")
        text = show_images(ctx, files, title)
        return (text, f"images {page}") if page <= last else text

    return View("the pictures in the document, shown to the user", run)


def _extract_images(path: Path, folder: Path, first: int, last: int) -> list[Path]:
    """Pictures of pages first-last, alpha masks and unviewable streams left out."""
    rc, out, _ = run_cmd(["pdfimages", "-list", "-f", str(first), "-l", str(last), str(path)])
    kinds = {}
    for row in out.decode(errors="replace").splitlines() if rc == 0 else ():
        parts = row.split()
        if len(parts) > 2 and parts[0].isdigit() and parts[1].isdigit():
            kinds[(int(parts[0]), int(parts[1]))] = parts[2]
    prefix = folder / f"p{first}"
    run_cmd(["pdfimages", "-all", "-p", "-f", str(first), "-l", str(last),
             str(path), str(prefix)], timeout=90)
    keep = []
    for f in sorted(folder.glob(f"p{first}-*")):
        m = re.match(rf"p{first}-(\d+)-(\d+)\.", f.name)
        if (m and kinds.get((int(m.group(1)), int(m.group(2))), "image") == "image"
                and f.suffix.lower() in VIEWABLE_IMAGES):
            keep.append(f)
    return keep


def read(path: Path, ctx) -> Document:
    if not have("pdftotext"):
        raise ReaderError("pdftotext is not installed (package poppler-utils)")
    rc, out, err = run_cmd(["pdftotext", "-layout", str(path), "-"], timeout=120)
    if rc != 0:
        reason = err.decode(errors="replace").strip()[:200] or f"exit {rc}"
        raise ReaderError(f"pdftotext could not read {path.name}: {reason}")
    pages = [normalize_layout(p) for p in out.decode(errors="replace").split("\x0c")]
    while pages and not pages[-1].strip():
        pages.pop()
    total = max(len(pages), page_count(path))
    if not total:
        raise ReaderError(f"{path.name} has no pages")
    pages += [""] * (total - len(pages))
    blank = [n for n, text in enumerate(pages, 1) if not text.strip()]
    can_ocr = have("pdftoppm") and have("tesseract")
    notes = []
    if blank and can_ocr:
        notes.append(f"{len(blank)} of {total} pages have no text layer and are read by OCR.")
    elif blank:
        notes.append(f"{len(blank)} of {total} pages have no text layer (a scan) and "
                     f"cannot be read: OCR is not installed (tesseract, pdftoppm).")

    def page_blocks(number: int, text: str):
        if not text.strip() and can_ocr:
            text = ocr_page(path, number, ctx)
        return lines(text) if text.strip() else []

    sections = [Section(heading=f"## Page {n}", load=lambda n=n, t=text: page_blocks(n, t),
                        slow=can_ocr and not text.strip())
                for n, text in enumerate(pages, 1)]
    views = {}
    images = _image_view(path, total) if have("pdfimages") else None
    if images:
        views["images"] = images
    return Document(kind="pdf", sections=sections, unit="page", block="line",
                    summary=f"PDF, {count(total, 'page')}",
                    notes=notes, views=views)
