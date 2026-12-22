---
description: Teach the file_read tool a new file format, or change how it reads one: write a reader.
tools: file_read, file_write, shell_exec
agent: myagent-manager
argument-hint: [the file format, and a file of it]
---

# Instructions for writing a reader
A reader is a folder `{readers_dir}/<name>/` with two files: `reader.json` and `reader.py`. The next call of `file_read` uses it: no restart. A name or an extension that a built-in reader has is taken over.

1) Read the closest example with `file_read`:
   - `{app_readers_dir}/image/reader.py`: the file is one text.
   - `{app_readers_dir}/pptx/reader.py`: one section per slide.
   - `{app_readers_dir}/pdf/reader.py`: pages, OCR, a view.
   The helpers they import are in `{app_readers_dir}/readerkit.py`.
2) Check that each program it will run is installed: `shell_exec` `which <program>`. Missing: tell the user which package installs it.
3) `file_write` `{readers_dir}/<name>/reader.json`:
   {"name": "<Format>", "description": "<what it reads, one line>", "extensions": [".ext"], "programs": ["<programs it runs>"]}
4) `file_write` `{readers_dir}/<name>/reader.py`, Python standard library only:
```python
from pathlib import Path
from readerkit import Document, ReaderError, Section, have, lines, run_cmd

def read(path: Path, ctx) -> Document:
    if not have("prog"):
        raise ReaderError("prog is not installed")
    rc, out, err = run_cmd(["prog", str(path)], timeout=120)
    if rc != 0:
        raise ReaderError(err.decode(errors="replace").strip()[-200:])
    text = out.decode(errors="replace")
    return Document(kind="<format>", sections=[Section(load=lambda: lines(text))],
                    summary="<format>, " + str(len(text.splitlines())) + " lines")
```
   - Slow work (OCR, transcription): `text = ctx.cached(path, "<kind>", compute)`, compute() returns a str. It runs once per version of the file.
   - Pages, sheets, slides: one `Section(title="3", heading="## Page 3", load=...)` each, and `Document(unit="page", ...)`.
5) Test: `file_read` a real file of that format. A result with "ERROR" or "Traceback": fix reader.py, `file_read` again.
6) Say the reader works only after a `file_read` in this turn returned the file's text.
