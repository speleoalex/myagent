#!/usr/bin/env python3
"""read: any file as text, through the reader of its format.

The readers (server/readers and ~/myagent/readers, see readerkit.py) turn a
file into numbered blocks grouped in sections; everything the model sees
around them is written HERE, the same way for every format: the header, the
cut at a block boundary, the calls that read the rest. A reader therefore
cannot forget paging, which is what happened to a hand-written Excel reader
that showed 117 rows of 675 and nothing to read the others with.

The size of a result is the room the model has (MYAGENT_RESULT_CHARS, set by
the server from the free context window), not a fixed cap: a small model
rarely makes the follow-up call (measured: it invents the rest instead), so
what fits must come in the first answer.

Input on stdin: {"path": ..., "more": ...}. ``more`` is lenient on purpose: a
model with no previous result to copy writes "page 2" for the second sheet.
"""
import json
import os
import re
import sys
import unicodedata
from pathlib import Path


def _readers_dir() -> Path:
    # The app dir, not this file's place: an edited copy of this tool lives
    # in the user layer, outside the app tree.
    app = os.environ.get("MYAGENT_APP_DIR")
    if app and (Path(app) / "readers" / "readerkit.py").is_file():
        return Path(app) / "readers"
    return Path(__file__).resolve().parents[3] / "readers"


sys.path.insert(0, str(_readers_dir()))
import readerkit  # noqa: E402

DEFAULT_BUDGET = 18000
MIN_BUDGET = 4000
MAX_BUDGET = 180000
# Room kept for the header and the closing lines.
FRAME = 1200
SECTION_WORDS = ("sheet", "page", "slide", "tab", "section", "part", "foglio",
                 "fogli", "pagina", "pagine", "sezione", "p")
BLOCK_WORDS = ("row", "line", "paragraph", "riga", "righe", "linea", "linee",
               "paragrafo", "r", "l")
CHAR_WORDS = ("char", "character", "offset", "carattere", "caratteri")
VIEW_ALIASES = {"image": "images", "picture": "images", "pictures": "images",
                "immagini": "images", "immagine": "images", "foto": "images",
                "frame": "frames", "fotogrammi": "frames", "fotogramma": "frames"}
FIND_WORDS = ("find", "search", "grep", "cerca", "trova")
RANGE = r"(\d+)(?:\s*(?:-|–|\.\.|to|a)\s*(\d+))?"
MAX_LISTED = 30
# How many sampled sections get their own MORE line.
MAX_SAMPLED_CALLS = 3


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    sys.exit(1)


def _words(words) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


class Request:
    """Where a part starts and, when asked, where it stops."""

    def __init__(self, section=0, block=None, char=0, section_end=None, block_end=None):
        self.section, self.block, self.char = section, block, char
        self.section_end, self.block_end = section_end, block_end

    @property
    def overview(self) -> bool:
        """No row asked: the file or a section as a whole, which may come as
        a sample. A row asked is paging, and pages."""
        return self.block is None and not self.char


def alone(doc, index: int) -> int | None:
    """Where a part asked by section stops: at the section when its blocks
    are alike (sheet "Dati" is that sheet, not the three after it, which
    cost a small model forty seconds), else nowhere (page 12 reads on)."""
    return index if doc.sections[index].sample else None


def valid_values(doc) -> str:
    parts = []
    if doc.unit and len(doc.sections) > 1:
        titled = " or a name" if any(s.title for s in doc.sections) else ""
        parts.append(f"{doc.unit} 1-{len(doc.sections)}{titled}")
    parts.append(f"{doc.block} N")
    parts.append("the words to find")
    parts += list(doc.views)
    return ", ".join(parts)


def parse_more(doc, more: str) -> Request | None:
    """``more`` as a Request, None when it names no part (then it is the
    words to find); raises ValueError for a part that does not exist."""
    text = " ".join(more.replace("=", " ").replace(":", " ").strip("\"' ").split())
    low = text.lower()
    if not low:
        return Request()
    for i, section in enumerate(doc.sections):
        if section.title and section.title.lower() == low:
            return Request(section=i, section_end=alone(doc, i))
    req = Request()
    m = re.search(rf"(?:^|\s)(?:{_words(CHAR_WORDS)})s?\s*(\d+)$", low)
    if m:
        req.char = int(m.group(1))
        text, low = text[:m.start()].strip(), low[:m.start()].strip()
    m = re.search(rf"(?:^|\s)(?:{_words(BLOCK_WORDS)})s?\s*{RANGE}$", low)
    if m:
        req.block = int(m.group(1))
        req.block_end = int(m.group(2)) if m.group(2) else None
        text, low = text[:m.start()].strip(), low[:m.start()].strip()
    if not low:
        return req
    m = re.fullmatch(rf"(?:({_words(SECTION_WORDS)})s?\s*)?#?{RANGE}", low)
    if m and (doc.unit or m.group(1)) and len(doc.sections) > 1 or m and m.group(1):
        first = int(m.group(2))
        last = int(m.group(3)) if m.group(3) else None
        if not 1 <= first <= len(doc.sections):
            raise ValueError(f"{doc.unit or 'part'} {first} does not exist")
        req.section = first - 1
        req.section_end = (min(last, len(doc.sections)) - 1 if last
                           else alone(doc, first - 1) if req.block is None else None)
        return req
    if m and req.block is None:
        # A bare number in a file of one section: a line, a row.
        req.block = int(m.group(2))
        req.block_end = int(m.group(3)) if m.group(3) else None
        return req
    name = re.sub(rf"^(?:{_words(SECTION_WORDS)})s?\s+", "", low)
    exact = [i for i, s in enumerate(doc.sections) if s.title and s.title.lower() == name]
    near = [i for i, s in enumerate(doc.sections) if s.title and name in s.title.lower()]
    found = exact or (near if len(near) == 1 else [])
    if not found:
        return None
    req.section = found[0]
    if req.block is None:
        req.section_end = alone(doc, found[0])
    return req


def start_index(blocks, number: int) -> int | None:
    for i, (n, _) in enumerate(blocks):
        if n is not None and n >= number:
            return i
    return None


def label(doc, index: int, with_size: bool = True) -> str:
    section = doc.sections[index]
    text = f"{doc.unit} {index + 1}"
    if section.title:
        text += f" \"{section.title}\""
    if with_size and section.size:
        text += f" ({section.size})"
    return text


def locator(doc, index: int, number: int | None, char: int = 0) -> str:
    parts = []
    if doc.unit and len(doc.sections) > 1:
        parts.append(f"{doc.unit} {index + 1}")
    if number is not None:
        parts.append(f"{doc.block} {number}")
    if char:
        parts.append(f"char {char}")
    return " ".join(parts)


def call(path_arg: str, more: str) -> str:
    return (f"read(path={json.dumps(path_arg, ensure_ascii=False)}, "
            f"more={json.dumps(more, ensure_ascii=False)})")


class Part:
    """What render() showed: ``first``/``last`` are (section, block number),
    ``chars`` the (from, to, of) characters when one block was cut,
    ``next_more`` the value that reads on (None at the end of the file or of
    the asked range), ``whole`` the sections shown from start to end,
    ``sampled`` the ones shown as a sample: {section: (first, last block
    left out)}."""

    def __init__(self):
        self.body, self.first, self.last, self.next_more = "", None, None, None
        self.chars, self.whole, self.sampled = None, [], {}


def render(doc, req: Request, budget: int, search: str = "") -> Part:
    room = max(budget - FRAME, MIN_BUDGET // 2)
    part = Part()
    out, used = [], 0
    first = last = next_more = None
    whole = part.whole
    stop = (req.section if req.block_end is not None else req.section_end
            if req.section_end is not None else len(doc.sections) - 1)
    s, begin = req.section, 0
    if req.block is not None:
        begin = start_index(doc.sections[s].blocks(), req.block)
        if begin is None:
            numbers = [n for n, _ in doc.sections[s].blocks() if n is not None]
            where = f" in {label(doc, s, False)}" if doc.unit else ""
            raise ValueError(f"{doc.block} {req.block} does not exist{where}" + (
                f": {doc.block}s {numbers[0]}-{numbers[-1]}" if numbers else ", it is empty"))
    while s <= stop and next_more is None:
        section = doc.sections[s]
        blocks = section.blocks()
        i = begin
        lead = [section.heading] if section.heading else []
        if section.header_blocks and i >= section.header_blocks:
            # Row 138 means nothing without the line saying which column is
            # the phone: the column titles come back above a part that
            # starts inside a sheet.
            lead += [text for _, text in blocks[:section.header_blocks]]
        lead_cost = sum(len(x) + 1 for x in lead)
        opening = len(blocks[i][1]) + 1 if i < len(blocks) else 0
        if out and used + lead_cost + opening > room:
            next_more = locator(doc, s, blocks[i][0] if i else None)
            break
        out += lead
        used += lead_cost
        # A section of alike blocks that does not fit is shown as a sample,
        # and the sections after it still get their turn: filling the room
        # with the first thousand rows of a list hid the other sheets and
        # cost a small model a minute to read rows it had no use for.
        # The last block comes too: where a sheet keeps its totals.
        sample = None
        if (req.overview and 0 < section.sample < len(blocks) - 1
                and used + sum(len(text) + 1 for _, text in blocks) > room):
            sample = section.sample
        while i < len(blocks):
            number, text = blocks[i]
            if req.block_end is not None and number is not None and number > req.block_end:
                break
            if sample is not None and i == sample:
                left = [n for n, _ in blocks[i:-1] if n is not None]
                if left:
                    part.sampled[s] = (left[0], left[-1])
                    # Where the model looks, and as a call to copy: the
                    # 4B paged on with MORE and never used a FIND line in
                    # the tail (measured on the Orin, 2026-12-22).
                    out.append(f"NOT shown: {doc.block}s {left[0]}-{left[-1]}. "
                               f"Search them: {search}")
                    used += len(out[-1]) + 1
                i = len(blocks) - 1
                continue
            skip = req.char if (req.char and i == begin and s == req.section) else 0
            size = len(text)
            text = text[skip:]
            if skip:
                part.chars = (skip, size, size)
            if used + len(text) + 1 > room:
                if first is None:
                    # One block larger than the whole room: cut inside it.
                    keep = max(room - used, 200)
                    out.append(text[:keep])
                    first = last = (s, number)
                    part.chars = (skip, skip + keep, size)
                    next_more = locator(doc, s, number, skip + keep)
                else:
                    later = [n for n, _ in blocks[i:] if n is not None]
                    next_more = (locator(doc, s, later[0]) if later
                                 else locator(doc, s + 1, None) if s < stop else None)
                break
            out.append(text)
            used += len(text) + 1
            if number is not None:
                first = first or (s, number)
                last = (s, number)
            i += 1
        else:
            if begin == 0 and req.block_end is None and not req.char and s not in part.sampled:
                whole.append(s)
        out.append("")
        used += 1
        s, begin = s + 1, 0
    part.body, part.first, part.last, part.next_more = "\n".join(out).rstrip(), first, last, next_more
    return part


def shown_text(doc, part: Part) -> str:
    """What the part covers, or "" when it is the whole file."""
    first, last, whole = part.first, part.last, part.whole
    if len(whole) == len(doc.sections):
        return ""
    if first is None:
        return "Shown: nothing."
    if part.sampled:
        return sampled_text(doc, part)
    if part.chars and first == last:
        start, end, size = part.chars
        where = f"{label(doc, first[0], False)}, " if doc.unit and len(doc.sections) > 1 else ""
        return (f"Shown: {where}{doc.block} {first[1]}, characters {start + 1}-{end} "
                f"of {size}.")
    if not doc.unit or len(doc.sections) == 1:
        return f"Shown: {doc.block}s {first[1]}-{last[1]}."
    if first[0] == last[0]:
        rows = "" if first[0] in whole else f", {doc.block}s {first[1]}-{last[1]}"
        return f"Shown: {label(doc, first[0])}{rows}."
    start = label(doc, first[0], False)
    if first[0] not in whole:
        start += f" from {doc.block} {first[1]}"
    end = label(doc, last[0], last[0] not in whole)
    if last[0] not in whole:
        end += f" up to {doc.block} {last[1]}"
    return f"Shown: {start} to {end}."


def sampled_text(doc, part: Part) -> str:
    """The Shown line of a part with sections shown as a sample."""
    first, last = part.first[0], part.last[0]
    if len(doc.sections) == 1:
        (start, end), = part.sampled.values()
        return f"Shown: all {doc.block}s but {start}-{end}."
    span = f"{doc.unit}s {first + 1}-{last + 1}" if last > first else label(doc, first, False)
    gaps = [f"{doc.block}s {start}-{end}" + (f" of {label(doc, s, False)}" if last > first else "")
            for s, (start, end) in part.sampled.items()]
    text = f"Shown: {span}, not {', '.join(gaps)}"
    if part.next_more and last not in part.sampled and last not in part.whole:
        text += f"; {label(doc, last, False)} only up to {doc.block} {part.last[1]}"
    return text + "."


def fold(text: str) -> str:
    """Text as it is compared in a search: no case, no accents."""
    plain = unicodedata.normalize("NFKD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).casefold()


def find(doc, name: str, query: str, budget: int, fallback: bool = False) -> str:
    """The blocks of the whole document that contain the words of ``query``.

    A block scores one for each word it contains and the best score wins, so
    "riga 1100" still finds the row of 1100 when no row says "riga": a small
    model writes the question, not the keyword. ``fallback``: ``more`` named
    no part and is searched for, so a miss also says what ``more`` takes."""
    words = list(dict.fromkeys(re.findall(r"\w+", fold(query))))
    # "n = 1100": a lone letter is in every row and says nothing.
    words = [w for w in words if len(w) > 1 or w.isdigit()] or words
    if not words or fold(query).strip("<> ") in ("words", "word", "text", "parole"):
        if fallback:
            raise ValueError(f"more=\"{query}\" not understood")
        raise ValueError("find needs the words to look for, as in more=\"find Rossi\"")
    hits, best = [], 0
    for s, section in enumerate(doc.sections):
        for i, (number, text) in enumerate(section.blocks()):
            if number is None:
                continue
            # Not the row's own number: "1100" is not found in row 1100.
            low = fold(text.removeprefix(f"{number}: "))
            score = sum(1 for w in words if w in low)
            if score > best:
                hits, best = [], score
            if score and score == best:
                hits.append((s, i, number, text))
    plural = f"{doc.block}s" if len(hits) != 1 else doc.block
    if not hits:
        valid = f" Other values of more: {valid_values(doc)}." if fallback else ""
        return f"{name} — no {doc.block} contains \"{query}\".{valid}"
    head = (f"{len(hits)} {plural} contain{'s' if len(hits) == 1 else ''} \"{query}\""
            if best == len(words) else
            f"no {doc.block} contains all of \"{query}\"; {len(hits)} {plural} "
            f"contain{'s' if len(hits) == 1 else ''} {best} of its {len(words)} words")
    room = max(budget - FRAME, MIN_BUDGET // 2)
    out, used, shown, current = [], 0, 0, None
    for s, i, number, text in hits:
        section = doc.sections[s]
        lead = []
        if s != current:
            lead = [""] + ([section.heading] if section.heading else [])
            lead += [t for _, t in section.blocks()[:section.header_blocks]
                     if i >= section.header_blocks]
        # A sheet's rows carry their number, the lines of a text do not.
        line = text if text.startswith(f"{number}: ") else f"{number}: {text}"
        cost = sum(len(x) + 1 for x in lead) + len(line) + 1
        if shown and used + cost > room:
            break
        out += lead + [line]
        used, shown, current = used + cost, shown + 1, s
    if shown < len(hits):
        head += f", the first {shown} shown: add a word to get fewer"
    return f"{name} — {head}.\n" + "\n".join(out)


def main() -> None:
    try:
        args = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        fail("invalid JSON input")
    path_arg = str(args.get("path") or "").strip()
    if not path_arg:
        fail("missing path")
    more = str(args.get("more") or "").strip()
    try:
        path = Path(path_arg).expanduser()
    except RuntimeError:
        path = Path(path_arg)
    if not path.exists():
        fail(f"{path_arg} not found")
    if path.is_dir():
        fail(f"{path_arg} is a folder, not a file: list it with list_dir")
    try:
        budget = int(os.environ.get("MYAGENT_RESULT_CHARS") or DEFAULT_BUDGET)
    except ValueError:
        budget = DEFAULT_BUDGET
    budget = min(MAX_BUDGET, max(MIN_BUDGET, budget))

    ctx = readerkit.context_from_env()
    try:
        doc = readerkit.open_document(path, ctx)
    except readerkit.ReaderError as e:
        print(f"NOT readable: {e}")
        return

    word = more.split()[0].lower() if more else ""
    view = VIEW_ALIASES.get(word, word)
    if view in doc.views:
        reply = doc.views[view].run(ctx, more[len(word):].strip())
        text, next_more = reply if isinstance(reply, tuple) else (reply, None)
        print(text)
        if next_more:
            print(f"\nMORE: {call(path_arg, next_more)}")
        return

    try:
        if word in FIND_WORDS:
            print(find(doc, path.name, more[len(word):].strip(" :=\"'"), budget))
            return
        req = parse_more(doc, more)
        if req is None:
            print(find(doc, path.name, more, budget, fallback=True))
            return
        search = call(path_arg, "<words>")
        part = render(doc, req, budget, search)
    except ValueError as e:
        fail(f"{e}. Valid for {path.name}: {valid_values(doc)}.")

    header = f"{path.name} — {doc.summary}"
    if doc.unit and len(doc.sections) == 1 and doc.sections[0].title:
        section = doc.sections[0]
        header += f" \"{section.title}\"" + (f" ({section.size})" if section.size else "")
    shown = shown_text(doc, part)
    out = [header + ".", *([shown] if shown else []), *doc.notes, ""]
    out.append(part.body if part.body.strip() else "(no text)")
    tail = [f"MORE: {call(path_arg, locator(doc, s, start))}"
            for s, (start, _) in list(part.sampled.items())[:MAX_SAMPLED_CALLS]]
    if part.next_more:
        tail.append(f"MORE: {call(path_arg, part.next_more)}")
    if shown:
        if not part.sampled:
            tail.append(f"FIND: {search} = the {doc.block}s of the whole file that contain the words")
        # Named once, by the call that says what the file is; a text file
        # is its own whole text.
        if (not more and doc.kind != "text"
                and not any(section.slow for section in doc.sections)):
            saved = ctx.text_file(path, doc.text)
            if saved:
                tail.append(f"WHOLE TEXT: {saved} = a file for other tools")
    span = range(part.first[0], part.last[0] + 1) if part.first else ()
    others = [i for i, s in enumerate(doc.sections)
              if s.title and i not in part.whole and i not in span]
    if others and len(doc.sections) > 1:
        listed = ", ".join(f"{i + 1} \"{doc.sections[i].title}\"" +
                           (f" ({doc.sections[i].size})" if doc.sections[i].size else "")
                           for i in others[:MAX_LISTED])
        extra = f", and {len(others) - MAX_LISTED} more" if len(others) > MAX_LISTED else ""
        tail.append(f"OTHER {doc.unit.upper()}S: {listed}{extra}")
    for name, view in doc.views.items():
        tail.append(f"ALSO: {call(path_arg, name)} = {view.description}")
    if tail:
        out += [""] + tail
    print("\n".join(out))


if __name__ == "__main__":
    main()
