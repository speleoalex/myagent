"""An archive: the files inside, one a line with its size, each one read by
its own reader.

A file inside is named after the archive's path, ``backup.zip/docs/a.pdf``:
the ``file_read`` tool asks ``member`` here for it (readerkit.member_file),
and reads what comes out like any other file, paging included. A single
compressed file (``syslog.2.gz``) is read as the file it holds.

Standard library only, so ZIP and tar work wherever MyAgent runs. A file is
taken out under its own base name in a folder of the reader's state, never
at the path the archive gives it: a name like ``../../x`` cannot write
anywhere else. Sizes are checked against MAX_UNCOMPRESSED before anything
is written, and a single compressed file, whose size is known only by
unpacking it, is stopped there.
"""
import bz2
import difflib
import gzip
import json
import lzma
import tarfile
import zipfile
from pathlib import Path

from readerkit import (MAX_UNCOMPRESSED, Document, ReaderError, Section, bytes_label, count,
                       open_document)

COMPRESSED = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}
# What a broken or unsupported archive raises from the standard library.
FAILURES = (OSError, EOFError, zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError,
            NotImplementedError)


def clean(name: str) -> str:
    """A member's name as it is listed and asked for: forward slashes, no
    leading ``./`` or ``/``."""
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    return name.lstrip("/")


def files(path: Path, ctx) -> tuple[str, dict[str, int]]:
    """The archive's format and its files: ``{name: size}``, in its order.
    Kept per version of the archive: listing a tar.gz unpacks all of it, and
    every part of a file inside asks again which files there are."""
    return json.loads(ctx.cached(path, "files", lambda: json.dumps(listing(path))))


def listing(path: Path) -> tuple[str, dict[str, int]]:
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                return "ZIP", {clean(i.filename): i.file_size
                               for i in zf.infolist() if not i.is_dir()}
        with tarfile.open(path) as tf:
            return "tar", {clean(m.name): m.size for m in tf if m.isfile()}
    except FAILURES as e:
        raise ReaderError(f"not a valid archive ({e})") from e


def single(path: Path) -> bool:
    """A compressed file that is not a tar: one file inside, unnamed."""
    if path.suffix.lower() not in COMPRESSED or zipfile.is_zipfile(path):
        return False
    try:
        return not tarfile.is_tarfile(path)
    except FAILURES:
        return True


def write(source, target: Path) -> None:
    """``source`` (an open member) into ``target``, stopped past
    MAX_UNCOMPRESSED; through a ``.part`` file, so a broken run leaves
    nothing that looks done."""
    part = target.with_name(target.name + ".part")
    written = 0
    with part.open("wb") as out:
        while chunk := source.read(1 << 20):
            written += len(chunk)
            if written > MAX_UNCOMPRESSED:
                out.close()
                part.unlink()
                raise ReaderError(f"{target.name} expands to more than "
                                  f"{MAX_UNCOMPRESSED // 1_000_000} MB")
            out.write(chunk)
    part.replace(target)


def take(path: Path, name: str, ctx) -> Path:
    """The file ``name`` of the archive, written once per version of it."""
    target = ctx.kept(path, "member " + name) / (Path(name).name or "file")
    if target.is_file():
        return target
    try:
        if single(path):
            with COMPRESSED[path.suffix.lower()](path) as source:
                write(source, target)
        elif zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                info = next(i for i in zf.infolist() if clean(i.filename) == name)
                if info.file_size > MAX_UNCOMPRESSED:
                    raise ReaderError(f"{name} expands to more than "
                                      f"{MAX_UNCOMPRESSED // 1_000_000} MB")
                with zf.open(info) as source:
                    write(source, target)
        else:
            with tarfile.open(path) as tf:
                info = next(m for m in tf if m.isfile() and clean(m.name) == name)
                if info.size > MAX_UNCOMPRESSED:
                    raise ReaderError(f"{name} expands to more than "
                                      f"{MAX_UNCOMPRESSED // 1_000_000} MB")
                write(tf.extractfile(info), target)
    except (StopIteration, KeyError) as e:
        raise ReaderError(f"{name} is not in {path.name}") from e
    except RuntimeError as e:  # what zipfile raises for an encrypted member
        raise ReaderError(f"{name} is protected by a password") from e
    except FAILURES as e:
        raise ReaderError(f"{name} cannot be taken out of {path.name} ({e})") from e
    return target


def member(path: Path, name: str, ctx) -> tuple[Path, str]:
    """The file of the archive that ``name`` starts with, taken out, and
    what is left of ``name`` after it: ``("…/b.zip", "c.txt")`` for
    ``b.zip/c.txt``, an archive inside this one."""
    parts = clean(name).split("/")
    held = files(path, ctx)[1]
    for end in range(len(parts), 0, -1):
        inner = "/".join(parts[:end])
        if inner in held:
            return take(path, inner, ctx), "/".join(parts[end:])
    # The 4B wrote dat/clienti.csv for dati/clienti.csv, read "not in", then
    # tried the name alone outside the archive and invented the answer.
    near = ([n for n in held if n.rsplit("/", 1)[-1] == parts[-1]]
            or difflib.get_close_matches(clean(name), held, n=3))
    raise ReaderError(f"{clean(name)} is not in {path.name}"
                      + (f"; it has {', '.join(near)}" if near else ""))


def read(path: Path, ctx) -> Document:
    if single(path):
        doc = open_document(take(path, path.stem, ctx), ctx)
        # Not "text": the whole text of a long compressed log is worth a file
        # other tools can grep (file_read writes it only for other kinds).
        doc.kind = "compressed"
        return doc
    kind, held = files(path, ctx)
    rows = [f"{name} ({bytes_label(size)})" for name, size in held.items()]
    return Document(kind="archive", sections=[Section(load=lambda: list(enumerate(rows, 1)))],
                    summary=f"{kind} archive, {count(len(held), 'file')}, "
                            f"{bytes_label(sum(held.values()))} unpacked",
                    inside=next(iter(held), ""))
