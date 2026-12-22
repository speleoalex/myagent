"""A presentation, one section per slide.

"Slide 7" is how a presentation is cited, the way a page is for a PDF.
Speaker notes are left out: mapping notesSlideN to slideN needs the
relationship parts, and guessing it by number would give someone's notes to
the wrong slide.
"""
import re
from pathlib import Path

from readerkit import (count, Document, ReaderError, Section, convert, office_images_view,
                       open_zip, xml_root, xml_tag)

CONVERTED = {".ppt", ".odp"}


def slide_order(zf) -> list[str]:
    """Slide parts in presentation order, sorted NUMERICALLY: a lexical sort
    puts slide10 between slide1 and slide2."""
    names = [n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
    return sorted(names, key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))


def slide_blocks(zf, name: str) -> list:
    """A slide's paragraphs, a blank line between two: the same text the
    library has always indexed ("## Slide N", blank, paragraphs)."""
    root = xml_root(zf, name)
    out = []
    for para in (root.iter() if root is not None else ()):
        if xml_tag(para) != "p":
            continue
        text = "".join(node.text or "" for node in para.iter()
                       if xml_tag(node) == "t").strip()
        if text:
            out += [(None, ""), (len(out) // 2 + 1, text)]
    return out


def read(path: Path, ctx) -> Document:
    source = convert(path, ctx, "pptx") if path.suffix.lower() in CONVERTED else path
    with open_zip(source) as zf:
        order = slide_order(zf)
        if not order:
            raise ReaderError(f"{path.name} has no slides")
        slides = [slide_blocks(zf, name) for name in order]
    sections = [Section(heading=f"## Slide {n}", load=lambda b=blocks: b)
                for n, blocks in enumerate(slides, 1)]
    views = {}
    images = office_images_view(source)
    if images:
        views["images"] = images
    return Document(kind="pptx", sections=sections, unit="slide", block="paragraph",
                    summary=f"presentation, {count(len(sections), 'slide')}", views=views)
