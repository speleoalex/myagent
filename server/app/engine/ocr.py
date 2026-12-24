"""The words tesseract reads in a picture, and where each one sits.

One definition for two callers that came to the same recipe from different
problems: the privacy masking covers the names written in a picture before it
leaves (app.engine.picture_privacy), and the Desktop channel looks for the
text to click (connectors/.../desktop/channel.py). Both need a word with its
box and a TSV table, and both were tuned on the same grey picture blackened at
a threshold. The privacy reader asks for the segmentation it wants: ``--psm
11`` (sparse text: a screen is not an article) and, for the smoothed page that
reads a card's fields, ``--psm 6``. Keeping the run here is what makes the
recipe one.

What the caller does with the words stays the caller's: this module never
decides what a word means.
"""
from __future__ import annotations

import asyncio
import io
import shutil
import subprocess
import unicodedata
import re
from dataclasses import dataclass
from functools import lru_cache

#: Reading a screen or a photo. A picture that needs longer than this is one
#: the caller can do without, and the process is killed rather than waited on.
TIMEOUT = 30.0


class Unreadable(Exception):
    """The picture could not be read: no tesseract, a timeout, a broken file."""


@dataclass(frozen=True)
class Word:
    """One word as tesseract wrote it (punctuation included), in the pixels
    of the picture handed to :func:`lines`."""
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


_PLAIN = re.compile(r"[\W_]+", re.UNICODE)


def plain(text: str) -> str:
    """``text`` lower case, without accents and punctuation: a screen and a
    model write the same label differently ("Editor’s Choice", "Search…").
    One word at a time: separators go with the punctuation, so a whole phrase
    comes back glued ("editorschoice"). A word with nothing left (a dash, a
    lone bracket) gives ""."""
    folded = "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                     if not unicodedata.combining(c))
    return _PLAIN.sub("", folded)


def available() -> bool:
    return shutil.which("tesseract") is not None


@lru_cache(maxsize=1)
def _installed() -> frozenset:
    """The language packs tesseract has, read once."""
    try:
        done = subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    lines = done.stdout.decode("utf-8", "replace").splitlines()
    # The first line names the folder; a code is one word with no spaces.
    return frozenset(line.strip() for line in lines[1:] if line.strip() and " " not in line.strip())


def languages(*wanted: str) -> str | None:
    """The ``wanted`` languages that are installed, as tesseract's ``-l``
    value; None when none is (tesseract reads English by default). Asking for
    a pack a machine does not have is an error tesseract answers with nothing,
    and a picture that silently went out unmasked."""
    have = _installed()
    picked = [name for name in wanted if name in have]
    return "+".join(picked) or None


async def lines(image, *, lang: str | None = None, psm: int = 11,
                timeout: float = TIMEOUT) -> list[list[Word]]:
    """The words on ``image`` (a PIL picture), one list per line of text, each
    in the order tesseract read it. Raises :class:`Unreadable`."""
    # The encoding is a thread's work: a page a few thousand pixels wide takes
    # tens of milliseconds, and the caller is a running server.
    raw = await asyncio.to_thread(_encode, image)
    command = ["tesseract", "stdin", "stdout", "--psm", str(psm), "tsv"]
    if lang:
        command += ["-l", lang]
    try:
        proc = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        raise Unreadable("there is no tesseract on this server")
    try:
        out, _ = await asyncio.wait_for(proc.communicate(raw), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise Unreadable(f"reading the picture took over {timeout:.0f} s")
    if proc.returncode:
        raise Unreadable(f"tesseract failed ({proc.returncode})")
    return _parse(out)


def _encode(image) -> bytes:
    buffer = io.BytesIO()
    try:
        image.save(buffer, "PNG")
    except (OSError, ValueError, AttributeError) as e:
        raise Unreadable(f"the picture cannot be read ({e})")
    return buffer.getvalue()


def _parse(raw: bytes) -> list[list[Word]]:
    """The TSV table as lines of words. Keyed by block, paragraph and line
    (columns 2 to 4): tesseract's own grouping, which is what a run of words
    on one line means for both callers."""
    grouped: dict[tuple, list[Word]] = {}
    for row in raw.decode("utf-8", "replace").splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) != 12:
            continue
        text = cells[11].strip()
        if not text:
            continue
        try:
            left, top, width, height = (int(value) for value in cells[6:10])
            conf = float(cells[10])
        except ValueError:
            continue
        grouped.setdefault(tuple(cells[2:5]), []).append(
            Word(text, left, top, width, height, conf))
    return list(grouped.values())
