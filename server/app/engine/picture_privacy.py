"""Personal data written IN a picture, covered before the picture leaves.

The text path (app.engine.masking) cannot touch pixels: a screenshot of a chat
carries a name, an IBAN, a tax code in its own glyphs, and a cloud model reads
them whatever the payload's text says. So the picture is read with tesseract
(app.engine.ocr), the same sources that mask text look for their values in
what it read, and the boxes are painted over with the placeholder that source
earned (``[NAME_1]``, ``[IBAN_2]``...). The Masker is the payload's own, so the
model can answer "click [NAME_1]", the chat gets the real name back, and a tool
receives it already restored.

Three kinds of finding, the text path's order:

  0-1 secrets, formats and long identifiers. A check digit is NOT enough in a
      picture: tesseract misreads one character and a real IBAN stops being
      valid, so a token shaped like an identifier is covered whole (LONG_ID,
      LONG_NUMBER). It costs covering an order number now and then.
  2   the dictionary and the address book, matched TOLERANTLY: "Mato Ross" is
      what tesseract made of "Mario Rossi" in a small font, and an exact match
      would leave the name in clear. A whole name found this way keeps the
      DICTIONARY's spelling as its value, so what comes back into a tool call
      is the real one; a single word keeps what the picture reads.
  3   what a detector found in the OCR text (app.engine.pii_detect), matched
      exactly: it was found in the very text read here.

What OCR does not read is not covered: handwriting, a face, a logo, a QR code,
text too small or too stylised, a language whose pack is not installed.
docs/PRIVACY.md says so, with the numbers measured, because a picture that
goes out believing it is covered is worse than one that does not go out.

The words read from a picture are cached under ``CACHE_DIR/pictures`` (the
file holds the text of the picture, mode 0600, dropped after CACHE_DAYS), so a
turn that sends the same screenshot at every iteration pays the OCR once. The
placeholders are NOT cached: their numbers belong to one payload.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import json
import logging
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from app import config
from app.engine import face_detect, masking, ocr, pii_formats

try:                                    # a server without Pillow sends no picture
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:                     # pragma: no cover - exercised by the test
    Image = ImageDraw = ImageFilter = ImageFont = None

# HEIC (the photo of an iPhone) is a container Pillow does not open by itself:
# the decoder is a plugin, registered here when install.sh managed to install
# it. Without it a HEIC is refused like any picture this server cannot read
# (privacy.picture_preview says so) and a masked chat does not send it.
if Image is not None:
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass

log = logging.getLogger(__name__)

#: A cached reading is valid for this long, and holds this version of the rules
#: that turned pixels into words. Bump it when the reading changes (another
#: zoom, another pass, the quarter turn): what is cached is the reading, never
#: what to cover.
CACHE_VERSION = 3
CACHE_DAYS = 7
#: OCR runs on a copy no longer than this on its longest side: a 24-megapixel
#: photo takes seconds and reads no better.
MAX_SIDE = 2600
#: A screen narrow enough that its text is tiny is read twice as large (measured
#: on 75 labels of a Plasma desktop and a web page) — as long as the doubled page
#: still fits MAX_SIDE: a photograph of a document must not become ten
#: megapixels of noise, which is twenty seconds of OCR for nothing.
ZOOM_BELOW = MAX_SIDE // 2
#: Grey read as black or white at these levels. One pass finds what the other
#: loses, and the plain grey picture is read too: on a photograph of a card the
#: two thresholds find only the guilloche.
THRESHOLDS = (140, 120)
#: A reading is scored by the mean confidence of its words, and one below this
#: is one nobody is sure of: the picture is tried again at the three quarter
#: turns, and a turn wins only with this much more of what tesseract is sure of.
TURN_BELOW = 50.0
TURN_GAIN = 1.25
MIN_SURE_TURN = 6
#: Confidence at which a word counts as read rather than guessed.
SURE = 60
#: Below this a word of a way of reading that is NOT the surest one is the noise
#: of a patterned page or of the wrong orientation, and is dropped instead of
#: becoming a box.
WORD_FLOOR = 45
#: Fewer words than this is not a reading to score: a logo, a border.
MIN_WORDS = 3
TURNS = (90, 180, 270)
#: A word run compared with an entry of the dictionary, at most this many
#: words (a name with a particle) and at least this alike.
MAX_WORDS = 4
ALIKE = 0.80
#: Under this length one letter wrong is another word ("Roma" for "Roma").
ALIKE_SHORT = 0.85
MIN_ALIKE = 4
#: A token with letters and digits this long is an identifier: an IBAN, a card,
#: a tax code, a key. Covered whole, because a check digit a misread character
#: broke is no reason to let it out.
LONG_ID = re.compile(r"(?<![\w@])(?=[\w.-]{12,}(?![\w@]))"
                     r"(?=[\w.-]*\d)(?=[\w.-]*[A-Za-z])[\w.-]{12,}(?![\w@])")
LONG_NUMBER = re.compile(r"(?<!\d)\d{16,}(?!\d)")
#: The same number written in groups, as a card and sometimes an IBAN are:
#: three runs of digits or more, spaces only, on one line.
GROUPED = re.compile(r"(?<!\d)\d{3,6}(?:[ ]\d{3,6}){2,}(?!\d)")
#: What a group may look like when it continues an identifier just read.
NEXT_GROUP = re.compile(r"[ \t]([A-Za-z0-9]{4,})")
PREV_GROUP = re.compile(r"([A-Za-z0-9]{4,})[ \t]+$")
#: Kinds that may be written in groups and are widened to the whole thing.
WIDE_KINDS = ("ID", "IBAN", "CARD")
#: A box shorter than this cannot hold a readable placeholder: it is filled.
LABEL_MIN = 11
#: Light box, dark label: a vision model reads it, and so does an OCR pass of
#: the same picture (white on black is read by neither reliably). The value
#: underneath is covered all the same: the fill is opaque.
FILL, INK = (210, 210, 210), (0, 0, 0)
#: What a covered face says. Not a placeholder: there is no value behind it,
#: and the Masker would register a name to put back into the answer. It still
#: says a person is there, because an unlabelled grey rectangle leaves the
#: model guessing what was removed.
FACE_LABEL = "[PERSON]"

CACHE_DIR = config.CACHE_DIR / "pictures"


# ------------------------------------------------------------------- reading

@dataclass(frozen=True)
class Reading:
    """A picture decoded and read: its words, in the pixels of the picture,
    and the faces in it.

    ``faces`` is None when this server cannot look for a face at all (no
    OpenCV, no model): that is NOT the same as no face found, and the caller
    that asked for faces to be covered withholds the picture rather than send
    one it cannot promise anything about."""
    mime: str
    raw: bytes
    lines: list[list[ocr.Word]]
    faces: list[tuple[int, int, int, int]] | None = None

    @property
    def text(self) -> str:
        """What the picture says, line by line: what the detectors read."""
        return "\n".join(" ".join(word.text for word in line) for line in self.lines)


@dataclass(frozen=True)
class Cover:
    """One rectangle, and the value behind the placeholder that covers it.

    ``label`` is painted as it is, and is for what has no value behind it: a
    face is covered, never restored, so it does not go through the Masker's
    placeholders (which would register a name to put back in the answer)."""
    value: str
    kind: str
    rank: int
    left: int
    top: int
    width: int
    height: int
    label: str | None = None


@dataclass(frozen=True)
class Prepared:
    """A picture and what to paint over it. ``render`` writes the placeholders
    the payload's Masker hands out, so two pictures and a line of text saying
    the same name get the same ``[NAME_1]``."""
    mime: str
    raw: bytes
    covers: tuple[Cover, ...]

    def render(self, tag) -> str | None:
        """The picture with the boxes painted, as a ``data:`` URI; None when
        it cannot be written (then it is not sent, like one that could not be
        read)."""
        try:
            return self._render(tag)
        except (OSError, ValueError) as e:
            log.warning("privacy: a picture could not be covered: %s", e)
            return None

    def _render(self, tag) -> str:
        image = Image.open(io.BytesIO(self.raw))
        image.load()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        draw = ImageDraw.Draw(image)
        fonts: dict[int, object] = {}
        for cover in self.covers:
            draw.rectangle([cover.left, cover.top,
                            cover.left + cover.width, cover.top + cover.height], fill=FILL)
            label = (cover.label if cover.label is not None
                     else tag(cover.kind, cover.value, cover.rank))
            if cover.height < LABEL_MIN:
                continue
            font = fonts.setdefault(cover.height, _font(cover.height))
            if font is None or draw.textlength(label, font=font) > cover.width:
                continue        # no room for the placeholder: the fill is the cover
            draw.text((cover.left + 1, cover.top), label, fill=INK, font=font)
        buffer = io.BytesIO()
        if self.mime in ("image/png", "image/webp", "image/gif", "image/bmp"):
            image.save(buffer, "PNG")
            mime = "image/png"
        else:
            image.save(buffer, "JPEG", quality=92)
            mime = "image/jpeg"
        return f"data:{mime};base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _font(size: int):
    """A font of the box's height, or None on a Pillow too old to size its
    default: then the box is filled and left unlabelled."""
    try:
        return ImageFont.load_default(size=max(8, min(size - 2, 16)))
    except (TypeError, OSError):
        return None


def urls(messages: list[dict]) -> list[str]:
    """The pictures in a payload, once each, in the order they are read."""
    found: dict[str, None] = {}
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url")
                if isinstance(url, str) and url:
                    found.setdefault(url, None)
    return list(found)


async def read(url: str, store: bool = True) -> Reading | None:
    """The picture decoded and read, or None when it cannot be: no tesseract,
    no Pillow, a broken ``data:`` URI, a reading that timed out. The caller
    does not send a picture it could not read (privacy.mask_call).

    ``store`` keeps the reading on disk for the next turn that sends the same
    picture; False for a picture looked at once, as the Try box does: its
    words are the private ones, and a test leaves nothing behind."""
    if Image is None or not ocr.available():
        return None
    # Decoding a photograph is tens of milliseconds of CPU: off the loop, the
    # server keeps answering while it happens.
    decoded = await asyncio.to_thread(_decode, url)
    if decoded is None:
        return None
    mime, raw = decoded
    key = hashlib.sha1(raw).hexdigest()
    lines = _cached(key)
    if lines is None:
        lines = await _words(raw)
        if lines is None:
            return None
        if store:
            _store(key, lines)
    # Faces every time, not stored with the words: finding them is tens of
    # milliseconds against the hundreds of the reading, and a cache written
    # when OpenCV was not installed would answer "cannot tell" for good.
    faces = await asyncio.to_thread(face_detect.find, raw)
    return Reading(mime, raw, lines, faces)


#: What a picture's bytes start with. The type a file declares is not always
#: its type: a phone, a server or a browser can say application/octet-stream
#: for a JPEG, and a picture taken for a document would be READ (its text
#: OCR'd and masked) instead of COVERED, which is the opposite of the point.
_PICTURE_STARTS = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a",
                   b"II*\x00", b"MM\x00*", b"\x00\x00\x01\x00")
#: The brands of an ISO base media file that hold a picture. A video starts
#: with ``ftyp`` too (isom, mp42): it must not be taken for a picture.
_PICTURE_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis",
                   b"mif1", b"msf1", b"avif", b"avis"}
#: Sizes of the header right after a bitmap's file header.
_BMP_HEADERS = {12, 40, 52, 56, 64, 108, 124}


def looks_like_picture(raw: bytes) -> bool:
    """Whether ``raw`` starts like a picture (PNG, JPEG, GIF, BMP, TIFF, ICO,
    WebP, HEIC/AVIF). The bytes do not lie, and a picture has to be covered.

    On the whole signature, never on two letters: a text file can begin with
    ``BM``, and a video with ``ftyp``."""
    if raw.startswith(_PICTURE_STARTS):
        return True
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return True
    if raw[4:8] == b"ftyp" and raw[8:12] in _PICTURE_BRANDS:
        return True
    return (raw[:2] == b"BM" and len(raw) >= 18
            and int.from_bytes(raw[14:18], "little") in _BMP_HEADERS)


def data_uri(url: str) -> tuple[str, bytes] | None:
    """``(type, bytes)`` of a ``data:`` URI, None when it is not one or its
    bytes do not decode. A link gives None: it is not bytes this server has,
    so it can neither be read nor covered. Shared with the Try box of the
    settings (``privacy.file_preview``), which takes any file this way."""
    if not url.startswith("data:") or "," not in url:
        return None
    header, _, encoded = url.partition(",")
    mime = header[5:].split(";", 1)[0].strip().lower() or "application/octet-stream"
    try:
        return mime, base64.b64decode(encoded, validate=False)
    except (ValueError, binascii.Error):
        return None


def _decode(url: str) -> tuple[str, bytes] | None:
    """``(mime, bytes)`` of a ``data:`` URI holding a picture, by its type or
    by its bytes (``looks_like_picture``). A link to a picture gives None: it
    cannot be covered, so it is not sent either."""
    decoded = data_uri(url)
    if decoded is None or not (decoded[0].startswith("image/")
                               or looks_like_picture(decoded[1])):
        return None
    return decoded


async def _words(raw: bytes) -> list[list[ocr.Word]] | None:
    """The words on the picture, boxes back in ITS pixels. None when no way of
    reading it gave anything.

    The picture is read several ways at once — as it is, larger, blackened at
    the two thresholds, and smoothed for the pages whose text sits on a pattern
    — and their words are joined: one way finds what another loses, which is
    why the two thresholds were joined before. It matters more than it sounds:
    on a photograph of a health card the thresholds read 950 words of guilloche
    and miss the tax code, while the smoothed page with the other segmentation
    reads it. The join is bounded by confidence, so the noise a way invents
    does not become boxes: only the way tesseract is surest of contributes all
    its words. The ways that agree are joined once (:func:`_dedupe`): the same
    line read five times is one line.

    A reading nobody is sure of is tried again turned by a quarter, because a
    page scanned sideways reads as noise."""
    # Opening, shrinking, greying, smoothing, turning and blackening a picture
    # is CPU work: it happens off the loop, like the encoding of tesseract's call.
    ways = await asyncio.to_thread(_pages, raw)
    if not ways:
        return None
    lang = ocr.languages("eng", "ita")
    reads = await asyncio.gather(*(ocr.lines(page, lang=lang, psm=psm) for page, _factor, psm in ways),
                                 return_exceptions=True)
    read_ok = [(index, read) for index, read in enumerate(reads)
               if not isinstance(read, Exception)]
    if not read_ok:
        log.info("privacy: a picture could not be read: %s", reads[0])
        return None
    score, best = max((_score(read), index) for index, read in read_ok)
    if score < TURN_BELOW:
        page, factor, psm = ways[best]
        turns = await asyncio.gather(*(ocr.lines(_turned(page, angle), lang=lang, psm=psm)
                                       for angle in TURNS), return_exceptions=True)
        for angle, read in zip(TURNS, turns):
            if isinstance(read, Exception) or not _surpasses(read, reads[best]):
                continue
            # The turned page speaks for the whole picture: what the ways read
            # of it as it came is the noise of the wrong orientation.
            return _scaled(_unturned(read, angle, page.width, page.height), factor)
    lines: list[list[ocr.Word]] = []
    for index, read in read_ok:
        lines += _scaled(read, ways[index][1], floor=0 if index == best else WORD_FLOOR)
    return _dedupe(lines)


def _dedupe(lines: list[list[ocr.Word]]) -> list[list[ocr.Word]]:
    """One line per line of the picture, not one per way of reading it: the
    ways that agree repeat the same words over the same pixels, four or five
    times over, and the repeat is what the detectors, the NER model's window
    and the cached text would read. Two lines of the same text far apart are
    two lines of the picture (a name printed twice) and stay."""
    kept: dict[str, list[tuple[int, int]]] = {}
    out: list[list[ocr.Word]] = []
    for line in lines:
        text = " ".join(word.text for word in line)
        left = min(word.left for word in line)
        top = min(word.top for word in line)
        spots = kept.setdefault(text, [])
        if any(abs(left - l) <= 12 and abs(top - t) <= 12 for l, t in spots):
            continue
        spots.append((left, top))
        out.append(line)
    return out


def _scaled(read: list[list[ocr.Word]], factor: float, floor: float = 0):
    """A reading with its boxes back in the picture's own pixels (``factor`` is
    what they were enlarged by, if anything) and, below ``floor``, its words
    dropped: a word tesseract is not even half sure of is not a word to cover
    or to match a name on, and it is what the noise of a patterned page or of
    the wrong orientation looks like."""
    out = []
    for line in read:
        kept = []
        for word in line:
            if word.conf < floor:
                continue
            kept.append(ocr.Word(word.text, round(word.left / factor),
                                 round(word.top / factor),
                                 max(1, round(word.width / factor)),
                                 max(1, round(word.height / factor)), word.conf))
        if kept:
            out.append(kept)
    return out


def _score(lines: list[list[ocr.Word]]) -> float:
    """How sure tesseract is of a reading: the mean confidence of its words.
    A picture read as noise has many words and little confidence in any of
    them, which is why a count alone would prefer the noise."""
    words = [word for line in lines for word in line if word.conf >= 0]
    if len(words) < MIN_WORDS:
        return 0.0
    return sum(word.conf for word in words) / len(words)


def _surpasses(lines: list[list[ocr.Word]], than: list[list[ocr.Word]]) -> bool:
    """Whether ``lines`` is a reading of a page TURNED, and clearly better than
    ``than``: the same page upright can be read with a low mean confidence and
    still be the right way up, so a turn has to bring more words tesseract is
    sure of, not merely a different average."""
    return _sure(lines) >= max(MIN_SURE_TURN, TURN_GAIN * _sure(than))


def _sure(lines: list[list[ocr.Word]]) -> int:
    return sum(1 for line in lines for word in line if word.conf >= SURE)


def _turned(page, degrees: int):
    """``page`` turned clockwise by a quarter, a half or three quarters."""
    return page.rotate(-degrees, expand=True)


def _unturned(lines: list[list[ocr.Word]], degrees: int, width: int, height: int):
    """The words of a turned page, back in the pixels of the page as it came:
    ``width`` and ``height`` are its size BEFORE the turn. Without this the
    boxes would sit on the picture where the turned page had them, and paint
    over whatever is there — a name left in clear under a box somewhere else."""
    out = []
    for line in lines:
        words = []
        for word in line:
            left, top, wide, tall = word.left, word.top, word.width, word.height
            if degrees == 90:                  # the page was turned clockwise
                left, top = top, height - (left + wide)
                wide, tall = tall, wide
            elif degrees == 180:
                left, top = width - (left + wide), height - (top + tall)
            else:                              # 270: turned the other way
                left, top = width - (top + tall), left
                wide, tall = tall, wide
            words.append(ocr.Word(word.text, left, top, wide, tall, word.conf))
        out.append(words)
    return out


def _pages(raw: bytes):
    """The ways tesseract reads this picture: ``(page, factor, psm)``, the
    factor being what its boxes are divided by to come back to the picture's
    own pixels. The smoothed page is read as one block (``--psm 6``) because
    that is what reads a card's fields where the sparse mode (``--psm 11``)
    reads none of them."""
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception as e:              # a truncated file, a format Pillow skips
        log.info("privacy: a picture could not be opened: %s", e)
        return None
    picture, scale = _fit(image)
    grey = picture.convert("L")
    # Twice as large, for the screens whose text is tiny — but never past the
    # size OCR is allowed to work on: a photograph already near MAX_SIDE
    # doubled becomes ten megapixels of guilloche, which tesseract reads in
    # twenty seconds and finds nothing in.
    zoom = 2 if grey.width <= ZOOM_BELOW else 1
    large = grey
    ways = [(grey, scale, 11)]
    if zoom > 1:
        large = grey.resize((grey.width * zoom, grey.height * zoom), Image.Resampling.LANCZOS)
        ways.append((large, zoom * scale, 11))
    ways += [(_blackened(large, level), zoom * scale, 11) for level in THRESHOLDS]
    ways.append((grey.filter(ImageFilter.MedianFilter(3)), scale, 6))
    return ways


def _blackened(page, level: int):
    return page.point(lambda value, cut=level: 255 if value > cut else 0)


def _fit(image):
    """The picture, and how much its pixels were divided by for the OCR."""
    longest = max(image.width, image.height)
    if longest <= MAX_SIDE:
        return image, 1.0
    scale = MAX_SIDE / longest
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS), scale


# -------------------------------------------------------------------- cache

def _cache_path(key: str) -> Path:
    return CACHE_DIR / f"{key}.json"


def _cached(key: str) -> list[list[ocr.Word]] | None:
    try:
        data = json.loads(_cache_path(key).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("version") != CACHE_VERSION:
        return None
    try:
        return [[ocr.Word(str(t), int(l), int(p), int(w), int(h), float(c))
                 for t, l, p, w, h, c in line] for line in data["lines"]]
    except (KeyError, TypeError, ValueError):
        return None


_pruned = 0.0


def _store(key: str, lines: list[list[ocr.Word]]) -> None:
    global _pruned
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = _cache_path(key)
        path.write_text(json.dumps({"version": CACHE_VERSION,
                                    "lines": [[[w.text, w.left, w.top, w.width, w.height,
                                                round(w.conf, 1)] for w in line]
                                              for line in lines]}), encoding="utf-8")
        path.chmod(0o600)
    except OSError as e:
        log.info("privacy: the reading of a picture was not cached: %s", e)
        return
    now = time.time()
    if now - _pruned < 3600:
        return
    _pruned = now
    for old in CACHE_DIR.glob("*.json"):
        try:
            if now - old.stat().st_mtime > CACHE_DAYS * 86400:
                old.unlink()
        except OSError:
            pass


# ------------------------------------------------------------------- covers

def covers(reading: Reading, recognizer, entries=(), detected=(),
           faces: bool = False) -> Prepared:
    """What to cover in ``reading``, in the order the values appear.
    ``recognizer``: the payload's (None when the rules are unticked);
    ``entries``: the dictionary and the address book as written, for the
    tolerant match; ``detected``: what the detectors found in this payload;
    ``faces``: cover the faces too (the settings' switch)."""
    index = _index(entries)
    found_rec = masking.Recognizer([], list(detected), as_written=True) if detected else None
    # A document number under the card's own "NUMERO" field is found by what
    # sits ABOVE the line (the card's name), and the sources are asked one line
    # at a time: the whole page is read once for those values, then each is
    # covered where it is written.
    whole = "\n".join(_joined(line)[0] for line in reading.lines)
    document_numbers: list[str] = []
    # A rule like the others: unticked, nothing found by shape is covered.
    if recognizer is not None and recognizer.formats:
        document_numbers = list(dict.fromkeys(pii_formats.field_document_numbers(whole)))
    found: list[Cover] = []
    for line in reading.lines:
        found += _line(line, recognizer, found_rec, index, document_numbers)
    if faces:
        found += [Cover(value="", kind="PERSON", rank=2, left=left, top=top,
                        width=width, height=height, label=FACE_LABEL)
                  for left, top, width, height in reading.faces or ()]
    return Prepared(reading.mime, reading.raw, tuple(found))


def _line(words: list[ocr.Word], recognizer, detected_rec, index,
          document_numbers=()) -> list[Cover]:
    """One line of text: what the sources find in it, resolved by masking's
    own rule for overlaps, and turned into boxes. ``document_numbers`` are the
    values the whole page found under a field label, covered on the line they
    are written on."""
    text, offsets = _joined(words)
    if not text:
        return []
    spans = list(recognizer.spans(text)) if recognizer is not None else []
    spans += masking.exact_spans(text, ((value, "ID") for value in document_numbers))
    if detected_rec is not None:
        spans += detected_rec.entry_spans(text, masking.DETECTED)
    spans += _identifiers(text, recognizer)
    spans = [_widen(text, span) if span[2] in WIDE_KINDS and span[3] <= 1 else span
             for span in spans]
    values: dict[tuple[int, int], str] = {}
    for span, written in _alike(text, words, offsets, index):
        spans.append(span)
        values[(span[0], span[1])] = written
    out: list[Cover] = []
    for start, end, kind, rank in masking.select(spans, []):
        box = _box(words, offsets, start, end)
        if box is not None:
            out.append(Cover(values.get((start, end), text[start:end]), kind, rank, *box))
    return out


def _joined(words: list[ocr.Word]) -> tuple[str, list[tuple[int, int]]]:
    """The line as one string, and where each word sits in it: the formats and
    the masking sources work on characters, the picture on boxes."""
    parts: list[str] = []
    offsets: list[tuple[int, int]] = []
    at = 0
    for word in words:
        if parts:
            at += 1
        offsets.append((at, at + len(word.text)))
        parts.append(word.text)
        at += len(word.text)
    return " ".join(parts), offsets


def _box(words, offsets, start: int, end: int):
    """The union of the words a span touches: a name of two words is one
    rectangle, like the one placeholder it earns. A margin of an eighth of the
    height, because tesseract's box is tighter than the glyphs it read: a
    covered tax code whose first letter still shows is not covered."""
    picked = [word for word, (left, right) in zip(words, offsets) if left < end and start < right]
    if not picked:
        return None
    left = min(word.left for word in picked)
    top = min(word.top for word in picked)
    right = max(word.right for word in picked)
    bottom = max(word.bottom for word in picked)
    pad = max(3, (bottom - top) // 3)
    left, top, right, bottom = left - pad, top - pad, right + pad, bottom + pad
    left, top = max(0, left), max(0, top)
    return left, top, max(1, right - left), max(1, bottom - top)


def _identifiers(text: str, recognizer) -> list[tuple[int, int, str, int]]:
    """The tokens long enough to be an identifier, letters and digits both,
    or a number written in groups: an IBAN, a card, a tax code, a key. Only
    with the rules ticked."""
    if recognizer is None or not recognizer.formats:
        return []
    found = [(m.start(), m.end(), "ID", 1) for m in LONG_ID.finditer(text)]
    found += [(m.start(), m.end(), "ID", 1) for m in LONG_NUMBER.finditer(text)]
    found += [(m.start(), m.end(), "ID", 1) for m in GROUPED.finditer(text)]
    return found


def _widen(text: str, span: tuple[int, int, str, int]) -> tuple[int, int, str, int]:
    """``span`` with the groups written beside it: an IBAN read as
    ``IT60X0542811 01000000123456`` is one value, and covering half of it
    leaves the account number in clear. A neighbour without a digit ends the
    identifier, so a sentence is not swallowed."""
    start, end, kind, rank = span
    while True:
        following = NEXT_GROUP.match(text, end)
        if not following or not any(c.isdigit() for c in following.group(1)):
            break
        end = following.end(1)
    while True:
        before = PREV_GROUP.search(text, 0, start)
        if not before or not any(c.isdigit() for c in before.group(1)):
            break
        start = before.start(1)
    return start, end, kind, rank


# ------------------------------------------------------- the tolerant match

def _fold(text: str) -> str:
    return " ".join(masking.fold(text)[0].split())


def _index(entries) -> dict[tuple[int, str], list[tuple[str, str, str]]]:
    """The entries by number of words and first letter: a picture is compared
    with the whole address book at every word run, and the first letter is
    what an OCR error almost never changes."""
    table: dict[tuple[int, str], list[tuple[str, str, str]]] = {}

    def add(key: str, kind: str, value: str) -> None:
        if len(key) >= 2 and key[0].isalpha():
            table.setdefault((len(key.split()), key[0]), []).append((key, kind, value))

    for text, kind in entries:
        if kind == "PHONE":
            # Found by its digits: a phone in a picture is the formats' job
            # (pii_formats), and comparing digits character by character would
            # match every price on the screen.
            continue
        key = _fold(text)
        add(key, kind, text)
        if kind == "NAME" and " " in key:
            for word in key.split():
                if len(word) >= 3:      # particles are words of every sentence
                    add(word, kind, text)
    return table


def _alike(text: str, words: list[ocr.Word], offsets, index):
    """``(span, value)`` for every word run that is a dictionary entry written
    a little differently: the OCR's own errors, tolerated."""
    if not index:
        return []
    plain = [ocr.plain(word.text) for word in words]
    out = []
    for size in range(1, MAX_WORDS + 1):
        for start in range(len(plain) - size + 1):
            run = plain[start:start + size]
            if not all(run):
                continue
            written = " ".join(run)
            for key, kind, value in index.get((size, run[0][0]), ()):
                if written == key or not _similar(written, key):
                    continue
                # A single word taken from a longer name (the surname of "Mario
                # Rossi", or a name the OCR split on two lines) is the text
                # path's rule: a capital initial, or it is a common word.
                if len(key.split()) < len(value.split()) and not words[start].text[:1].isupper():
                    continue
                span = (offsets[start][0], offsets[start + size - 1][1])
                # The dictionary's spelling comes back into a tool call: a
                # whole name is that spelling, a single word is what is read.
                kept = value if len(key.split()) == size else \
                    " ".join(word.text for word in words[start:start + size])
                out.append(((span[0], span[1], kind, 2), kept))
    return out


def _similar(written: str, key: str) -> bool:
    longest = max(len(written), len(key))
    if longest < MIN_ALIKE or written[:1] != key[:1]:
        return False
    limit = ALIKE_SHORT if longest < 8 else ALIKE
    return SequenceMatcher(None, written, key).ratio() >= limit
