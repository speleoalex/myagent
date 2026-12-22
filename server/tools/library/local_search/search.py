#!/usr/bin/env python3
"""local_search tool — phase 1 of the two-phase library workflow.

Searches a LOCAL folder of knowledge files and prints COMPACT results only:
one line per hit, ``id | title | snippet`` (~200 chars around the best match).
The full text is fetched on demand with the companion ``local_read`` tool,
passing the ``id`` verbatim. Two kinds of files are supported side by side:

  * Wikipedia / ZIM archives (``*.zim``) — queried through libzim's built-in
    full-text index (title suggestions + relevance-ranked full text).
    Result ids look like ``z1/A/Photosynthesis`` where ``1`` is the archive's
    1-based position in the sorted recursive listing of ``*.zim`` files under
    the search root (the same ordering ``local_read`` reconstructs).
  * Plain-text / Markdown files (``.md``, ``.txt``, ``.rst`` …) — read from
    disk and scored with a simple keyword scorer, one chunk per paragraph.
    Result ids look like ``f/<relpath>#<line>``.
  * Office documents (``.docx``, ``.xlsx``, ``.pptx``) — the OOXML is unzipped
    and flattened to text with the stdlib (see ``office_text``), then scored
    exactly like a text file, so their ids are ``f/<relpath>#<line>`` too. A
    presentation gets a ``## Slide N`` heading per slide and a workbook a
    ``## Sheet: name`` heading per sheet, which is what a hit is cited by.
  * PDFs — the text layer is extracted with ``pdftotext`` (cached, see
    ``pdf_pages``) and searched ONE PAGE at a time: a page is what a manual
    is cited by and what ``local_read`` reopens. Result ids look like
    ``p/<relpath>#<page>``. A PDF with no text layer (a scan nobody OCR'd)
    is REPORTED rather than silently skipped.

Reads ``{"query": str, "path"?: str, "lang"?: str, "limit"?: int}`` as JSON on
stdin. ``path`` may be a directory (scanned recursively) or a single file; it
defaults to ``<MYAGENT_LIBRARY or ~/myagent/library>``. Relative paths
resolve against the tool's working directory (the agent workspace), so each
agent can be pointed at its own personal knowledge folder. Ids only resolve
against the same root they were produced from.

NOTE: the helpers below marked "duplicated" are copied in
../local_read/read.py — keep them in sync (CoW overrides copy one folder,
so the two tools cannot share a module).
"""
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree

MAX_TOTAL = 2000               # phase-1 budget: compact lines only
TEXT_EXTS = {".md", ".markdown", ".mdown", ".mkd", ".txt", ".text", ".rst"}
PDF_EXTS = {".pdf"}
MAX_TEXT_BYTES = 3_000_000     # skip individual text files larger than this
MAX_TEXT_FILES = 3000          # cap how many text files we open in one scan
MAX_PDF_FILES = 2000
# Extracting a whole folder's text layer is paid ONCE (pdf_pages caches it):
# measured on a 108-PDF vehicle-manual folder, 7.7s cold against 0.01s warm.
# The budget is counted from process start so the ZIM phase spends it too, and
# it stays well under the tool timeout (30s) on purpose: a search that times
# out returns NOTHING, while one that runs out of budget returns results plus
# a note naming what it did not reach.
PDF_BUDGET_S = 18
PDF_CACHE_MAX_BYTES = 20_000_000
LONG_TERM = 4                  # legacy length proxy, kept for callers that
                               # still want it; see STOPWORDS below
# Function words, in the two languages the UI speaks plus English. This REPLACES
# the "shorter than 4 characters" proxy in search_pdf_file, and the reason is a
# bug the proxy caused: length was never the property that mattered. The comment
# it carried said so — "in a natural question they are function words ('si',
# 'la', 'the', 'of')" — but in a technical corpus the SHORTEST token is usually
# the most discriminative one. Measured on a folder of vehicle manuals: the
# question "come sono collegati i tubi dell'egr nell'l300?" dropped `egr`, the
# only term that identifies the subject, and scored on `collegati`/`tubi`/`l300`
# instead. The answer was there — 686 occurrences of EGR as a word across 34
# pages — and the agent reported that the folder did not contain it.
#
# Acronyms are exactly the case: EGR, ABS, TDC, ECU, RPM, PTO, DPF, 4WD. A
# length rule cannot tell them from "the", a word list can. Lowercase, because
# parse_query lowercases; and no acronym may ever be added here.
STOPWORDS = frozenset("""
il lo la le i gli un uno una di del dello della dei degli delle da dal dallo
dalla dai dagli dalle in nel nello nella nei negli nelle con col coi su sul
sullo sulla sui sugli sulle per tra fra a al allo alla ai agli alle e ed o od
ma se anche come cosa quale quali quando dove perche che chi cui non ci vi ne
mi ti si lui lei noi voi loro io tu esso essa questo questa questi queste
quello quella quelli quelle sono sia essere stato stata essendo ho hai ha
abbiamo avete hanno avere avuto fa fare fatto piu meno molto poco tutto tutti
tutte ogni altro altra altri altre suo sua suoi sue mio mia miei mie
the a an of to in on at by for with from and or but if as is are was were be
been being do does did done have has had having it its this that these those
he she they we you i me him her them us my your his their our what which who
whom when where why how not no yes all any some each more most very can could
should would will shall may might must about into over under than then there
here so such only also just
# Elided stems, because parse_query splits on the apostrophe: "dell'egr" arrives
# as ('dell', 'egr') and "don't" as ('don', 't'). Single letters are already
# excluded by its len>=2 rule; these are the multi-letter halves, and without
# them a function word survives the filter and inflates the bar.
dell nell all dall sull coll quell tutt sant cos
don doesn isn didn wasn weren aren hasn haven hadn won couldn wouldn shouldn
ll ve re
""".split())

_DEADLINE = time.monotonic() + PDF_BUDGET_S
# How many ZIM archives one search may open. Was 6, which predates symlinked
# libraries: the curated catalog alone offers ~36 archives, so 6 hid most of a
# stocked library. Measured on 10 archives (12 GB Wikipedia included): 1.3s
# worst case against a 30s tool timeout, so the cap is about wasted extraction
# work — each archive extracts up to `limit` full articles for its snippets and
# round_robin then keeps ~one — not about latency.
MAX_ZIM = 16

SNIPPET_WIDTH = 200            # chars of context around the best match
MAX_RELAXED_QUERIES = 4        # leave-one-out retries when a query is too strict
MAX_ANCHORS = 1                # title matches for the rarest term, tried first.
                               # ONE: the term's best title match is the
                               # canonical article, the second already drifts.
                               # Measured on "effetto fotoelettrico Nobel",
                               # rarest term 'fotoelettrico': #1 is "Effetto
                               # fotoelettrico", #2 is "Sensore fotoelettrico",
                               # and with 2 anchors that sensor evicted Albert
                               # Einstein from a 5-slot budget.


BLOCK_TAGS = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
              "section", "article", "ul", "ol", "table", "blockquote"}
SKIP_TAGS = {"script", "style", "head", "sup", "table"}  # sup = ref markers


# --------------------------------------------------------------------------- #
# HTML -> plain text (used for ZIM article bodies) — duplicated in local_read
# --------------------------------------------------------------------------- #
class _TextExtractor(HTMLParser):
    """Collect visible text from article HTML, dropping scripts/refs/tables."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip_depth += 1
        elif tag in BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag in BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self):
        raw = "".join(self._parts)
        lines = []
        for line in raw.splitlines():
            line = " ".join(line.split())
            if line:
                lines.append(line)
        return "\n".join(lines)


def html_to_text(html):
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:
        pass
    return parser.text()


def myagent_home():
    """Root of the runtime layout — duplicated in local_read.

    The server exports the RESOLVED paths (config.tool_env), so this chain only
    decides what a tool run by hand from a terminal reads."""
    return os.environ.get("MYAGENT_HOME") or os.path.join(
        os.path.expanduser("~"), "myagent")


def default_library_dir():
    """Where to search when the call passes no ``path``.

    MYAGENT_AGENT_DIR is the calling agent's own folder (Agent.folder.path,
    exported per turn by the registry). It wins over the shared library so an
    agent pointed at a folder of manuals stops having to repeat that path in
    its system prompt — and it must resolve IDENTICALLY here and in local_read,
    or a `p/manual.pdf#112` handed over by a search would open a different
    document. That is what tests/test_library_helpers_sync.py enforces.

    An explicit ``path`` argument still beats both (see main()).
    """
    return (os.environ.get("MYAGENT_AGENT_DIR")
            or os.environ.get("MYAGENT_LIBRARY")
            or os.path.join(myagent_home(), "library"))


# --------------------------------------------------------------------------- #
# Library ids (duplicated in local_read)
# --------------------------------------------------------------------------- #
def make_id(kind, where, at=None):
    """The id local_search prints and local_read opens: ``z15/Speleotema``,
    ``f/notes/cave.md#42``, ``p/manuals/clutch.pdf#12``.

    No colon in it. The old form was ``z15:Speleotema``, and Qwen3.5-4B wrote
    ``z15`` as the first local_read of every run (16 of 16, 2026-12-20): the
    model itself stops at the colon, with or without repeat penalty. Given the
    same results with ``/`` or ``#``, it copied the whole id every time.
    """
    return f"{kind}/{where}" + ("" if at is None else f"#{at}")


def split_id(rid):
    """``(kind, where, at)`` of an id, or None: ``('z15', 'Speleotema', None)``,
    ``('p', 'manuals/clutch.pdf', 12)``. Reads the old colon form too
    (``p:manuals/clutch.pdf:12``): ids live on in chat history and in
    semantic indexes built before the change."""
    m = re.match(r"(z\d+|[fp])[/:](.+)$", rid)
    if not m:
        return None
    kind, rest = m.groups()
    if kind in ("f", "p"):
        for mark in ("#", ":"):
            where, sep, at = rest.rpartition(mark)
            if sep and at.isdigit():
                return kind, where, int(at)
    return kind, rest, None


def _walk(root):
    """os.walk that FOLLOWS directory symlinks — duplicated in local_read.

    A library is normally ASSEMBLED, not copied: the bulky archives live on an
    external disk and get symlinked under ~/myagent/library. os.walk defaults
    to followlinks=False, so those trees were skipped in silence — measured on
    a real library, 8 of 10 ZIMs (water, post-disaster, medicine, knots, …)
    were invisible to every search.

    followlinks=True can loop forever on a symlink cycle, hence the realpath
    set. It also DEDUPES: two links to the same directory are walked once, so
    the same archive cannot show up under two z<N> indices.
    """
    seen = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        real = os.path.realpath(dirpath)
        if real in seen:
            dirnames[:] = []          # already walked under another name
            continue
        seen.add(real)
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        yield dirpath, dirnames, filenames


def list_zims(root):
    """Sorted recursive listing of *.zim under *root* — duplicated in
    local_read. The sort order DEFINES the ``z<N>`` id indices, so both
    tools must list identically."""
    found = []
    for dirpath, dirnames, filenames in _walk(root):
        for name in filenames:
            if name.lower().endswith(".zim"):
                path = os.path.join(dirpath, name)
                found.append((os.path.relpath(path, root).replace(os.sep, "/"),
                              path))
    found.sort()
    return [path for _, path in found]


# --------------------------------------------------------------------------- #
# PDF text layer — duplicated in local_read, mirrored in document_extract
# --------------------------------------------------------------------------- #
def pdf_cache_dir():
    # duplicated in local_read
    base = os.environ.get("MYAGENT_CACHE") or os.path.join(myagent_home(), "cache")
    return os.path.join(base, "pdftext")


def normalize_layout(text):
    """Squeeze ``pdftotext -layout`` output: whitespace runs to two spaces, at
    most one blank line — duplicated in local_read.

    ``-layout`` is kept because it holds a table ROW together ("Clutch cover
    bolt  15-22  1.5-2.2  11-15"), while plain pdftotext puts every cell on a
    line of its own and a torque table stops saying which value belongs to
    which bolt. What ``-layout`` also does is pad with the page geometry:
    measured on a scanned service manual, 45% of its output was indentation.
    Collapsing it is free (that specifications page comes out 2157 chars
    against 2101 plain) and saves 57% on a page of prose.
    """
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


def _pdf_trim(pages):
    """Drop trailing blank pages — duplicated in local_read. Applied on BOTH
    the extraction and the cache-read path, or the same PDF would report a
    different page count depending on who had warmed the cache."""
    while pages and not pages[-1].strip():
        pages.pop()
    return pages


def _pdf_cache_key(path):
    # duplicated in local_read: realpath + mtime + size, so re-OCRing a file
    # invalidates its entry by itself.
    try:
        st = os.stat(path)
    except OSError:
        return None
    h = hashlib.sha1(os.path.realpath(path).encode("utf-8", "replace")).hexdigest()[:16]
    return f"{h}-{int(st.st_mtime)}-{st.st_size}.txt"


def _pdf_cache_write(dest, key, body):
    """Best-effort — duplicated in local_read. A cache that cannot be written
    must never fail a search, so every error here is swallowed."""
    if len(body) > PDF_CACHE_MAX_BYTES:
        return
    folder = os.path.dirname(dest)
    try:
        os.makedirs(folder, exist_ok=True)
        tmp = f"{dest}.{os.getpid()}"          # two searches may race
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, dest)
        stale = key.split("-")[0]              # same file, older mtime/size
        for name in os.listdir(folder):
            if name.startswith(stale) and name != os.path.basename(dest):
                os.unlink(os.path.join(folder, name))
    except OSError:
        pass


def pdf_pages(path, deadline=None):
    """``[page_text, …]`` for a PDF, 1-based by position — duplicated in
    local_read.

    Blank pages are KEPT in place: the index IS the printed page number, which
    is what a ``p:`` id and document_extract's ``from_page`` both mean.

    Returns None when the text is not cached and *deadline* has passed (the
    caller reports the file as not searched), and [] when the PDF simply has
    no text layer.
    """
    key = _pdf_cache_key(path)
    cached = os.path.join(pdf_cache_dir(), key) if key else None
    if cached:
        try:
            with open(cached, "r", encoding="utf-8", errors="replace") as f:
                return _pdf_trim(f.read().split("\f"))
        except OSError:
            pass
    # The per-file subprocess timeout is the REMAINING budget, not a constant:
    # a pathological file would otherwise blow past the tool timeout, and a
    # killed tool returns nothing at all.
    left = 90 if deadline is None else int(deadline - time.monotonic())
    if left <= 0:
        return None
    try:
        proc = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                              capture_output=True, timeout=min(90, max(1, left)))
    except subprocess.TimeoutExpired:
        return None
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 and not proc.stdout:
        return []
    pages = _pdf_trim([normalize_layout(p) for p in
                       proc.stdout.decode("utf-8", "replace").split("\f")])
    if cached:
        _pdf_cache_write(cached, key, "\f".join(pages))
    return pages


# --------------------------------------------------------------------------- #
# Query scoring shared by text search
# --------------------------------------------------------------------------- #
def parse_query(query):
    """Return (terms, phrase): distinct lowercase tokens (len>=2) + full phrase."""
    phrase = query.strip().lower()
    seen, terms = set(), []
    for tok in re.split(r"[^0-9a-zA-Zà-öø-ÿ]+", phrase):
        if len(tok) >= 2 and tok not in seen:
            seen.add(tok)
            terms.append(tok)
    if not terms and phrase:          # single short token (e.g. a language code)
        terms = [phrase]
    return terms, phrase


def score_text(hay, terms, phrase):
    """Keyword relevance of a piece of text against the parsed query."""
    low = hay.lower()
    score = 0
    present = 0
    for t in terms:
        c = low.count(t)
        if c:
            present += 1
            score += c
    if terms and present == len(terms):
        score += 3                    # bonus: every query term appears
    if phrase and len(phrase) > 2 and phrase in low:
        score += 10                   # bonus: exact phrase match
    return score


def best_window(text, terms, phrase, width=SNIPPET_WIDTH):
    """(snippet, distinct terms in it) for the window densest in matches.

    The count is the proximity signal callers rank on: an article that
    mentions every query term in ONE sentence answers the question, while
    one that scatters the same terms across unrelated paragraphs usually
    doesn't.

    Falls back to the head of the text when no term occurs (e.g. a ZIM hit
    that came from a title suggestion in another language).
    """
    def clean(chunk, start):
        snippet = " ".join(chunk.split())
        trimmed = False
        if len(snippet) > width:
            snippet = snippet[:width].rsplit(" ", 1)[0]
            trimmed = True
        pre = "…" if start > 0 else ""
        post = "…" if trimmed or start + len(chunk) < len(text) else ""
        return f"{pre}{snippet}{post}"

    low = text.lower()
    anchors = []                      # (weight, position)
    if phrase and len(phrase) > 2:
        i = low.find(phrase)
        while i >= 0:
            anchors.append((10, i))
            i = low.find(phrase, i + 1)
    for t in terms:
        i = low.find(t)
        while i >= 0:
            anchors.append((1, i))
            i = low.find(t, i + len(t))
    if not anchors:
        return clean(text[:width + 30], 0), 0

    # Sliding window over the sorted anchor positions: for each anchor as the
    # window start, sum the weights of anchors within [pos, pos + width).
    anchors.sort(key=lambda a: a[1])
    best_pos, best_score = anchors[0][1], -1
    j, total = 0, 0
    for i, (_, pos) in enumerate(anchors):
        if i > 0:
            total -= anchors[i - 1][0]
        while j < len(anchors) and anchors[j][1] < pos + width:
            total += anchors[j][0]
            j += 1
        if total > best_score:
            best_score, best_pos = total, pos

    start = max(0, best_pos - 30)     # a little left context
    if start > 0:                     # snap forward to a word boundary
        nxt = text.find(" ", start)
        if 0 <= nxt < best_pos:
            start = nxt + 1
    end = min(len(text), start + width + 30)
    window = low[start:end]
    covered = sum(1 for t in terms if t in window)
    return clean(text[start:end], start), covered


# --------------------------------------------------------------------------- #
# Text / Markdown files
# --------------------------------------------------------------------------- #
def chunk_document(text):
    """Split a document into (heading, body, line_no) chunks.

    Markdown headings become the running context for the paragraphs beneath
    them; paragraphs are separated by blank lines. Works fine on plain text
    (which simply has no headings).
    """
    chunks = []
    heading = ""
    buf, buf_line = [], 0

    def flush():
        nonlocal buf, buf_line
        if buf:
            body = "\n".join(buf).strip()
            if body:
                chunks.append((heading, body, buf_line))
        buf = []

    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"\s{0,3}(#{1,6})\s+(.*)", line)
        if m:
            flush()
            heading = m.group(2).strip()
            continue
        if not line.strip():
            flush()
        else:
            if not buf:
                buf_line = i
            buf.append(line)
    flush()
    return chunks


# Aggregated chunks for the SEMANTIC index. Deliberately built on top of
# chunk_document / pdf_pages rather than beside them: the index stores the id
# local_search would print, and semindex hands those ids straight to the model,
# which passes them to local_read. A separate splitter here would mint line
# numbers no keyword hit ever has — the id would open a different passage, or
# nothing, and nothing would raise.
SEM_CHUNK_CHARS = 1200          # target size of one embedded chunk
# Only near-empty fragments are dropped. A tighter floor loses answers: "La
# coppia di serraggio e' 15-22 Nm." is 33 chars and IS the answer, while the
# heading prepended at embedding time gives even a one-line paragraph enough
# context to sit sensibly in the vector space. A little noise beats a silent
# omission — the same trade the whole search already makes.
SEM_CHUNK_MIN = 24


def chunks_for(path, rel, deadline=None, target=SEM_CHUNK_CHARS):
    """Yield ``(locator, heading, text, line_from, line_to)`` for one file.

    Text: consecutive chunk_document paragraphs are packed up to *target*
    chars and the locator is the FIRST paragraph's line — which is exactly the
    id search_text_file would emit for it, so the merge can recognise the two
    as the same passage (that is what line_from/line_to are stored for).

    PDF: the chunk IS the page, matching the rule search_pdf_file already
    applies to scoring — a troubleshooting table is one row per symptom, and
    splitting it by paragraph loses the row.

    Returns [] for anything unreadable, None for a PDF whose text is not
    cached yet and whose extraction would blow *deadline* (the caller reports
    it as not indexed yet, the same way a search reports it as not searched).
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in PDF_EXTS:
        pages = pdf_pages(path, deadline)
        if pages is None:
            return None
        return [(make_id("p", rel, n), f"{os.path.basename(path)} p.{n}", body, n, n)
                for n, body in enumerate(pages, 1)
                if len(body.strip()) >= SEM_CHUNK_MIN]
    if ext not in READABLE_EXTS:
        return []
    text = read_text_file(path)
    if not text:
        return []
    out, buf, head, first, last = [], [], "", 0, 0

    def flush():
        body = "\n\n".join(buf).strip()
        if len(body) >= SEM_CHUNK_MIN:
            out.append((make_id("f", rel, first), head or os.path.basename(path),
                        body, first, last))
        buf.clear()

    for heading, body, line_no in chunk_document(text):
        # A heading change starts a new chunk: the heading is prepended to the
        # embedded text, so mixing two of them under one label would mislabel
        # half the passage.
        if buf and (heading != head or
                    sum(len(b) for b in buf) + len(body) > target):
            flush()
        if not buf:
            head, first = heading, line_no
        buf.append(body)
        last = line_no
    flush()
    return out


# --------------------------------------------------------------------------- #
# Office documents (OOXML) — duplicated in ../local_read/read.py
#
# .docx/.xlsx/.pptx are ZIP archives of XML, so the whole extractor is stdlib.
# That is a deliberate choice over python-docx/openpyxl/python-pptx (~7 packages
# including lxml, a C extension): these two tools are the OFFLINE core, their
# `run` launcher falls back to the system python3 when the venv is missing, and
# a dependency that is absent exactly in the disaster scenario the library
# exists for is worse than a simpler parser. Text extraction needs the `<w:t>`
# runs, not a document object model.
#
# The output of this code is where `f/<relpath>#<line>` ids POINT, so the two
# copies must stay char-for-char equal in BEHAVIOUR: local_search mints a line
# number from this text and local_read indexes its `offset` into it. Guarded by
# tests/test_library_helpers_sync.py.
#
# Legacy .doc/.xls/.ppt (OLE2, not ZIP) are NOT supported and cannot be with
# stdlib — neither do python-docx/openpyxl. Convert them once, with libreoffice.
OFFICE_EXTS = {".docx", ".xlsx", ".pptx"}
# The text a single Office file may yield. Unlike a plain text file the size on
# disk is NOT the size of the text (it is a compressed archive), so the cap has
# to be applied to what comes OUT — a 500 KB spreadsheet expands to megabytes of
# cell values. Same number as MAX_TEXT_BYTES, applied one layer later.
MAX_OFFICE_CHARS = 3_000_000
# A zip that claims to expand to more than this is not a document anyone wants
# matched; refusing before extracting also makes a zip bomb a non-event.
MAX_OFFICE_UNCOMPRESSED = 80_000_000
# Cells and table cells are joined with this, never a newline: a table of
# torque values stops saying which figure belongs to which bolt when every
# cell lands on its own line. Same lesson as keeping pdftotext's -layout.
# ONE space a side, not two: the reader is a model, and the wide form spent 5
# characters on every boundary — 45 per row on a 10-column sheet, for nothing.
# " | " is also the spelling it has seen a million times in markdown tables.
CELL_SEP = " | "
# Excel serial dates. 1899-12-30 is the epoch that makes serial 1 = 1900-01-01
# while absorbing the Lotus fake leap day (serial 60 = "1900-02-29", which does
# not exist); serials at or below it are off by one and rare enough to be left
# to the generic branch rather than given a wrong date.
_XLS_EPOCH_1900 = "1899-12-30"
_XLS_EPOCH_1904 = "1904-01-01"
# Builtin numFmt ids that mean "this number is a date/time" (ECMA-376 18.8.30).
_XLS_DATE_FMT_IDS = frozenset(list(range(14, 23)) + list(range(45, 48)))
# How far a row may be padded to put a cell in its own column (see
# _xlsx_text). Excel's own ceiling is XFD = 16384, but a row whose next value
# sits further than this along is a scatter of isolated cells, not a table with
# a header to line up against, and padding it would spend the whole character
# budget on separators.
_XLS_MAX_PAD = 1024


def _xml_tag(elem):
    """An element's local name, namespace stripped.

    Namespace-agnostic on purpose: OOXML ships in a transitional and a strict
    flavour with DIFFERENT namespace URIs for the same elements, and a parser
    keyed on the URI silently returns nothing for the other one.
    """
    tag = elem.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _xml_root(zf, name):
    """Parse one member of an open zip, or None if it is missing/unparseable."""
    try:
        with zf.open(name) as fh:
            return ElementTree.parse(fh).getroot()
    except Exception:
        return None


def _docx_para_text(para):
    """One <w:p> flattened: runs joined, tabs and breaks kept as whitespace."""
    out = []
    for node in para.iter():
        tag = _xml_tag(node)
        if tag == "t":
            out.append(node.text or "")
        elif tag == "tab":
            out.append("\t")
        elif tag in ("br", "cr"):
            out.append("\n")
    return "".join(out)


def _docx_heading_level(para):
    """1-6 if this paragraph uses a Heading style, else 0.

    Word headings become Markdown headings, which is not cosmetic: chunk_document
    turns them into the running context of every paragraph beneath, so a
    structured report gets real chunk titles in results AND in the semantic index
    instead of the file name repeated.
    """
    for node in para.iter():
        if _xml_tag(node) != "pStyle":
            continue
        val = ""
        for key, value in node.attrib.items():
            if key.rsplit("}", 1)[-1] == "val":
                val = str(value)
                break
        m = re.match(r"(?:heading|titolo|titre|berschrift|kop)\s*([1-6])$",
                     val.strip().lower())
        if m:
            return int(m.group(1))
    return 0


def _docx_text(zf):
    """Body text of a .docx, in document order."""
    root = _xml_root(zf, "word/document.xml")
    if root is None:
        return ""
    lines = []
    for body in root.iter():
        if _xml_tag(body) == "body":
            root = body
            break
    for node in root:
        tag = _xml_tag(node)
        if tag == "p":
            text = _docx_para_text(node).strip()
            if not text:
                lines.append("")
                continue
            level = _docx_heading_level(node)
            lines.append(f"{'#' * level} {text}" if level else text)
        elif tag == "tbl":
            # A table is emitted one row per line so a row stays readable as a
            # unit, with a blank line around it so chunk_document keeps the
            # whole table together instead of splitting it mid-row.
            lines.append("")
            for row in node:
                if _xml_tag(row) != "tr":
                    continue
                cells = [" ".join(_docx_para_text(p).split())
                         for cell in row if _xml_tag(cell) == "tc"
                         for p in cell.iter() if _xml_tag(p) == "p"]
                cells = [c for c in cells if c]
                if cells:
                    lines.append(CELL_SEP.join(cells))
            lines.append("")
    return "\n".join(lines)


def _pptx_slide_order(zf):
    """Slide part names in presentation order.

    Sorted NUMERICALLY: a lexical sort puts slide10 between slide1 and slide2,
    so every slide number printed in a result would be wrong from the tenth on.
    """
    names = [n for n in zf.namelist()
             if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]

    def key(name):
        m = re.search(r"(\d+)\.xml$", name)
        return int(m.group(1)) if m else 0

    return sorted(names, key=key)


def _pptx_text(zf):
    """Slide text of a .pptx, one "## Slide N" section per slide.

    The heading is what makes a hit citable — "slide 7" is how a presentation is
    referred to, the way a page is for a PDF — and chunk_document picks it up as
    the chunk title for free. Speaker notes are deliberately left out: mapping
    notesSlideN to slideN needs the relationship parts, and guessing it by number
    would attribute someone's notes to the wrong slide.
    """
    parts = []
    for n, name in enumerate(_pptx_slide_order(zf), 1):
        root = _xml_root(zf, name)
        if root is None:
            continue
        lines = []
        for para in root.iter():
            if _xml_tag(para) != "p":
                continue
            text = "".join(node.text or "" for node in para.iter()
                           if _xml_tag(node) == "t").strip()
            if text:
                lines.append(text)
        parts.append(f"## Slide {n}\n\n" + "\n\n".join(lines) if lines
                     else f"## Slide {n}")
    return "\n\n".join(parts)


def _xlsx_shared_strings(zf):
    root = _xml_root(zf, "xl/sharedStrings.xml")
    if root is None:
        return []
    out = []
    for si in root:
        out.append("".join(node.text or "" for node in si.iter()
                           if _xml_tag(node) == "t"))
    return out


def _xlsx_date_styles(zf):
    """Indices into cellXfs whose number format means "date".

    Without this a column of dates is searchable only as five-digit serials —
    and "when is the appointment" is exactly the question a folder of personal
    documents gets asked.
    """
    root = _xml_root(zf, "xl/styles.xml")
    if root is None:
        return set()
    custom = {}
    for node in root.iter():
        if _xml_tag(node) != "numFmt":
            continue
        fid = node.attrib.get("numFmtId")
        code = node.attrib.get("formatCode") or ""
        # Date tokens OUTSIDE literal quotes; "General" and currency codes
        # containing a stray 'd' inside a quoted string must not qualify.
        bare = re.sub(r'"[^"]*"', "", code).lower()
        if fid and re.search(r"[ymd]", bare) and "e+" not in bare:
            custom[fid] = True
    dated = set()
    for node in root.iter():
        if _xml_tag(node) != "cellXfs":
            continue
        for i, xf in enumerate(node):
            fid = xf.attrib.get("numFmtId")
            if fid is None:
                continue
            try:
                builtin = int(fid) in _XLS_DATE_FMT_IDS
            except ValueError:
                builtin = False
            if builtin or custom.get(fid):
                dated.add(i)
        break
    return dated


def _xlsx_serial_to_date(raw, epoch_1904):
    """An Excel serial rendered as ISO, or None if it is not one."""
    try:
        serial = float(raw)
    except (TypeError, ValueError):
        return None
    if 0 <= serial < 1:
        # A time of day with no date. Before the Lotus guard below, which
        # would hand it back as the raw fraction (0.604166666666667 for 14:30).
        seconds = int(round(serial * 86400))
        return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"
    if serial <= 60 and not epoch_1904:
        return None
    base = _XLS_EPOCH_1904 if epoch_1904 else _XLS_EPOCH_1900
    try:
        day = datetime.date.fromisoformat(base) + datetime.timedelta(days=int(serial))
    except (ValueError, OverflowError):
        return None
    frac = serial - int(serial)
    if frac <= 0:
        return day.isoformat()
    seconds = int(round(frac * 86400))
    return f"{day.isoformat()} {seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def _xlsx_sheets(zf):
    """``[(display name, part name)]`` in workbook order.

    Read through the relationships rather than globbing sheetN.xml: the file
    order is not the tab order, and the NAME only exists in workbook.xml — a
    sheet called "Costi 2026" is what a result should be cited by.
    """
    book = _xml_root(zf, "xl/workbook.xml")
    rels = _xml_root(zf, "xl/_rels/workbook.xml.rels")
    targets = {}
    if rels is not None:
        for node in rels:
            rid = node.attrib.get("Id")
            target = node.attrib.get("Target") or ""
            if not rid or not target:
                continue
            target = target.lstrip("/")
            targets[rid] = target if target.startswith("xl/") else "xl/" + target
    out = []
    if book is not None:
        for node in book.iter():
            if _xml_tag(node) != "sheet":
                continue
            name = node.attrib.get("name") or ""
            rid = next((v for k, v in node.attrib.items()
                        if k.rsplit("}", 1)[-1] == "id"), None)
            part = targets.get(rid)
            if part and part in zf.namelist():
                out.append((name, part))
    if out:
        return out
    # A workbook we could not read the index of still has its sheets on disk.
    return [(os.path.basename(n), n) for n in sorted(zf.namelist())
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)]


def _xlsx_epoch_1904(zf):
    book = _xml_root(zf, "xl/workbook.xml")
    if book is None:
        return False
    for node in book.iter():
        if _xml_tag(node) == "workbookPr":
            return str(node.attrib.get("date1904", "")).lower() in ("1", "true")
    return False


def _xlsx_col_index(ref):
    """0-based column from a cell reference like "AB12"; None if unreadable.

    Base-26 with no zero digit, so A..Z is 0..25 and AA is 26.
    """
    n = 0
    for ch in ref:
        if not ("A" <= ch <= "Z" or "a" <= ch <= "z"):
            break
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1 if n else None


def _xlsx_text(zf):
    """Cell values of a .xlsx, one "## Sheet: name" section per sheet.

    One line per row, cells joined by CELL_SEP at the column their 'r' says;
    empty rows and empty trailing cells are dropped, or a spreadsheet whose
    used range is wider than its data (very common) pads every line with
    separators.
    """
    strings = _xlsx_shared_strings(zf)
    dated = _xlsx_date_styles(zf)
    epoch_1904 = _xlsx_epoch_1904(zf)
    parts, budget = [], MAX_OFFICE_CHARS
    for name, part in _xlsx_sheets(zf):
        root = _xml_root(zf, part)
        if root is None:
            continue
        lines = [f"## Sheet: {name}" if name else "## Sheet"]
        for row in root.iter():
            if _xml_tag(row) != "row":
                continue
            cells = []
            for cell in row:
                if _xml_tag(cell) != "c":
                    continue
                # A row stores ONLY the cells that hold something, and <c r="C3">
                # is what says where they sit. Taken in document order alone, a
                # row holding A, C and E renders as three ADJACENT values, each
                # sliding under the wrong heading — and since the header row is
                # normally dense, nothing in the text shows it happened. Padding
                # from 'r' is what keeps a figure under its own column.
                col = _xlsx_col_index(cell.attrib.get("r") or "")
                if col is not None and len(cells) <= col <= len(cells) + _XLS_MAX_PAD:
                    cells.extend([""] * (col - len(cells)))
                cells.append(_xlsx_cell_text(cell, strings, dated, epoch_1904))
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                line = CELL_SEP.join(cells)
                budget -= len(line) + 1
                if budget <= 0:
                    lines.append("[... spreadsheet truncated]")
                    break
                lines.append(line)
        parts.append("\n".join(lines))
        if budget <= 0:
            break
    return "\n\n".join(parts)


def _xlsx_cell_text(cell, strings, dated, epoch_1904):
    """One <c> rendered as text: shared/inline string, date, or raw number."""
    ctype = cell.attrib.get("t") or "n"
    if ctype == "inlineStr":
        return " ".join("".join(n.text or "" for n in cell.iter()
                                if _xml_tag(n) == "t").split())
    value = ""
    for node in cell:
        if _xml_tag(node) == "v":
            value = node.text or ""
            break
    if ctype == "s":
        try:
            return " ".join(strings[int(value)].split())
        except (ValueError, IndexError):
            return ""
    if ctype == "b":
        return "TRUE" if value == "1" else "FALSE"
    if ctype in ("str", "e"):
        return " ".join(value.split())
    try:
        style = int(cell.attrib.get("s", "-1"))
    except ValueError:
        style = -1
    if style in dated:
        iso = _xlsx_serial_to_date(value, epoch_1904)
        if iso:
            return iso
    return value.strip()


def office_text(path):
    """Plain text of an OOXML document, or None if it cannot be read.

    None (rather than "") for an unreadable file so the caller reports it the
    same way it reports an unreadable text file; "" is a legitimately empty
    document.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext not in OFFICE_EXTS:
        return None
    try:
        with zipfile.ZipFile(path) as zf:
            if sum(max(0, i.file_size) for i in zf.infolist()) > MAX_OFFICE_UNCOMPRESSED:
                return None
            if ext == ".docx":
                text = _docx_text(zf)
            elif ext == ".pptx":
                text = _pptx_text(zf)
            else:
                text = _xlsx_text(zf)
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError):
        return None
    except Exception:
        return None
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    if len(text) > MAX_OFFICE_CHARS:
        # Declared, like every other cap here: a document cut in silence reads
        # as a document that ends there.
        text = text[:MAX_OFFICE_CHARS] + "\n\n[... document truncated]"
    return text


# Everything read_text_file can turn into text — the one list collect_files,
# chunks_for and main's single-file branch all test against, so a format cannot
# be searchable in one of them and invisible in another.
READABLE_EXTS = TEXT_EXTS | OFFICE_EXTS


def read_text_file(path):
    """The text of one searchable non-PDF file, or None if it cannot be read.

    The single seam through which Office support reaches everything:
    search_text_file, chunks_for (so the semantic index too) and local_read's
    read_file all go through here, which is why `f/<relpath>#<line>` ids keep
    meaning the same thing for all of them.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in OFFICE_EXTS:
        return office_text(path)
    try:
        if os.path.getsize(path) > MAX_TEXT_BYTES:
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def search_text_file(path, rel, terms, phrase):
    """Return this file's matching chunks as result dicts (best first).

    A chunk qualifies when it carries at least half of the query terms:
    matching on one short word ("di", "the") turns every paragraph of a long
    document into a result. Chunks below that bar are kept aside and only
    used if nothing qualifies, so a loose query still returns something.

    Each hit also says whether it is ``on_topic``: most of the query's content
    words (STOPWORDS dropped) in it, which decides where it ranks (see main).
    """
    text = read_text_file(path)
    if not text:
        return []
    needed = max(1, (len(terms) + 1) // 2)
    content = [t for t in terms if t not in STOPWORDS] or terms
    strong, weak = [], []
    for heading, body, line_no in chunk_document(text):
        hay = f"{heading}\n{body}" if heading else body
        s = score_text(hay, terms, phrase)
        if s <= 0:
            continue
        low = hay.lower()
        present = sum(1 for t in terms if t in low)
        hit = {
            "score": s,
            "id": make_id("f", rel, line_no),
            "title": heading or os.path.basename(rel),
            "snippet": best_window(hay, terms, phrase)[0],
            "on_topic": 2 * sum(1 for t in content if t in low) > len(content),
        }
        (strong if present >= needed else weak).append(hit)
    results = strong or weak
    results.sort(key=lambda r: r["score"], reverse=True)
    return results


def word_patterns(terms):
    """One matcher per term, anchored at a word START — the PDF scorer's
    alphabet.

    score_text counts SUBSTRINGS, which is a deliberate cheap stemmer on a
    paragraph ("cura" finds "curare"). On a document PAGE the same rule
    inverts: measured on the real library with "come si cura la rosolia?", a
    2000-char English page about cave protection scored above the Wikipedia
    article "Rosolia", because 'si' also lives inside "sites", "considerable"
    and "basins", and 'la' inside "regular" and "clinical". Anchoring at a
    word start keeps the stemming and drops that noise.

    The last character of a longer term is dropped, which makes the match work
    in BOTH directions across an inflection — a query says "symptoms" and a
    manual's table header says "Symptom", a question says "frizioni" and the
    text says "frizione". Measured on the clutch troubleshooting table: with
    the strict prefix it did not qualify at all ('symptoms' misses 'Symptom',
    'worn' misses 'wear'), so the answer page was invisible; with it, the page
    scores 21 against 15 for the disc-inspection page that used to win.
    """
    return [(t, re.compile(r"\b" + re.escape(t[:-1] if len(t) >= 6 else t)))
            for t in terms]


def score_words(hay, pats, phrase):
    """score_text's shape, word-anchored: (score, distinct terms present)."""
    low = hay.lower()
    score, present = 0, 0
    for _t, pat in pats:
        c = len(pat.findall(low))
        if c:
            present += 1
            score += c
    if pats and present == len(pats):
        score += 3
    if phrase and len(phrase) > 2 and phrase in low:
        score += 10
    return score, present


def search_pdf_file(path, rel, terms, phrase, deadline=None):
    """``(hits, status)`` for one PDF: its matching pages, best first.

    *status* is ``ok``, ``notext`` (no text layer — the file needs OCR) or
    ``skipped`` (extraction would be needed and the budget is spent). The
    caller reports the last two: a document nobody could search must not look
    like a document with no answer in it.

    The unit is the PAGE, for scoring as well as for citing: it is how a
    manual is cited, what local_read reopens, and — measured — the only unit
    that finds a TABLE. Chunking the page into paragraphs first, the way text
    files are chunked, cost exactly the page this whole feature exists for: a
    troubleshooting table is one thin row per symptom ("Clutch slipping |
    Insufficient pedal free play | Adjust"), each row carries ONE query term,
    so every row failed the "half the terms" bar and the page that answers
    scored 4 against 13 for a page of the automatic-transmission manual that
    happened to repeat the words in one paragraph.

    What keeps a page-sized haystack honest is dropping the short terms (see
    word_patterns) and requiring half the remaining ones.

    ``on_topic`` on each hit: as in search_text_file.
    """
    pages = pdf_pages(path, deadline)
    if pages is None:
        return [], "skipped"
    if not any(p.strip() for p in pages):
        return [], "notext"

    # FUNCTION words are dropped from both the score and the bar — not short
    # ones. Matching 'si' or 'the' says nothing about a page and there are
    # hundreds of pages to say it in: with every term counting, "come si cura la
    # rosolia?" answered with a page of a cave-protection PDF ('sites',
    # 'large') ahead of the Wikipedia article "Rosolia". But length was the
    # wrong instrument for that job: it also dropped `egr`, `abs`, `tdc` — in a
    # service manual the short token is the SUBJECT. See STOPWORDS.
    long_terms = [t for t in terms if t not in STOPWORDS] or terms
    pats = word_patterns(long_terms)
    name = os.path.basename(rel)
    # No weak fallback here, unlike search_text_file: that exists so a loose
    # query still gets something out of a handful of notes, while a folder of
    # manuals always has SOME page mentioning SOME word, and offering it
    # displaces a real answer from another source.
    # The bar is "half the terms this FILE can match", not half the terms asked.
    # A fixed half is unreachable whenever the question and the document are in
    # different languages — which is the normal case for this library: an
    # Italian question over English manuals shares only the acronym, so
    # requiring two terms of four structurally excluded every real answer
    # (measured: 0 qualifying pages in the EGR manual, against 52 with this).
    # It stays a bar, not a weak fallback: a page must still match half of what
    # is matchable HERE, so a folder of manuals cannot offer a page that merely
    # mentions one word out of several the file does contain.
    lowered = [p.lower() for p in pages]
    matchable = sum(1 for _t, pat in pats
                    if any(pat.search(low) for low in lowered))
    needed = max(1, (matchable + 1) // 2) if matchable else len(pats) + 1

    strong = []
    for page_no, page in enumerate(pages, 1):
        if not page.strip():
            continue
        # The same page text in two files is ONE answer: a real folder holds
        # the same manual twice (measured on a vehicle-manual folder: two
        # copies of the 4D56 engine manual, all 76 pages byte-identical after
        # extraction), and without this half the output slots went to
        # duplicates. Keyed on the PAGE, so the best chunk of a page also
        # evicts the other chunks of the same page.
        page_key = hashlib.md5(page.encode("utf-8", "replace")).hexdigest()
        s, present = score_words(page, pats, phrase)
        if s <= 0 or present < needed:
            continue
        strong.append({
            "score": s,
            "id": make_id("p", rel, page_no),
            "title": f"{name} p.{page_no}",
            "snippet": best_window(page, long_terms, phrase)[0],
            "dedup": page_key,
            "on_topic": 2 * present > len(pats),
        })
    strong.sort(key=lambda r: r["score"], reverse=True)
    return strong, "ok"


def collect_files(root):
    """``(text_files, pdf_files)`` under *root* (a directory), in ONE walk.

    Office documents ride in the TEXT list: everything downstream reaches their
    content through read_text_file and cites them with the same
    ``f/<relpath>#<line>`` ids, so they need no branch of their own.
    """
    text, pdfs = [], []
    for dirpath, dirnames, filenames in _walk(root):
        for name in sorted(filenames):
            ext = os.path.splitext(name)[1].lower()
            if ext in READABLE_EXTS and len(text) < MAX_TEXT_FILES:
                text.append(os.path.join(dirpath, name))
            elif ext in PDF_EXTS and len(pdfs) < MAX_PDF_FILES:
                pdfs.append(os.path.join(dirpath, name))
    return text, pdfs


def pdf_priority(path, terms):
    """Extraction order while the cache is cold: a file whose NAME carries a
    query term first, then smallest first. If the budget runs out, the manual
    called "21A_Clutch" must be the one that got indexed — not whichever file
    happens to sort first."""
    name = os.path.basename(path).lower()
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    return (0 if any(t in name for t in terms) else 1, size)


# --------------------------------------------------------------------------- #
# ZIM archives
# --------------------------------------------------------------------------- #
def zim_matches_lang(fname, lang):
    tokens = re.split(r"[^a-z0-9]+", fname.lower())
    return lang in tokens


def relevance(title, text, terms, phrase, weights=None):
    """How well one article answers the query — COVERAGE, not occurrences.

    Counting occurrences the way score_text does would rank by article
    length: a long page mentioning one query term repeatedly would beat the
    short page that mentions every one of them. What matters here is how
    many distinct terms the article covers, and whether the whole phrase
    lands in the title.

    *weights* scales each term by rarity (see term_weights): coverage alone
    treats 'rosolia' and 'come' as equals, and then the long article that
    contains both outranks the one the question is about.
    """
    low_title, low_text = title.lower(), text.lower()
    score = 0
    for t in terms:
        w = (weights or {}).get(t, 1.0)
        if t in low_title:
            score += 3 * w
        elif t in low_text:
            score += w
    if phrase and len(phrase) > 2:
        if phrase in low_title:
            score += 6
        elif phrase in low_text:
            score += 2
    return score


def title_suggestions(archive, query, want):
    """Title-index matches for *query*, or [] if the archive has no such index."""
    try:
        from libzim.suggestion import SuggestionSearcher
        return list(SuggestionSearcher(archive).suggest(query).getResults(0, want))
    except Exception:
        return []       # some archives lack a title index; full text still works


def term_estimates(archive, terms):
    """Estimated full-text matches per term — Xapian's own cheap statistic, and
    the only IDF signal available without building an index of our own."""
    from libzim.search import Query, Searcher

    est = {}
    for t in terms:
        try:
            est[t] = Searcher(archive).search(Query().set_query(t)).getEstimatedMatches()
        except Exception:
            est[t] = 0
    return est


def term_weights(estimates):
    """Rarity weight per term: a query's SUBJECT must outrank its filler.

    "come si cura la rosolia?" is one specific word plus four near-stopwords,
    and with every term worth the same, relevance() ranks by how many of the
    five a long article happens to contain — measured: "Teratogenesi", which
    names rosolia once in passing, beat the article "Rosolia" itself, because
    the coverage and proximity bonuses both favour the longer text. Weighting
    by rarity puts 'rosolia' (86 matches) an order of magnitude above 'come'
    (4000+), which is the difference between a subject and a preposition.
    """
    top = max([e for e in estimates.values() if e] or [1])
    return {t: (max(1.0, math.log(top / e)) if e else 1.0)
            for t, e in estimates.items()}


def sample_term_weights(zim_paths, terms):
    """(weights, rarest_term) for the WHOLE search, sampled from ONE archive.

    The rarest term is the query's subject, and its title matches are the
    answer. The full-text index ANDs every term, so one word the right article
    does not happen to use vetoes it outright: measured on
    "come si cura la rosolia?" against wikipedia_it_medicine, the article
    "Rosolia" is vetoed by BOTH 'trattamento' (it writes «non vi sono terapie
    specifiche») and 'come', while Scarlattina / Teratogenesi / Vaccino — which
    name rosolia in passing — match all five terms and filled every slot. Yet
    'rosolia' estimates 86 matches against 2664 for 'cura' and 4000+ for the
    other two, and its first title match IS the right article.

    Sampled ONCE, from the SMALLEST archive that actually covers the query.
    Two reasons, and the second is the load-bearing one:

    * cost — getEstimatedMatches runs the query, so it is priced by archive
      size: measured 2146 ms on the 12 GB English Wikipedia against 16 ms on
      the 0.37 GB medical one, and doing it per archive was 84% of the search.
    * comparability — buckets are ranked against each other by score now, so
      per-archive weights would make those scores incommensurable.

    Term rarity is a property of the LANGUAGE, not of one archive: 'come' is
    common and 'rosolia' rare in any Italian corpus. Coverage is what picks the
    sample, because an archive in the wrong language estimates every term at
    zero and would hand back no signal at all.
    """
    from libzim.reader import Archive

    if len(terms) < 2:
        return None, None       # a one-word query IS its rare term
    best = None
    for path in sorted(zim_paths, key=lambda p: os.path.getsize(p)):
        try:
            est = term_estimates(Archive(path), terms)
        except Exception:
            continue
        covered = sum(1 for v in est.values() if v)
        if best is None or covered > best[0]:
            best = (covered, est)
        if covered * 2 >= len(terms):
            break               # good enough; stop before the expensive ones
    if not best or not best[0]:
        return None, None
    scored = [(e, t) for t, e in best[1].items() if e]
    return term_weights(best[1]), min(scored)[1]


def titleish(entry_path):
    """A ZIM entry path read as a title ('Cura_di_sé' -> 'cura di sé')."""
    leaf = entry_path.rsplit("/", 1)[-1]
    return leaf.replace("_", " ").replace("-", " ").lower()


def zim_query(archive, query, want):
    """(paths, estimated_matches) for one query: title suggestions, then
    full-text hits, deduped.

    Suggestions rank the canonical article first (e.g. "Leonardo da Vinci" ->
    the biography), blended ahead of relevance-ranked full text.
    """
    from libzim.search import Query, Searcher

    found, seen = [], set()
    for p in title_suggestions(archive, query, want):
        if p not in seen:
            seen.add(p)
            found.append(p)

    estimated = 0
    try:
        search = Searcher(archive).search(Query().set_query(query))
        estimated = search.getEstimatedMatches()
        for p in search.getResults(0, want * 2):
            if p not in seen:
                seen.add(p)
                found.append(p)
    except Exception:
        pass
    return found, estimated


def search_zim(zim_path, zim_idx, query, terms, phrase, limit,
               weights=None, rare_term=None):
    """Return up to *limit* article result dicts from one ZIM archive.

    *zim_idx* is the archive's 1-based position in list_zims(root) and is
    baked into each result id so local_read can reopen the same archive.
    Extracting the full article text per hit is accepted cost: the archive
    is mmap'd, and a future semantic index would cache extractions instead.

    *weights* and *rare_term* come from sample_term_weights and are shared by
    every archive in one search — see that docstring for why.
    """
    from libzim.reader import Archive

    archive = Archive(zim_path)
    paths, seen = [], set()
    anchors = title_suggestions(archive, rare_term, MAX_ANCHORS) if rare_term else []
    for p in anchors:
        seen.add(p)
        paths.append(p)
    for p in zim_query(archive, query, limit)[0]:
        if p not in seen:
            seen.add(p)
            paths.append(p)

    # A result set can be FULL and still be wrong, so "relax when thin" is not
    # enough: with no query term in ANY title, every hit is an article that
    # mentions the subject while being about something else. Then widen the
    # candidate pool and let the relevance sort below pick — the extra
    # extraction is paid only in the case that was returning garbage.
    #
    # An anchor is EXTRA evidence, so it gets its own slot on top: charging it
    # one of the query's cost "effetto fotoelettrico Nobel" its Albert Einstein
    # (measured — the full query returns only 2 hits there, Einstein came from a
    # relaxed retry, and the anchor pushed him past the cap).
    weak = not any(any(t in titleish(p) for t in terms) for p in paths)
    cap = (limit * 2 if weak else limit) + len(anchors)

    # A thin result set usually means the query was too strict, not that the
    # library is empty: the full-text index ANDs every term, and one common
    # word can veto the right article outright. Measured on the Italian
    # Wikipedia ZIM: "effetto fotoelettrico Nobel" returns 2 articles and
    # NOT Albert Einstein, whose text reads "legge dell'effetto
    # fotoelettrico" — Xapian keeps the apostrophe inside the token, so
    # "effetto" never matches it. Dropping "effetto" surfaces him at rank 4.
    # So retry leave-one-out, keeping the full query's own hits first. Thin OR
    # weak (see `cap` above) — both mean the AND vetoed something.
    #
    # The retries are consumed FEWEST-MATCHES-FIRST, not round-robin: the
    # useful retry is the one that dropped the noisy term, and it stays
    # narrow ("fotoelettrico Nobel", 5 matches, Einstein among them), while
    # dropping the rare term leaves something generic ("effetto Nobel",
    # which offers the Nobel prize in literature). Interleaving gave the two
    # equal weight and spent the budget on the noise.
    if len(paths) < cap and len(terms) >= 2:
        retries = []
        for dropped in range(min(len(terms), MAX_RELAXED_QUERIES)):
            sub = " ".join(t for i, t in enumerate(terms) if i != dropped)
            found, estimated = zim_query(archive, sub, limit)
            found = [p for p in found if p not in seen]
            if found:
                retries.append((estimated or len(found), found))
        retries.sort(key=lambda r: r[0])
        for _, found in retries:
            for p in found:
                if len(paths) >= cap:
                    break
                if p not in seen:
                    seen.add(p)
                    paths.append(p)

    results = []
    for rank, path in enumerate(paths[:cap]):
        near = 0
        try:
            entry = archive.get_entry_by_path(path)
            title = entry.title
            html = bytes(entry.get_item().content).decode("utf-8", "replace")
            text = html_to_text(html)
            snippet, near = best_window(text, terms, phrase)
        except Exception as e:
            title, text, snippet = path, "", f"(could not read entry: {e})"
        score = relevance(title, text, terms, phrase, weights) + 2 * near
        results.append({"id": make_id(f"z{zim_idx}", path), "title": title,
                        "snippet": snippet, "score": score,
                        "rank": (-score, rank)})
    # Re-rank on the text we already had to extract for the snippet. Xapian
    # orders by its own relevance and the relaxed retries append after it, so
    # the article that actually answers can land last: the user's
    # "effetto fotoelettrico Nobel" put Owen Richardson (one incidental
    # "effetto") first and Einstein — whose line names both the prize and the
    # law — fifth. Ties keep the original order, so a title suggestion still
    # wins when nothing distinguishes the candidates.
    results.sort(key=lambda r: r["rank"])
    results = results[:limit]       # the pool may have been widened (weak hits)
    for r in results:
        del r["rank"]
    return results


# --------------------------------------------------------------------------- #
# Merge + render
# --------------------------------------------------------------------------- #
def dedup_key(result):
    """What makes two results the same answer.

    ZIM hits key on the TITLE, because a specialised archive is usually a
    SUBSET of a general one — wikipedia_it_medicine lives inside
    wikipedia_it_all — so the same article arrives once per archive. Measured
    on "Rosolia" with 10 archives: 3 of the 8 output slots went to duplicate
    titles, and the budget is only 8 lines. Following symlinks made this worse
    by design (more archives, more overlap), so the merge has to dedupe.

    File hits key on the ID instead: several chunks of ONE note are different
    answers to the query and must all stay eligible.

    A hit may carry its own key in ``dedup`` (PDF pages hash their text — the
    same manual filed twice is one answer, its page 12 is not two).
    """
    if result.get("dedup"):
        return result["dedup"]
    if (split_id(result["id"]) or ("",))[0] == "f":
        return result["id"]
    return " ".join(result["title"].lower().split())


def semantic_bucket(root, query, terms, phrase, limit):
    """Vector hits for *query*, shaped exactly like every other bucket.

    Returns ``(hits, note)``. Both are empty when semantic search is off — no
    embedder configured, no numpy, no index yet — and that is the normal case:
    the semantic side is an upgrade, never a requirement, so a failure here can
    only cost the extra results, never the search.

    Everything expensive is somebody else's problem: the index is built by a
    background pass (semindex.py --index, driven by the server's IndexService),
    never inside this call, which has a 30s tool timeout to respect.
    """
    try:
        import semindex
    except Exception:
        return [], ""
    idx = semindex.open_index(root, create=False)
    if idx is None:
        # No index on disk yet, or nothing to search with. Ask for one to be
        # built if an embedder IS configured — the request is a file, because a
        # tool subprocess has no way to talk to the server.
        try:
            semindex.request_index(root)
        except Exception:
            pass
        return [], ""
    try:
        prog = idx.progress()
        hits = idx.search(query, limit * 2)
        out = []
        for h in hits:
            text = h["text"]
            snippet, _ = best_window(text, terms, phrase)
            if not any(t in text.lower() for t in terms):
                # Nothing lexical to centre on: show the head of the passage
                # rather than a window around a match that is not there.
                snippet = clean_snippet(text)
            out.append({
                # An index built before make_id stores colon ids.
                "id": make_id(*split_id(h["locator"])),
                "title": h["heading"] or os.path.basename(h["rel"]),
                "snippet": snippet,
                "score": h["score"],
                "line_from": h["line_from"],
                "line_to": h["line_to"],
                "rel": h["rel"],
            })
        note = ""
        if not prog.get("complete"):
            # R2: a cap reached is DECLARED. "5 results" and "5 results, and a
            # third of your documents are not indexed yet" are opposite
            # messages, and the second is the one that tells the user to ask
            # again in a minute instead of concluding the answer is not there.
            semindex.request_index(root)
            note = (f"semantic index still building "
                    f"({prog.get('indexed', 0)} of {prog.get('total', 0)} files) "
                    f"— repeat this search later for more.")
        idx.close()
        return out, note
    except Exception as e:
        print(f"WARNING: semantic search unavailable: {e}", file=sys.stderr)
        return [], ""


def clean_snippet(text, width=SNIPPET_WIDTH):
    """The head of a passage, whitespace squeezed — used when no query term
    appears literally, which is exactly what a semantic hit can look like."""
    flat = " ".join(text.split())
    return flat[:width] + ("…" if len(flat) > width else "")


def drop_overlaps(sem_hits, keyword_hits):
    """Remove semantic hits that are the SAME passage as a keyword hit.

    dedup_key cannot do this job, for two separate reasons:

    - A PDF page reached BOTH ways is one answer with two keys. The keyword hit
      carries ``dedup`` (a hash of the page text); the semantic hit does not,
      so dedup_key falls through to the title and the two never meet. Measured
      on "clutch bolt torque specification": page 4 of 21_Clutch.pdf occupied
      the first TWO of five slots.
    - For ``f:`` ids dedup_key deliberately keys on the full id, because two
      paragraphs of one note are two answers. But a semantic chunk aggregates
      several paragraphs, so the chunk at line 3 CONTAINS the keyword hit at
      line 5 while carrying a different id. That is what line_from/line_to are
      stored for.

    The keyword hit wins in both cases: it is the tuned one, and it is the one
    whose snippet is centred on what the user actually typed.
    """
    exact = {h.get("id") for h in keyword_hits}
    ranges = {}
    for h in keyword_hits:
        parsed = split_id(h.get("id", ""))
        if parsed and parsed[0] == "f" and parsed[2] is not None:
            ranges.setdefault(parsed[1], []).append(parsed[2])
    out, seen = [], set()
    for h in sem_hits:
        hid = h.get("id")
        if hid in exact or hid in seen:
            continue
        spans = ranges.get(h.get("rel"))
        if spans and any(h.get("line_from", 0) <= n <= h.get("line_to", 0)
                         for n in spans):
            continue
        seen.add(hid)
        out.append(h)
    return out


def name_a_few(items, k=4):
    """Name a handful of files in a NOTE: the whole list would eat the 2000
    char budget the results themselves live in."""
    named = ", ".join(items[:k])
    if len(items) > k:
        named += f" +{len(items) - k} more"
    return named


def round_robin(buckets, limit):
    """Interleave non-empty buckets one item at a time, up to *limit*,
    skipping items already answered by another bucket (see dedup_key)."""
    active = [list(b) for b in buckets if b]
    out, seen = [], set()
    while active and len(out) < limit:
        nxt = []
        for b in active:
            if len(out) >= limit:
                break
            while b:                    # keep pulling until this bucket is new
                item = b.pop(0)
                key = dedup_key(item)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
                    break
            if b:
                nxt.append(b)
        active = nxt
    return out


def main():
    try:
        args = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as e:
        print(f"ERROR: invalid JSON input: {e}", file=sys.stderr)
        sys.exit(1)

    query = (args.get("query") or "").strip()
    if not query:
        print("ERROR: 'query' is required", file=sys.stderr)
        sys.exit(1)

    # Resolved, because every message below names it: with path "." the 4B
    # got "No matches ... in ." seven times and never saw it was searching
    # the workspace instead of the library.
    given = (args.get("path") or "").strip()
    library = os.path.abspath(os.path.expanduser(default_library_dir()))
    root = os.path.abspath(os.path.expanduser(given)) if given else library
    # A relative 'path' resolves in the workspace, but the folder the model
    # names is usually one of the LIBRARY's, read off a result id
    # (`library-speleo` from `p/library-speleo/guide.pdf#5`, or the id
    # itself): 7 of 8 runs on the 4B, 2026-12-20, each answered "not found".
    # The whole library is searched instead, so the ids stay the ones
    # local_read opens without a path.
    if (given and not os.path.exists(root)
            and not os.path.isabs(os.path.expanduser(given))):
        parsed = split_id(given)
        inside = parsed[1] if parsed and parsed[0] in ("f", "p") else given
        if os.path.exists(os.path.join(library, inside)):
            print(f"NOTE: '{given}' is in the library, not in the workspace: "
                  f"searched the whole library.")
            root, given = library, ""
    if not os.path.exists(root):
        print(f"ERROR: search path not found: {root}", file=sys.stderr)
        sys.exit(1)
    # Said only when nothing is found: a 'path' outside the library is the
    # likely reason, and "search again" alone sent it back to the same folder.
    elsewhere = (f" Without 'path' the search runs in {library}."
                 if given and os.path.isdir(library)
                 and not (root + os.sep).startswith(library + os.sep) else "")

    lang = (args.get("lang") or "").strip().lower()

    try:
        limit = int(args.get("limit") or 5)
    except (TypeError, ValueError):
        limit = 5
    limit = max(1, min(limit, 8))

    # Gather the files to search. ZIM ids must carry the archive's position
    # in the FULL sorted listing (before lang filtering), or local_read —
    # which never sees 'lang' — would reconstruct different indices.
    if os.path.isfile(root):
        ext = os.path.splitext(root)[1].lower()
        zim_files = [(1, root)] if root.lower().endswith(".zim") else []
        text_files = [root] if ext in READABLE_EXTS else []
        pdf_files = [root] if ext in PDF_EXTS else []
        text_root = os.path.dirname(root)
    else:
        zim_files = list(enumerate(list_zims(root), 1))
        text_files, pdf_files = collect_files(root)
        text_root = root

    # ZIM: optionally restrict to a language edition.
    if lang and zim_files:
        matched = [(i, z) for i, z in zim_files
                   if zim_matches_lang(os.path.basename(z), lang)]
        if matched:
            zim_files = matched
    # A cap that trims the library must SAY so: the answer may be sitting in an
    # archive nobody searched, and "no matches" would read as "not in the
    # library". The note goes to stdout because a tool's stderr is discarded on
    # a zero exit, so the model would never see it.
    dropped_zims = [os.path.basename(z) for _, z in zim_files[MAX_ZIM:]]
    zim_files = zim_files[:MAX_ZIM]

    if not zim_files and not text_files and not pdf_files:
        print(f"No searchable files in {root} (supported: *.zim, *.pdf, "
              f"{', '.join(sorted(TEXT_EXTS | OFFICE_EXTS))}).{elsewhere}")
        return

    terms, phrase = parse_query(query)

    # One weight table for the whole search (see sample_term_weights).
    try:
        weights, rare_term = sample_term_weights([z for _, z in zim_files], terms)
    except Exception:
        weights, rare_term = None, None

    # One bucket per ZIM archive.
    buckets = []
    for idx, z in zim_files:
        try:
            hits = search_zim(z, idx, query, terms, phrase, limit,
                              weights, rare_term)
        except ImportError as e:
            print(f"ERROR: libzim not installed in this interpreter "
                  f"({sys.executable}): {e}", file=sys.stderr)
            sys.exit(1)
        except Exception as e:
            print(f"WARNING: could not search {os.path.basename(z)}: {e}",
                  file=sys.stderr)
            hits = []
        if hits:
            buckets.append(hits)

    # Best-matching archive first — the SAME rule per_file already applies to
    # text files below. round_robin hands every bucket one slot per pass, so
    # bucket order decides who gets slot 1: left in listing order, an archive
    # that merely mentions the subject outranks the one that answers, purely by
    # filename. Measured on "effetto fotoelettrico Nobel" across two archives:
    # wikipedia_it_medicine took slots 1, 3 and 5 with Raggi X / Radiobiologia /
    # Fluoroscopia while the general Wikipedia, holding Einstein and the article
    # "Effetto fotoelettrico", got two. Following symlinks and raising MAX_ZIM
    # made this the common case rather than a corner.
    buckets.sort(key=lambda hits: hits[0]["score"], reverse=True)

    # One combined text bucket, kept diverse by round-robining across files
    # (ordered by each file's best-matching chunk).
    def rel_id(fp):
        rel = os.path.relpath(fp, text_root) if os.path.isdir(root) else os.path.basename(fp)
        return rel.replace(os.sep, "/")

    per_file = []
    for fp in text_files:
        hits = search_text_file(fp, rel_id(fp), terms, phrase)
        if hits:
            per_file.append(hits)

    # PDFs join the SAME bucket as the text files, and their scores are
    # comparable because both go through score_text. They are documents the
    # user deliberately put in this folder: the invariant that those come
    # before the encyclopedia is about ownership, not about file format.
    # A missing binary must NOT be reported as "these PDFs need OCR" — that
    # sends the user off to re-OCR files which are perfectly fine.
    pdf_no_tool = bool(pdf_files) and not shutil.which("pdftotext")

    pdf_skipped, pdf_notext = [], []
    candidates = [] if pdf_no_tool else pdf_files
    for fp in sorted(candidates, key=lambda p: pdf_priority(p, terms)):
        rel = rel_id(fp)
        hits, status = search_pdf_file(fp, rel, terms, phrase, _DEADLINE)
        # Named by relative PATH, not basename: the note exists so the file can
        # be acted on (OCR'd, or searched again), and a folder of manuals holds
        # the same basename twice.
        if status == "skipped":
            pdf_skipped.append(rel)
        elif status == "notext":
            pdf_notext.append(rel)
        if hits:
            per_file.append(hits)

    # A file on topic before one that only shares a few words with the query
    # (see the text_bucket placement below).
    per_file.sort(key=lambda hits: (hits[0]["on_topic"], hits[0]["score"]),
                  reverse=True)
    text_bucket = round_robin(per_file, limit)

    # The semantic bucket. NOT fused with RRF: the keyword scorer here is
    # heavily tuned (IDF weights sampled per search, rare-term anchors,
    # proximity, leave-one-out relaxation) and reciprocal-rank fusion would
    # flatten all of that into a position. One more bucket reuses the machinery
    # that is already here, and — the part that matters — with no embedder
    # configured `buckets` is byte-for-byte what it was before this existed.
    # RRF stays worth measuring AGAINST this baseline, not instead of it.
    sem_bucket, sem_note = semantic_bucket(root, query, terms, phrase, limit)
    sem_bucket = drop_overlaps(sem_bucket, text_bucket)

    at = 0
    if text_bucket:
        # FIRST, not last. round_robin serves buckets in order, so appending the
        # user's own documents behind every archive stopped reaching them at all
        # once MAX_ZIM went past `limit`: 10 archives and 8 slots means the 11th
        # bucket is never served. A note the user deliberately put in the library
        # outranks an encyclopedia article by construction — and it is one bucket,
        # so it costs one slot per pass. Its score is NOT comparable with the ZIM
        # scores (score_text counts occurrences, relevance weighs coverage), which
        # is why this is a fixed position and not part of the sort above.
        #
        # First only when it is on topic, though: most of the query's content
        # words. A document that shares one or two common words with the query
        # is no answer, and slot 1 is the one a small model treats as the
        # result. Not the rarest term: sampled from the smallest archive, it
        # was 'grotte' or even 'si' on this library. Measured on
        # the real library, 2026-12-19: "come si formano le grotte carsiche",
        # 27 searches by the 4B, slot 1 was a personal document matched only
        # on words like 'acqua' or 'formazione' in 26, the articles on caves
        # came after it. Otherwise it goes second, after the best archive:
        # still served on the first pass.
        own_first = text_bucket[0]["on_topic"]
        at = 0 if own_first else min(1, len(buckets))
        buckets.insert(at, text_bucket)
        at += 1
    if sem_bucket:
        # After the user's own documents, before the encyclopedias: the
        # ownership rule that puts text_bucket first still holds, and the
        # semantic hits come from those same files anyway.
        buckets.insert(at, sem_bucket)

    notes = []
    if sem_note:
        notes.append(sem_note)
    if pdf_no_tool:
        notes.append(f"{len(pdf_files)} PDF(s) in this folder were NOT searched: "
                     f"pdftotext (poppler-utils) is not installed.")
    if dropped_zims:
        notes.append(f"{len(dropped_zims)} archive(s) not searched "
                     f"(cap {MAX_ZIM}): {name_a_few(dropped_zims)} — narrow "
                     f"with lang or path.")
    # An INCOMPLETE index is declared on every search, results or not: the
    # answer may be sitting in a file this run never opened, and a partial
    # result set otherwise reads as a complete one.
    if pdf_skipped:
        notes.append(f"{len(pdf_skipped)} PDF(s) not searched yet (first-run "
                     f"text extraction ran out of time): "
                     f"{name_a_few(pdf_skipped, 2)} — repeat the same search "
                     f"to include them.")
    skipped = f" NOTE: {' '.join(notes)}" if notes else ""

    results = round_robin(buckets, limit)
    if not results:
        scanned = len(zim_files) + len(text_files) + len(pdf_files)
        # Un-OCR'd PDFs are listed ONLY here. On every search it would be
        # noise the model repeats to the user; with nothing found it is the
        # difference between "not in this folder" and "in a file I cannot
        # read".
        unsearchable = ""
        if pdf_notext:
            unsearchable = (f" NOTE: {len(pdf_notext)} PDF(s) have no text "
                            f"layer and cannot be searched (they need OCR): "
                            f"{name_a_few(pdf_notext)}.")
        # Ask for the retry HERE, in the same turn, the way local_read's fail()
        # does: told only "no matches", a small model reports back that the
        # library has nothing — measured on a folder of English service manuals
        # asked an Italian question, where the answer was one translated query
        # away.
        print(f"No matches for \"{query}\" in {root} "
              f"({scanned} file(s) searched).{elsewhere} Search again now with fewer or "
              f"different terms, and in the language the documents are written "
              f"in — manuals are usually English.{skipped}{unsearchable}")
        return

    # Compact rendering: one "id | title | snippet" line per result, total
    # under MAX_TOTAL so a whole search costs the model a few hundred tokens.
    header = f"{len(results)} result(s) for \"{query}\":"
    # The footer spells out the WHOLE call, path included, when the search ran
    # somewhere other than the shared library. An id only resolves against the
    # root that produced it, and the model does not carry that over on its own:
    # measured end-to-end on a folder of manuals, it called local_read(id) with
    # no path three times, got "file not found" under ~/myagent/library each
    # time, and told the user the answer was not in the documents — one line of
    # search output later.
    call = "local_read(id)" if not given else \
        f"local_read(id, path=\"{root}\")"
    footer = f"Read one with {call}.{skipped}"
    per_line = max(140, (MAX_TOTAL - len(header) - len(footer) - 2) // len(results))
    lines = [header]
    for r in results:
        line = f"{r['id']} | {r['title']} | {r['snippet']}"
        if len(line) > per_line:
            line = line[:per_line - 1].rstrip() + "…"
        lines.append(line)
    lines.append(footer)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
