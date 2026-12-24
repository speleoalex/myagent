"""The readers: what turns a file of any format into text.

A reader is a folder holding ``reader.json`` (name, extensions, description,
programs it uses) and ``reader.py``, which defines ``read(path, ctx)`` and
returns a :class:`Document`. Readers live in two layers, read in place with
no install step, like the tools:

- the bundled one, the folders next to this file (``server/readers/``);
- the user's, ``MYAGENT_READERS`` (default ``<MYAGENT_HOME>/readers``), filled
  by hand, by an agent, or by an add-on. It wins: a folder named like a
  bundled reader replaces it, and an extension it claims is its own.

Kept OUT of the ``file_read`` tool's folder on purpose: editing a tool
copies its leaf folder into the user layer, so code shared with another tool
(the library reads Office files through here too) could not live there. That rule
is what left three copies of the Office extractor in three tools.

This module is imported by the ``file_read`` tool, by ``local_search`` and
``local_read`` (``full_text``), and run as ``readerkit.py --serve`` by the
server's transcriber (``app/speech.py``) and as ``readerkit.py --text`` by its
Try box (``app/engine/privacy.py``): a reader is code, and the server runs it
in a process of its own instead of importing it. It is stdlib only: the library
tools fall back to the system python when the app's venv is missing.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree

BUNDLED = Path(__file__).resolve().parent
MANIFEST = "reader.json"
MODULE = "reader.py"
# A zip that claims to expand to more than this is not a document anyone wants
# read; refusing before extracting makes a zip bomb a non-event.
MAX_UNCOMPRESSED = 80_000_000


# Where Context.text_file keeps the whole text of the files too long for one
# result, inside the workspace. Hidden: the library indexes an agent's folder
# and skips dot folders, and these are copies of files it already has.
TEXT_FILES = ".read"
# How long those texts, and the folders of Context.kept, outlive their last
# writing: they are of files read once.
KEEP_DAYS = 7


class ReaderError(Exception):
    """A file a reader cannot read, with the reason the model and the user
    get (``NOT readable: <reason>``)."""


@dataclass
class Section:
    """A sheet, a page, a slide; a whole text file is one untitled section.

    ``load`` returns the section's numbered blocks ``[(number, text)]``, and is
    called only when the section is shown: the OCR of page 120 of a scan is
    not done to read page 1. A block numbered ``None`` (a blank line between
    two paragraphs) is never a place a part starts.
    """
    title: str = ""
    heading: str = ""        # the line printed above it: "## Sheet: Costi"
    size: str = ""           # for the list of the other sections: "40 rows"
    load: Callable[[], list] | None = None
    # How many leading blocks are column titles, repeated above a part that
    # starts in the middle of the section: row 138 of a contact list means
    # nothing without the line that says which column is the phone.
    header_blocks: int = 0
    # Loading it costs minutes (the OCR of a scanned page): the whole text of
    # the file is not written out just to name it.
    slow: bool = False
    _blocks: list | None = field(default=None, repr=False)

    def blocks(self) -> list[tuple[int | None, str]]:
        if self._blocks is None:
            self._blocks = list(self.load()) if self.load else []
        return self._blocks

    def text(self) -> str:
        body = "\n".join(text for _, text in self.blocks())
        if not self.heading:
            return body
        return f"{self.heading}\n{body}" if body else self.heading


@dataclass
class View:
    """Something a file offers in place of its text: the frames of a video,
    the pictures of a document. ``run(ctx, rest)`` returns the tool's text, or
    ``(text, more)`` when there is a next part, ``more`` being the value that
    asks for it; ``rest`` is what followed the view's name ("frames 03:00")."""
    description: str
    run: Callable[["Context", str], str]


@dataclass
class Document:
    """What a reader returns. ``unit`` names a section ("sheet", "page",
    "slide"; "" for a file that is one block of text) and ``block`` a numbered
    block inside it ("row", "line"): the ``file_read`` tool builds its locators
    from these two words, so every reader is paged the same way. ``inside``
    is the first file of an archive, whose files read as ``<path>/<name>``
    (``member`` in its reader): the tool writes that call, with the path the
    model gave, which a reader handed a file taken out of another archive
    does not know."""
    kind: str
    sections: list[Section]
    unit: str = ""
    block: str = "line"
    summary: str = ""
    notes: list[str] = field(default_factory=list)
    views: dict[str, View] = field(default_factory=dict)
    inside: str = ""

    def text(self) -> str:
        """The whole document as one string: what the library indexes and
        what its ``f/<file>#<line>`` ids count lines in."""
        return "\n\n".join(s.text() for s in self.sections)


@dataclass
class Context:
    """What a reader may use besides the file."""
    workspace: Path
    state: Path              # writable and kept between calls: the caches
    language: str | None = None

    def scratch(self, path: Path, kind: str = "") -> Path:
        """A fresh folder for what a reader extracts from ``path``."""
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", path.stem)[:40] or "file"
        folder = self.state / "scratch" / f"{safe}-{_digest(path, kind)[:10]}"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def cached(self, path: Path, kind: str, compute: Callable[[], str]) -> str:
        """``compute()`` once per version of ``path``: a transcription or an
        OCR costs minutes, and paging through the result calls the reader
        again for every part."""
        entry = self.state / "cache" / f"{_digest(path, kind)}.txt"
        try:
            return entry.read_text(encoding="utf-8")
        except OSError:
            pass
        value = compute()
        try:
            entry.parent.mkdir(parents=True, exist_ok=True)
            tmp = entry.with_suffix(".part")
            tmp.write_text(value, encoding="utf-8")
            tmp.replace(entry)
        except OSError:
            pass
        return value

    def kept(self, path: Path, kind: str) -> Path:
        """A folder for what is made from ``path`` once and reused while the
        file is unchanged: a conversion, a file taken out of an archive.
        Making one drops those older than KEEP_DAYS, or an archive's files
        would pile up for good."""
        root = self.state / "converted"
        folder = root / _digest(path, kind)
        if not folder.is_dir():
            limit = time.time() - KEEP_DAYS * 86400
            for old in root.glob("*") if root.is_dir() else ():
                if old.stat().st_mtime < limit:
                    shutil.rmtree(old, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
        return folder

    def text_file(self, path: Path, compute: Callable[[], str]) -> Path | None:
        """The whole text of ``path`` as a file other tools can open (grep,
        a script), written once per version of ``path``. In the workspace
        because a sandboxed tool sees no other tool's state folder; copies
        older than KEEP_DAYS are dropped."""
        folder = self.workspace / TEXT_FILES
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", path.stem)[:40] or "file"
        target = folder / f"{safe}-{_digest(path, 'text')[:10]}.txt"
        try:
            if not target.exists():
                folder.mkdir(parents=True, exist_ok=True)
                limit = time.time() - KEEP_DAYS * 86400
                for old in folder.glob("*.txt"):
                    if old.stat().st_mtime < limit:
                        old.unlink()
                tmp = target.with_suffix(".part")
                tmp.write_text(compute(), encoding="utf-8")
                tmp.replace(target)
        except OSError:
            return None
        return target

    def deliver(self, file: Path, title: str) -> str:
        """The marker line that shows ``file`` to the user in the chat
        (app/tools/resources.py): the file is copied under
        ``<workspace>/_resources/`` with a content-addressed name, the same
        convention as show_file and local_read."""
        digest = hashlib.sha1(file.read_bytes()).hexdigest()[:12]
        rel = f"_resources/{file.stem}-{digest}{file.suffix}"
        dest = self.workspace / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            shutil.copyfile(file, dest)
        mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        clean = " ".join(title.split()).replace("|", "/").replace("]]", ")")
        return f"[[resource:{rel}|{mime}|{clean}]]"


def _digest(path: Path, kind: str) -> str:
    try:
        st = path.stat()
        stamp = f"{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        stamp = ""
    return hashlib.sha1(f"{path.resolve()}|{stamp}|{kind}".encode()).hexdigest()


def context_from_env(language: str | None = None) -> Context:
    """The context of a run started by the server: the workspace is the cwd
    (the registry runs every tool there) unless MYAGENT_WORKSPACE says so,
    the caches go to the tool's state folder, the only one a sandbox lets a
    tool write besides the workspace."""
    workspace = Path(os.environ.get("MYAGENT_WORKSPACE") or os.getcwd())
    state = os.environ.get("MYAGENT_STATE_DIR")
    # Per user: a folder shared by every user of the machine belongs to the
    # first one who makes it, and every other user's read then fails (the old
    # extractor's /tmp/myagent_extract did that on a host with three installs).
    state_dir = (Path(state) if state
                 else Path(tempfile.gettempdir()) / f"myagent-readers-{os.getuid()}")
    return Context(workspace=workspace, state=state_dir, language=language)


# --------------------------------------------------------------------- layers
def user_layer() -> Path:
    explicit = os.environ.get("MYAGENT_READERS")
    if explicit:
        return Path(explicit).expanduser()
    home = os.environ.get("MYAGENT_HOME") or os.path.join(os.path.expanduser("~"), "myagent")
    return Path(home).expanduser() / "readers"


def _manifest(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not (folder / MODULE).is_file():
        return None
    return data


def readers(user: Path | None = None) -> dict[str, dict]:
    """``{name: {folder, manifest, layer, overrides}}``, user layer first.
    ``user`` is the user layer when the caller knows it (the server passes
    its ``config.READERS_DIR``); a tool finds it in its environment."""
    found: dict[str, dict] = {}
    for layer, root in (("user", user or user_layer()), ("bundled", BUNDLED)):
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            if not folder.is_dir() or folder.name.startswith((".", "_")):
                continue
            manifest = _manifest(folder)
            if manifest is None:
                continue
            if folder.name in found:
                found[folder.name]["overrides"] = True
                continue
            found[folder.name] = {"folder": folder, "manifest": manifest,
                                  "layer": layer, "overrides": False}
    return found


def claims(table: dict[str, dict]) -> dict[str, str]:
    """Extension -> reader name; the user layer claims first."""
    owner: dict[str, str] = {}
    for layer in ("user", "bundled"):
        for name, entry in table.items():
            if entry["layer"] != layer:
                continue
            for ext in entry["manifest"].get("extensions") or []:
                owner.setdefault(str(ext).lower(), name)
    return owner


def _sniff_text(path: Path) -> bool:
    """A file with no known extension is text when its start has no NUL and
    decodes as UTF-8 (a cut multibyte character at the end is allowed)."""
    try:
        with path.open("rb") as fh:
            head = fh.read(8192)
    except OSError:
        return False
    if b"\0" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start >= len(head) - 3


def reader_name(path: Path, table: dict[str, dict] | None = None) -> str | None:
    table = readers() if table is None else table
    owner = claims(table)
    name = path.name.lower()
    # Longest suffix first: ".tar.gz" before ".gz".
    for ext in sorted(owner, key=len, reverse=True):
        if name.endswith(ext):
            return owner[ext]
    if "text" in table and _sniff_text(path):
        return "text"
    return None


_modules: dict[Path, object] = {}


def load(folder: Path):
    """The reader module in ``folder``, imported once per process."""
    module = _modules.get(folder)
    if module is None:
        name = "myagent_reader_" + re.sub(r"\W", "_", str(folder))
        spec = importlib.util.spec_from_file_location(name, folder / MODULE)
        if spec is None or spec.loader is None:
            raise ReaderError(f"reader {folder.name} cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _modules[folder] = module
    return module


def member_file(path: Path, ctx: Context) -> Path | None:
    """The file ``path`` names inside an archive (``backup.zip/docs/a.pdf``),
    taken out by the reader of the archive, the first part of ``path`` that
    is a file. None when there is none or its reader holds no files (a
    ``member`` function in reader.py). An archive inside one is followed."""
    parent = next((p for p in path.parents if p.exists()), None)
    if parent is None or not parent.is_file():
        return None
    table = readers()
    name = reader_name(parent, table)
    take = getattr(load(table[name]["folder"]), "member", None) if name else None
    if take is None:
        return None
    inner, rest = take(parent, path.relative_to(parent).as_posix(), ctx)
    return member_file(inner / rest, ctx) if rest else inner


def open_document(path: Path, ctx: Context) -> Document:
    """``path`` read by its reader. Raises ReaderError when none can."""
    table = readers()
    name = reader_name(path, table)
    if name is None:
        mime = mimetypes.guess_type(path.name)[0] or "binary"
        raise ReaderError(f"no reader for {path.suffix or 'this file'} ({mime}, "
                          f"{size_label(path)})")
    return load(table[name]["folder"]).read(path, ctx)


def full_text(path: str | Path) -> str | None:
    """The whole text of ``path``, or None when it cannot be read: the
    library's seam (local_search, local_read, the semantic index)."""
    path = Path(path)
    try:
        return open_document(path, context_from_env()).text()
    except Exception:
        return None


# -------------------------------------------------------------- reader helpers
def have(binary: str) -> bool:
    return shutil.which(binary) is not None


def run_cmd(cmd: list[str], timeout: int = 90,
            input_bytes: bytes | None = None) -> tuple[int, bytes, bytes]:
    """``(rc, stdout, stderr)``; rc 127 when the program is missing, 124 when
    it ran out of time."""
    try:
        p = subprocess.run(cmd, input=input_bytes, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, b"", f"{cmd[0]} not found".encode()
    except subprocess.TimeoutExpired:
        return 124, b"", f"{cmd[0]} timed out".encode()


def size_label(path: Path) -> str:
    try:
        return bytes_label(path.stat().st_size)
    except OSError:
        return "size unknown"


def bytes_label(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def count(n: int, word: str) -> str:
    """ "1 line", "2 lines": a summary reads as a sentence."""
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def lines(text: str) -> list[tuple[int, str]]:
    """Text as numbered line blocks."""
    return [(n, line) for n, line in enumerate(text.split("\n"), 1)]


def open_zip(path: Path) -> zipfile.ZipFile:
    """A ZIP-based document (OOXML, OpenDocument), refused when it would
    expand past MAX_UNCOMPRESSED."""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise ReaderError(f"not a valid {path.suffix} file ({e})") from e
    if sum(max(0, i.file_size) for i in zf.infolist()) > MAX_UNCOMPRESSED:
        zf.close()
        raise ReaderError(f"{path.name} expands to more than "
                          f"{MAX_UNCOMPRESSED // 1_000_000} MB")
    return zf


def xml_tag(elem) -> str:
    """An element's local name, namespace stripped. Namespace-agnostic on
    purpose: OOXML ships in a transitional and a strict flavour with
    different namespace URIs for the same elements."""
    tag = elem.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def xml_root(zf: zipfile.ZipFile, name: str):
    """One member of an open zip parsed, or None if missing or unparseable."""
    try:
        with zf.open(name) as fh:
            return ElementTree.parse(fh).getroot()
    except Exception:
        return None


# Cells and table cells are joined with this, never a newline: a table of
# torque values stops saying which figure belongs to which bolt when every
# cell lands on its own line. One space a side: the reader is a model, and
# " | " is the spelling it has seen a million times in markdown tables.
CELL_SEP = " | "
# What a viewer can open: pdfimages also writes raw .ccitt/.jbig2 streams for
# bilevel scans, and those are links to nothing.
VIEWABLE_IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff"}
OFFICE_MEDIA = ("word/media/", "ppt/media/", "xl/media/")
# Per call and per picture: the point is to let the user SEE a diagram, not to
# copy a photo library on every read.
MAX_IMAGES = 8
MAX_IMAGE_BYTES = 2_000_000


def numeric_key(name: str):
    """Sort key putting image2 before image10: parts and pages are numbered,
    and a lexical sort reads 1, 10, 2."""
    m = re.search(r"(\d+)(?=\.[^.]+$)", name)
    return (int(m.group(1)) if m else 0, name)


def office_media(zf: zipfile.ZipFile) -> list[str]:
    """The pictures embedded in an OOXML package, in numeric order."""
    names = [n for n in zf.namelist() if n.startswith(OFFICE_MEDIA)
             and os.path.splitext(n)[1].lower() in VIEWABLE_IMAGES
             and zf.getinfo(n).file_size <= MAX_IMAGE_BYTES]
    return sorted(names, key=numeric_key)


def unique_files(files: list[Path]) -> list[Path]:
    """Byte-identical duplicates dropped (a logo on every page of a PDF)."""
    seen, kept = set(), []
    for f in files:
        try:
            digest = hashlib.sha1(f.read_bytes()).hexdigest()
        except OSError:
            continue
        if digest not in seen:
            seen.add(digest)
            kept.append(f)
    return kept


def show_images(ctx: Context, files: list[Path], title: str) -> str:
    """The result of an ``images`` view: the pictures shown to the user, at
    most MAX_IMAGES."""
    files = unique_files(files)
    if not files:
        return f"OK: no pictures in {title}."
    shown = files[:MAX_IMAGES]
    total = f"{len(shown)} of {len(files)}" if len(files) > len(shown) else str(len(shown))
    noun = "picture" if total == "1" else "pictures"
    out = [f"OK: {total} {noun} of {title} shown to the user."]
    out += [ctx.deliver(f, f"{title} · {i}") for i, f in enumerate(shown, 1)]
    return "\n".join(out)


def office_images_view(path: Path) -> View | None:
    """The ``images`` view of an OOXML package, or None when it has none: a
    view that returns nothing is a line the model reads for nothing."""
    try:
        with open_zip(path) as zf:
            if not office_media(zf):
                return None
    except ReaderError:
        return None

    def run(ctx: Context, rest: str) -> str:
        folder = ctx.scratch(path, "images")
        files = []
        with open_zip(path) as zf:
            for name in office_media(zf):
                dest = folder / os.path.basename(name)
                with zf.open(name) as src, dest.open("wb") as fh:
                    shutil.copyfileobj(src, fh)
                files.append(dest)
        return show_images(ctx, files, path.name)

    return View("the pictures in the document, shown to the user", run)


def convert(path: Path, ctx: Context, target: str) -> Path:
    """``path`` converted by LibreOffice to ``target`` (an extension), cached
    per version of the file: a conversion takes seconds."""
    office = shutil.which("libreoffice") or shutil.which("soffice")
    if not office:
        raise ReaderError(f"{path.suffix} needs LibreOffice to be read, and it is "
                          f"not installed")
    done = ctx.kept(path, target) / f"{path.stem}.{target}"
    if done.is_file():
        return done
    # A profile of its own: a second LibreOffice (the user's, or another
    # conversion) holding the default profile makes this one exit silently.
    profile = (ctx.state / "lo-profile").resolve().as_uri()
    rc, _, err = run_cmd([office, f"-env:UserInstallation={profile}", "--headless",
                          "--norestore", "--convert-to", target, "--outdir",
                          str(done.parent), str(path)], timeout=180)
    if not done.is_file():
        reason = err.decode(errors="replace").strip()[:200] or f"exit {rc}"
        raise ReaderError(f"LibreOffice could not convert {path.name}: {reason}")
    return done


# ------------------------------------------------------------ transcription
def serve() -> None:
    """The server's transcriber (app/speech.py): one JSON request per stdin
    line, ``{"path", "language"}`` -> ``{"text", "language"}`` or
    ``{"error"}``, until stdin closes. It runs the ``transcribe`` of the
    reader that reads a .wav, so a user's audio reader is the one used.
    stdout carries only the replies: anything else printed goes to stderr, a
    native library writing to fd 1 included."""
    replies = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    for line in sys.stdin:
        try:
            request = json.loads(line)
            path = Path(request["path"])
            table = readers()
            name = reader_name(Path("x.wav"), table)
            module = load(table[name]["folder"]) if name else None
            if module is None or not hasattr(module, "transcribe"):
                raise ReaderError("no audio reader that transcribes")
            text, language = module.transcribe(path, request.get("language"))
            reply = {"text": text, "language": language or ""}
        # SystemExit too: the worker answers and stays.
        except (Exception, SystemExit) as e:
            reply = {"error": f"{type(e).__name__}: {e}"}
        replies.write(json.dumps(reply) + "\n")
        replies.flush()


def text_of(path: str) -> None:
    """``--text PATH``: the whole text of one file, as one JSON line,
    ``{"text"}`` or ``{"error"}`` — the Try box of the Privacy settings
    (``app/engine/privacy.py``), which shows a file as a masked model would
    read it. One file and out: there is no state to keep, unlike the
    transcriber."""
    try:
        document = open_document(Path(path), context_from_env())
        reply = {"text": document.text()}
    except Exception as e:      # what the reader said, for the window
        reply = {"error": str(e) or type(e).__name__}
    print(json.dumps(reply))


if __name__ == "__main__":
    # The readers import this module by name: without the alias they would
    # get a second copy, with classes of their own.
    sys.modules.setdefault("readerkit", sys.modules["__main__"])
    if sys.argv[1:] == ["--serve"]:
        serve()
    elif sys.argv[1:2] == ["--text"] and len(sys.argv) == 3:
        text_of(sys.argv[2])
    else:
        print("usage: readerkit.py --serve | --text <file>", file=sys.stderr)
        sys.exit(2)
