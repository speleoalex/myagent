"""A text file, line by line, as it is: what file_edit needs to match."""
from pathlib import Path

from readerkit import count, Document, ReaderError, Section, lines

# Read at most this much: a 2 GB log is not read whole to show its first page.
MAX_BYTES = 50_000_000
# A table in text: its first line names the columns, and a long one is shown
# as that line and a sample of rows, like a sheet (the read tool's overview).
TABLES = {".csv", ".tsv"}
SAMPLE_ROWS = 20


def read(path: Path, ctx) -> Document:
    try:
        with path.open("rb") as fh:
            data = fh.read(MAX_BYTES + 1)
    except OSError as e:
        raise ReaderError(f"cannot open {path.name} ({e.strerror or e})") from e
    if b"\0" in data[:8192]:
        raise ReaderError(f"{path.name} is binary, not text")
    notes = []
    if len(data) > MAX_BYTES:
        data = data[:MAX_BYTES]
        notes.append(f"Only the first {MAX_BYTES // 1_000_000} MB of the file are read.")
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    if text.endswith("\n"):
        text = text[:-1]
    numbered = lines(text)
    table = path.suffix.lower() in TABLES
    section = Section(load=lambda: numbered, header_blocks=1 if table else 0,
                      sample=1 + SAMPLE_ROWS if table else 0)
    return Document(kind="text", sections=[section],
                    summary=f"text, {count(len(numbered), 'line')}", notes=notes)
