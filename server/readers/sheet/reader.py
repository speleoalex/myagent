"""A spreadsheet: one section per sheet, one line per row.

A row reads ``138: Rossi | Mario | 0471 123456``: the number is the row's own
(from the cell references, so empty rows do not shift it), because "row 1100"
is how a person points into a sheet and a model cannot count lines. Cells sit
at the column their reference says, empty ones included, or a value slides
under the wrong heading in silence. A cell filled with a color carries it
after the value (``[yellow]``), since a color is often the only place a
sheet says "done" or "to check".

stdlib only, for the same reason as the Word reader.
"""
import colorsys
import datetime
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from readerkit import (count, CELL_SEP, Document, ReaderError, Section, convert,
                       office_images_view, open_zip, xml_root, xml_tag)

CONVERTED = {".xls", ".ods", ".fods"}
# 1899-12-30 makes serial 1 = 1900-01-01 while absorbing the Lotus fake leap
# day (serial 60 = "1900-02-29"); serials at or below it are left raw rather
# than given a wrong date.
EPOCH_1900 = datetime.date(1899, 12, 30)
EPOCH_1904 = datetime.date(1904, 1, 1)
# Builtin number formats (ECMA-376 18.8.30) by what they mean.
BUILTIN_PERCENT = {9: 0, 10: 2}
BUILTIN_DATES = set(range(14, 23)) | {45, 47}
BUILTIN_DURATION = {46}
# How far a row may be padded to put a cell in its own column. A value
# further along is a scattered cell, not a table: it is written with its
# reference instead, never shifted.
MAX_PAD = 1024
# Rows of data that say what a sheet holds, shown when the sheet is too long
# for the result: rows 21 to 1200 of a list tell a model nothing the first
# twenty did not, and cost it the time to read them.
SAMPLE_ROWS = 20
# The 64 colors of the legacy indexed palette (ECMA-376 18.8.27).
INDEXED = (
    "000000 FFFFFF FF0000 00FF00 0000FF FFFF00 FF00FF 00FFFF "
    "000000 FFFFFF FF0000 00FF00 0000FF FFFF00 FF00FF 00FFFF "
    "800000 008000 000080 808000 800080 008080 C0C0C0 808080 "
    "9999FF 993366 FFFFCC CCFFFF 660066 FF8080 0066CC CCCCFF "
    "000080 FF00FF FFFF00 00FFFF 800080 800000 008080 0000FF "
    "00CCFF CCFFFF CCFFCC FFFF99 99CCFF FF99CC CC99FF FFCC99 "
    "3366FF 33CCCC 99CC00 FFCC00 FF9900 FF6600 666699 969696 "
    "003366 339966 003300 333300 993300 993366 333399 333333").split()
# Theme color index -> clrScheme element. 0-3 are swapped against the
# scheme's own order (dk1 lt1 dk2 lt2): a documented quirk of Excel.
THEME_SLOTS = ("lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3",
               "accent4", "accent5", "accent6", "hlink", "folHlink")


def color_name(rgb: str) -> str | None:
    """A name a model can use for an RGB fill; None for white, which is no
    color at all on a sheet."""
    try:
        r, g, b = (int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (ValueError, IndexError):
        return None
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    if light > 0.93:
        return None
    if sat < 0.15 or light < 0.08:
        if light < 0.15:
            return "black"
        return "light gray" if light > 0.7 else "dark gray" if light < 0.35 else "gray"
    deg = hue * 360
    if deg < 15 or deg >= 345:
        name = "red"
    elif deg < 40 or (deg < 50 and light <= 0.7):
        name = "orange"
    elif deg < 70:
        name = "yellow"
    elif deg < 160:
        name = "green"
    elif deg < 200:
        name = "cyan"
    elif deg < 255:
        name = "blue"
    elif deg < 290:
        name = "purple"
    else:
        name = "pink"
    if name in ("orange", "red") and light < 0.35:
        return "brown"
    if light > 0.75:
        return "light " + name
    return "dark " + name if light < 0.3 else name


def _tinted(rgb: str, tint: float) -> str:
    """ECMA-376 tint: towards white when positive, towards black when not."""
    r, g, b = (int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    light = light * (1 + tint) if tint < 0 else light * (1 - tint) + tint
    return "".join(f"{round(c * 255):02X}" for c in colorsys.hls_to_rgb(hue, light, sat))


class Book:
    """What every cell needs to be rendered: strings, styles, colors."""

    def __init__(self, zf):
        self.zf = zf
        self.strings = self._shared_strings()
        self.epoch = EPOCH_1900
        book = xml_root(zf, "xl/workbook.xml")
        for node in (book.iter() if book is not None else ()):
            if xml_tag(node) == "workbookPr" and str(
                    node.attrib.get("date1904", "")).lower() in ("1", "true"):
                self.epoch = EPOCH_1904
        self.theme = self._theme()
        self.formats, self.fills = self._styles()

    def _shared_strings(self) -> list[str]:
        root = xml_root(self.zf, "xl/sharedStrings.xml")
        return [_inline_text(si) for si in (root if root is not None else ())]

    def _theme(self) -> list[str]:
        root = xml_root(self.zf, "xl/theme/theme1.xml")
        found = {}
        for node in (root.iter() if root is not None else ()):
            if xml_tag(node) == "clrScheme":
                for slot in node:
                    for c in slot:
                        val = c.attrib.get("lastClr") or c.attrib.get("val")
                        if val:
                            found[xml_tag(slot)] = val[-6:].upper()
                break
        return [found.get(name, "") for name in THEME_SLOTS]

    def _rgb(self, node) -> str | None:
        """The RGB of a <fgColor>-like element, or None."""
        a = node.attrib
        rgb = None
        if a.get("rgb"):
            rgb = a["rgb"][-6:].upper()
        elif a.get("theme") is not None:
            try:
                rgb = self.theme[int(a["theme"])] or None
            except (ValueError, IndexError):
                return None
        elif a.get("indexed") is not None:
            try:
                rgb = self.palette[int(a["indexed"])]
            except (ValueError, IndexError):
                return None
        if rgb and a.get("tint"):
            try:
                rgb = _tinted(rgb, float(a["tint"]))
            except ValueError:
                pass
        return rgb

    def _styles(self):
        """Per cellXfs index: the format kind, and the fill color name."""
        root = xml_root(self.zf, "xl/styles.xml")
        self.palette = list(INDEXED)
        if root is None:
            return [], []
        custom, fills, xfs = {}, [], []
        for node in root.iter():
            tag = xml_tag(node)
            if tag == "numFmt":
                custom[node.attrib.get("numFmtId")] = node.attrib.get("formatCode") or ""
            elif tag == "indexedColors":
                self.palette = [c.attrib.get("rgb", "")[-6:].upper() for c in node]
        for node in root.iter():
            tag = xml_tag(node)
            if tag == "fills":
                fills = [self._fill(fill) for fill in node]
            elif tag == "cellXfs":
                xfs = list(node)
        formats, colors = [], []
        for xf in xfs:
            fid = xf.attrib.get("numFmtId", "0")
            formats.append(_format_kind(fid, custom.get(fid)))
            try:
                colors.append(fills[int(xf.attrib.get("fillId", "0"))])
            except (ValueError, IndexError):
                colors.append(None)
        return formats, colors

    def _fill(self, fill) -> str | None:
        for pattern in fill:
            if xml_tag(pattern) != "patternFill" or pattern.attrib.get("patternType") != "solid":
                continue
            for color in pattern:
                if xml_tag(color) == "fgColor":
                    rgb = self._rgb(color)
                    return color_name(rgb) if rgb else None
        return None


def _inline_text(node) -> str:
    """A string item: its <t>, or its rich-text runs, never the phonetic
    reading (<rPh>) Japanese files add after the text."""
    out = []
    for child in node:
        tag = xml_tag(child)
        if tag == "t":
            out.append(child.text or "")
        elif tag == "r":
            out += [t.text or "" for t in child if xml_tag(t) == "t"]
    return "".join(out)


def _format_kind(fid: str, code: str | None):
    """("date"|"duration"|"percent"|"", decimals) for a number format."""
    try:
        builtin = int(fid)
    except (TypeError, ValueError):
        builtin = -1
    if code is None:
        if builtin in BUILTIN_PERCENT:
            return ("percent", BUILTIN_PERCENT[builtin])
        if builtin in BUILTIN_DURATION:
            return ("duration", 2)
        return ("date", 0) if builtin in BUILTIN_DATES else ("", 0)
    # Quoted text and escaped characters are literal: "kg" holds no 'g' of a
    # format. Bracketed sections are colors and locales ([Red], [$€-410])
    # except the elapsed-time ones, which make the value a duration.
    bare = re.sub(r'"[^"]*"|\\.', "", code.split(";")[0]).lower()
    if re.search(r"\[(h+|m+|s+)\]", bare):
        return ("duration", 2 if "s" in re.sub(r"\[[^\]]*\]", "", bare) else 1)
    bare = re.sub(r"\[[^\]]*\]", "", bare)
    if "%" in bare:
        m = re.search(r"\.([0#]+)", bare)
        return ("percent", len(m.group(1)) if m else 0)
    if re.search(r"[ymdhs]", bare) and "e+" not in bare:
        return ("date", 0)
    return ("", 0)


def serial_to_date(raw: str, epoch: datetime.date) -> str | None:
    """An Excel serial as ISO (time of day alone as HH:MM), or None."""
    try:
        serial = float(raw)
    except (TypeError, ValueError):
        return None
    if 0 <= serial < 1:
        seconds = int(round(serial * 86400))
        return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"
    if serial <= 60 and epoch == EPOCH_1900:
        return None
    try:
        day = epoch + datetime.timedelta(days=int(serial))
    except (ValueError, OverflowError):
        return None
    seconds = int(round((serial - int(serial)) * 86400))
    if not seconds:
        return day.isoformat()
    if seconds >= 86400:
        return (day + datetime.timedelta(days=1)).isoformat()
    return f"{day.isoformat()} {seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def _duration(raw: str, parts: int) -> str | None:
    """Elapsed time ([h]:mm): 1.5 days is 36:00, not 1900-01-01 12:00."""
    try:
        seconds = int(round(float(raw) * 86400))
    except (TypeError, ValueError):
        return None
    sign, seconds = ("-", -seconds) if seconds < 0 else ("", seconds)
    text = f"{sign}{seconds // 3600}:{seconds % 3600 // 60:02d}"
    return text + f":{seconds % 60:02d}" if parts > 1 else text


def _percent(raw: str, decimals: int) -> str | None:
    try:
        value = Decimal(raw) * 100
    except InvalidOperation:
        return None
    return f"{value.quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)}%"


def column_index(ref: str) -> int | None:
    """0-based column of "AB12" (base 26 with no zero digit)."""
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1 if n else None


def cell_text(cell, book: Book) -> str:
    """One <c> as text. A '|' inside it is escaped, so the separator stays
    the only bare one on the line."""
    ctype = cell.attrib.get("t") or "n"
    if ctype == "inlineStr":
        text = "".join(_inline_text(n) for n in cell if xml_tag(n) == "is")
    else:
        value = next((n.text or "" for n in cell if xml_tag(n) == "v"), "")
        text = value.strip()
        if ctype == "s":
            try:
                text = book.strings[int(value)]
            except (ValueError, IndexError):
                text = ""
        elif ctype == "b":
            text = "TRUE" if value == "1" else "FALSE"
        elif ctype == "d":
            text = value.strip().replace("T", " ")[:16].removesuffix(" 00:00")
        elif ctype == "n" and text:
            try:
                kind, decimals = book.formats[int(cell.attrib.get("s", "0"))]
            except (ValueError, IndexError):
                kind, decimals = "", 0
            rendered = None
            if kind == "date":
                rendered = serial_to_date(text, book.epoch)
            elif kind == "duration":
                rendered = _duration(text, decimals)
            elif kind == "percent":
                rendered = _percent(text, decimals)
            text = rendered or text
    return " ".join(text.split()).replace("|", "\\|")


def cell_color(cell, book: Book) -> str | None:
    try:
        return book.fills[int(cell.attrib.get("s", "0"))]
    except (ValueError, IndexError):
        return None


def sheet_rows(root, book: Book) -> list[tuple[int, str]]:
    """The sheet's non-empty rows as ``(row number, "N: a | b")``."""
    out, header_seen = [], False
    last = 0
    for row in root.iter():
        if xml_tag(row) != "row":
            continue
        try:
            number = int(row.attrib.get("r", ""))
        except ValueError:
            number = last + 1
        last = number
        cells, colors = [], []
        for cell in row:
            if xml_tag(cell) != "c":
                continue
            text = cell_text(cell, book)
            ref = cell.attrib.get("r") or ""
            col = column_index(ref)
            if col is not None and col > len(cells) + MAX_PAD:
                text = f"[{ref}] {text}" if text else ""
            elif col is not None and col >= len(cells):
                cells.extend([""] * (col - len(cells)))
                colors.extend([None] * (col - len(colors)))
            cells.append(text)
            colors.append(cell_color(cell, book) if text else None)
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        filled = [c for t, c in zip(cells, colors) if t]
        uniform = len(filled) > 1 and filled[0] and len(set(filled)) == 1
        line = CELL_SEP.join(f"{t} [{c}]" if c and not uniform else t
                             for t, c in zip(cells, colors))
        # A row colored across its width is marked once; the first row of a
        # sheet colored that way is a header, and its color is decoration.
        if uniform and header_seen:
            line += f" [{filled[0]} row]"
        header_seen = True
        out.append((number, f"{number}: {line}"))
    return out


def header_rows(rows: list) -> int:
    """How many leading rows are titles: up to the first of the first five
    with two values or more, so a title line above the column names (very
    common) does not leave the names out."""
    for i, (_, line) in enumerate(rows[:5]):
        cells = line.split(": ", 1)[1].split(CELL_SEP)
        if sum(1 for c in cells if c) > 1:
            return i + 1 if len(rows) > i + 1 else 0
    return 1 if len(rows) > 1 else 0


def sheets(zf) -> list[tuple[str, str, bool]]:
    """``[(name, part, hidden)]`` in tab order, read through the relationships:
    the file order is not the tab order, and the name is only in workbook.xml."""
    book = xml_root(zf, "xl/workbook.xml")
    rels = xml_root(zf, "xl/_rels/workbook.xml.rels")
    targets = {}
    for node in (rels if rels is not None else ()):
        target = (node.attrib.get("Target") or "").lstrip("/")
        if node.attrib.get("Id") and target:
            targets[node.attrib["Id"]] = target if target.startswith("xl/") else "xl/" + target
    out = []
    names = set(zf.namelist())
    for node in (book.iter() if book is not None else ()):
        if xml_tag(node) != "sheet":
            continue
        rid = next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == "id"), None)
        part = targets.get(rid)
        if part in names:
            out.append((node.attrib.get("name") or "", part,
                        node.attrib.get("state") in ("hidden", "veryHidden")))
    if out:
        return out
    return [(Path(n).stem, n, False) for n in sorted(names)
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)]


def read(path: Path, ctx) -> Document:
    source = convert(path, ctx, "xlsx") if path.suffix.lower() in CONVERTED else path
    sections = []
    with open_zip(source) as zf:
        found = sheets(zf)
        if not found:
            raise ReaderError(f"{path.name} has no sheets")
        book = Book(zf)
        for name, part, hidden in found:
            root = xml_root(zf, part)
            rows = sheet_rows(root, book) if root is not None else []
            columns = max((line.count(CELL_SEP) + 1 for _, line in rows), default=0)
            size = (f"rows {rows[0][0]}-{rows[-1][0]}, {count(columns, 'column')}"
                    if rows else "empty")
            heading = f"## Sheet: {name}" if name else "## Sheet"
            titles = header_rows(rows)
            sections.append(Section(
                title=name, heading=heading + (" (hidden)" if hidden else ""),
                size=size + (", hidden" if hidden else ""),
                load=lambda r=rows: r, header_blocks=titles,
                sample=titles + SAMPLE_ROWS))
    views = {}
    images = office_images_view(source)
    if images:
        views["images"] = images
    return Document(kind="sheet", sections=sections, unit="sheet", block="row",
                    summary=f"spreadsheet, {count(len(sections), 'sheet')}",
                    views=views)
