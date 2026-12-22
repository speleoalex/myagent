# Reading files: the `read` tool and its readers

One tool reads every file an agent meets: `read(path, more?)`. It returns the
file as text, a part at a time, and ends with the calls that return the rest.
What a format becomes is decided by a **reader**, a small folder with the code
for that format. MyAgent ships readers for the common formats; a new one is a
folder you add, that MyAgent Manager writes for you, or that an
[add-on](ADDONS.md) installs.

## What an agent sees

```text
casi.xlsx — spreadsheet, 4 sheets.
Shown: sheets 1-4, not rows 22-1200 of sheet 4 "Lungo".

## Sheet: Dati
1: Report vendite dicembre
2: Data | Ora | Importo | Note
3: 2026-12-08 | 14:30 | 1234.5 | da creare [yellow]
...
## Sheet: Lungo
1: n | testo
2: 1 | voce numero 1
...
21: 20 | voce numero 20
NOT shown: rows 22-1200. Search them: read(path="casi.xlsx", more="<words>")
1201: TOTALE | 7236.50

MORE: read(path="casi.xlsx", more="sheet 4 row 22")
WHOLE TEXT: /home/me/myagent/workspace/.read/casi-3f2a9c01d4.txt = a file for other tools
```

- The first line names the file and what it is; `Shown:` says which part
  follows when it is not the whole file; notes from the reader come next
  (`Transcript:`, `No text found in the picture.`).
- The part is sized to the room the model's context has left
  (`MYAGENT_RESULT_CHARS`, half the free room; 18,000 characters when the
  window is unknown), so a 4B model on 16k and a large one on 200k both get
  as much as they can use, and neither a cut it cannot see. A file that fits
  comes whole, with nothing else.
- A file that does not fit comes as an overview: a section of alike blocks
  (the rows of a sheet, of a CSV) shows its column titles, its first twenty
  rows and its last one (where the totals usually are), and the sections
  after it are still shown. A sheet asked by name is shown the same way, and
  alone. Prose (a PDF, a Word file) is shown as far as it fits, and a page
  asked by number reads on into the next ones. A row asked (`row 200`) pages
  through the rest.
- Words in `more` that name no part are searched for in the whole file
  (`more="Rossi Marta"`, or `find Rossi Marta`): the blocks that contain them
  come back, each under its sheet or page and the column titles, so row 1100
  of a list is reached by what it says, not by paging to it. Case and accents
  do not count; when no block has all the words, the ones with the most come
  back, said as such, and a search that finds nothing lists what `more`
  takes. The search is offered where the rows are left out (`NOT shown:` in
  the body) and, for a file paged through, by a `FIND:` line at the end.
- `MORE:` is the exact next call. `OTHER SHEETS:` (pages, slides…) lists the
  parts not shown, `ALSO:` the views the file offers besides its text.
- `WHOLE TEXT:` is the whole text as a file in the workspace (`.read/`, kept
  seven days), for the tools that work on files: a script that sums a column,
  `grep`. Named only by the first call, and not for a file that is text
  already or whose pages need OCR (written once per version of the file).
- `more` is one free-text parameter, read leniently: `sheet 2`, `sheet Costi`,
  `page 12-14`, `row 200`, `line 1500`, `char 30000`, `frames 1:20`, the
  words to find, in English or Italian. One parameter because a small model fills one field
  reliably and a dozen optional ones badly; a large one loses nothing, since
  every value it may want is spelled out in the result it just read.
- A file no reader knows is `NOT readable: no reader for .dat (binary, 2.9
  KB)`, a successful call with the reason, not an error to retry.

## The readers shipped with MyAgent

| Reader | Extensions | What comes out | Needs |
|---|---|---|---|
| Text | `.txt .md .csv .json .py` … and anything that decodes as text | the file, line by line | nothing |
| PDF | `.pdf` | page by page; a page with no text layer is OCR'd; view `images` | `poppler-utils`; `tesseract` for scans |
| Word document | `.docx .docm`, and `.doc .odt .rtf` converted | paragraphs, headings, tables as rows; view `images` | `libreoffice` for the converted ones |
| Spreadsheet | `.xlsx .xlsm`, and `.xls .ods .fods` converted | sheet by sheet, `N: a \| b \| c` one row a line, dates and percentages as Excel shows them, colored cells marked `[yellow]`, a colored row `[yellow row]`, hidden sheets marked | `libreoffice` for the converted ones |
| Presentation | `.pptx .pptm`, and `.ppt .odp` converted | slide by slide; view `images` | `libreoffice` for the converted ones |
| Web page | `.html .htm .xhtml .mht` | Markdown | `pandoc` (else plain text) |
| Image | `.png .jpg .webp .tif` … | its size and the text in it (OCR) | `tesseract`, `identify` |
| Audio | `.mp3 .ogg .wav .m4a` …, and the sound of `.mp4 .mkv .webm` … | the speech, one segment a line | `faster-whisper`, `ffmpeg` |

The [video reader add-on](../contrib/video-reader/README.md) adds what is
written on screen and the `frames` view to videos.

The slow results (an OCR, a transcription, a conversion) are cached per
version of the file, so paging through a scanned PDF or a long recording does
the work once. **Tools → Readers** lists the readers, which extensions each
one reads and which ones another reader took.

## Where readers live

Two layers, read at every call, with no install step and no restart:

| Layer | Folder |
|---|---|
| shipped | `server/readers/` of the installed code |
| yours | `~/myagent/readers/` (`MYAGENT_READERS`) |

Yours wins: a folder named like a shipped reader replaces it, and an extension
yours claims is read by yours. Delete yours (Tools → Readers) and the shipped
one reads those files again.

The same readers serve two other paths, so a change to one shows there too:
the [offline library](../library/README.md) indexes `.docx`, `.xlsx` and
`.pptx` through them, and the voice transcription of the chat, of Telegram and
of the satellites runs the `audio` reader's `transcribe` function in a worker
process of its own.

## Writing a reader

```text
~/myagent/readers/epub/
├── reader.json
└── reader.py
```

```json
{
  "name": "EPUB book",
  "description": "An EPUB book, chapter by chapter.",
  "extensions": [".epub"],
  "programs": ["pandoc"]
}
```

`reader.py` defines `read(path, ctx)` and returns a `Document`. It imports
what it needs from `readerkit` (`server/readers/readerkit.py`, standard
library only):

```python
from pathlib import Path
from readerkit import Document, ReaderError, Section, have, lines, run_cmd

def read(path: Path, ctx) -> Document:
    if not have("pandoc"):
        raise ReaderError("pandoc is not installed")
    rc, out, err = run_cmd(["pandoc", "-t", "gfm", "--wrap=none", str(path)], timeout=120)
    if rc != 0:
        raise ReaderError(err.decode(errors="replace").strip()[-200:])
    text = out.decode(errors="replace")
    return Document(kind="book", sections=[Section(load=lambda: lines(text))],
                    summary=f"book, {len(text.splitlines())} lines")
```

| Piece | What it is |
|---|---|
| `Document(kind, sections, unit="", block="line", summary, notes, views)` | the file. `summary` goes on the first line, `notes` under it. `unit` names a section (`"page"`, `"sheet"`) and `block` a numbered block inside one (`"row"`): the locators of `more` and of `MORE:` are built from these two words, so every format pages the same way |
| `Section(title, heading, size, load, header_blocks, sample, slow)` | a page, a sheet, a slide; a file that is one text is one untitled section. `load()` returns the numbered blocks `[(n, text)]` and runs only when the section is shown: page 120's OCR is not done to read page 1. `header_blocks` are repeated above a part that starts mid-section (the column titles of a sheet). `sample` = how many leading blocks say what the section holds when its blocks are alike: a section too long for the result is shown up to there and its last block (0 = prose, shown as far as it fits). `slow` = loading it costs minutes (an OCR), so the whole text is not written out just to name it |
| `View(description, run)` | something offered besides the text, named in `ALSO:`. `run(ctx, rest)` returns the result, or `(text, more)` when there is a next part |
| `ctx.cached(path, kind, compute)` | `compute()` once per version of the file, its string kept in `$MYAGENT_STATE_DIR/cache` |
| `ctx.scratch(path, kind)` | an empty folder for what the reader extracts |
| `ctx.deliver(file, title)` / `show_images(ctx, files, title)` | show files to the user in the chat ([resources](TOOLS.md#returning-files-to-the-user-resources)) |
| `convert(path, ctx, "docx")` | an old or OpenDocument format turned into the OOXML one by LibreOffice (cached), to hand to another reader |
| `ReaderError("why")` | the file cannot be read; the agent gets the reason |

The shipped readers are the examples: `image/` is one text, `pptx/` one
section per slide, `pdf/` pages with lazy OCR and a view, `sheet/` header rows.

A reader runs with the app's virtualenv Python. A `requirements.txt` in its
folder is installed into that virtualenv when an add-on brings it; one you
write by hand needs `server/.venv/bin/pip install` yourself.

Test it the way the agent calls it:

```bash
cd ~/myagent/workspace
echo '{"path": "book.epub"}' | ~/myagent/bin/server/.venv/bin/python \
    ~/myagent/bin/server/tools/file_management/read/read.py
```

(`server/` of the checkout for `install.sh --dev`.) Add `"more": "..."` to try
a part or a view.

### Asking MyAgent Manager

`/myagent-readers <format> <a file of it>` in the chat, or the request in your
own words: the manager reads the closest shipped reader, writes the two files
into `~/myagent/readers/<name>/`, and calls `read` on the file until the text
comes out. It says the reader works only after a `read` in that turn returned
the file's text.

## Trust

A reader is code that runs at every `read` of a file it claims, as the user
the server runs as, inside the calling agent's [sandbox](SECURITY.md#sandboxed-agents)
when it has one (where `~/myagent/readers` is read-only). Treat a reader like
a tool: keep only the ones you wrote or trust, as with any add-on.
