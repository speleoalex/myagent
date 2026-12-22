"""A Word document: paragraphs, headings as Markdown, tables one row a line.

stdlib only (a .docx is a ZIP of XML): this is also what the library indexes,
and the library tools run on the system python when the venv is missing.
"""
import re
from pathlib import Path

from readerkit import (count, CELL_SEP, Document, ReaderError, Section, convert, lines,
                       office_images_view, open_zip, xml_root, xml_tag)

CONVERTED = {".doc", ".odt", ".rtf"}


def _para_text(para) -> str:
    """One <w:p> flattened: runs joined, tabs and breaks kept as whitespace."""
    out = []
    for node in para.iter():
        tag = xml_tag(node)
        if tag == "t":
            out.append(node.text or "")
        elif tag == "tab":
            out.append("\t")
        elif tag in ("br", "cr"):
            out.append("\n")
    return "".join(out)


def _heading_level(para) -> int:
    """1-6 if this paragraph uses a Heading style, else 0. Headings become
    Markdown headings: the library turns them into the title of every chunk
    beneath, so a report gets real chunk titles instead of its file name."""
    for node in para.iter():
        if xml_tag(node) != "pStyle":
            continue
        val = next((str(v) for k, v in node.attrib.items()
                    if k.rsplit("}", 1)[-1] == "val"), "")
        m = re.match(r"(?:heading|titolo|titre|berschrift|kop)\s*([1-6])$",
                     val.strip().lower())
        if m:
            return int(m.group(1))
    return 0


def document_text(zf) -> str:
    """Body text of a .docx, in document order."""
    root = xml_root(zf, "word/document.xml")
    if root is None:
        return ""
    for body in root.iter():
        if xml_tag(body) == "body":
            root = body
            break
    out = []
    for node in root:
        tag = xml_tag(node)
        if tag == "p":
            text = _para_text(node).strip()
            level = _heading_level(node) if text else 0
            out.append(f"{'#' * level} {text}" if level else text)
        elif tag == "tbl":
            # One row per line, so a row stays readable as a unit, with a
            # blank line around the table so the library keeps it in one chunk.
            out.append("")
            for row in node:
                if xml_tag(row) != "tr":
                    continue
                cells = [" ".join(_para_text(p).split())
                         for cell in row if xml_tag(cell) == "tc"
                         for p in cell.iter() if xml_tag(p) == "p"]
                cells = [c for c in cells if c]
                if cells:
                    out.append(CELL_SEP.join(cells))
            out.append("")
    text = "\n".join(out).replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{3,}", "\n\n", text)


def read(path: Path, ctx) -> Document:
    source = convert(path, ctx, "docx") if path.suffix.lower() in CONVERTED else path
    with open_zip(source) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ReaderError(f"{path.name} is not a Word document")
        text = document_text(zf)
    numbered = lines(text)
    views = {}
    images = office_images_view(source)
    if images:
        views["images"] = images
    return Document(kind="docx", sections=[Section(load=lambda: numbered)],
                    summary=f"document, {count(len(numbered), 'line')}", views=views)
