"""Private data out of a model payload, and back into the model's answer.

Pure functions, no I/O: app.engine.privacy decides WHEN to mask and gathers
WHAT to look for (secrets, the dictionary, the address book); this module finds
it and swaps it. The one exception is a picture: the object handed in for it
(app.engine.picture_privacy.Prepared) paints the pixels itself, with the
placeholder this module's Masker hands out, so the code that reads a picture
stays out of the code that walks a payload.

Four sources, in order of precedence (a text two of them claim goes to the
first, and between equals to the longer match; a span already taken is not
scanned again, so a mail holding a dictionary name is one EMAIL):

  0  secrets the system holds, matched exactly; credentials inside a URL and
     a password after its label (app.engine.pii_formats)
  1  formats with a check digit (IBAN, codice fiscale, partita IVA, card) or a
     strict shape (mail, phone, GPS pair)
  2  the user's dictionary: whole words, case and accents ignored; a NAME of
     several words also word by word, then only with a capital initial; a
     PHONE by its digits, whatever the separators
  3  what a detector found in this payload (app.engine.pii_detect), matched
     like the dictionary: found once, masked everywhere

Every distinct WRITTEN form gets its own placeholder, numbered in order of
first appearance across the whole payload. Forms and not entries, so a value
comes back exactly as it was written (a path holding ``alessandro`` must not
come back as ``Alessandro``). Numbers already written in the payload (a
placeholder a model invented in an earlier turn) are never handed out: the
two would be the same token and the wrong value would come back.
"""
from __future__ import annotations

import copy
import json
import re
import unicodedata

from . import pii_formats
from .reasoning import DELTA_FIELDS

#: Kinds a dictionary entry may have. A closed list: the UI offers it, and a
#: placeholder name must be a word the model reads as a category.
DICTIONARY_KINDS = ("NAME", "ADDRESS", "ORG", "PLACE", "ID", "PHONE", "OTHER")
_FORMAT_KINDS = ("SECRET", "EMAIL", "IBAN", "TAXCODE", "VAT", "CARD", "GPS")
_KINDS = "|".join(DICTIONARY_KINDS + _FORMAT_KINDS)

#: Where a placeholder came from, by rank: what the Try box shows.
SOURCES = ("secret", "format", "dictionary", "detector")
DETECTED = 3

#: A secret shorter than this is common text, not a credential.
MIN_SECRET = 8

#: The line added to the system prompt of a masked payload, and only there.
NOTE = "Text like [NAME_1] stands for private data. Copy it unchanged."

#: What the model reads in place of a picture whose text could not be read
#: (app.engine.picture_privacy): the user asked for masking, and a picture
#: nobody could cover is the one that must not leave. Outcome first, as every
#: result a model reads.
NOT_SHOWN = "Image NOT shown: it could not be masked."

#: A placeholder as models write it back: bracketed in any case, or bare in
#: upper case (a bare lower-case ``name_1`` is too often a variable).
PLACEHOLDER = re.compile(
    rf"(?i:\[({_KINDS})_(\d+)\])|(?<![A-Za-z0-9_])({_KINDS})_(\d+)(?![A-Za-z0-9_])")


def has_placeholder(text: str) -> bool:
    return bool(PLACEHOLDER.search(text or ""))


# --------------------------------------------------------------- dictionary

def fold(text: str) -> tuple[str, list[int]]:
    """``text`` lower-cased and without accents, and for every folded
    character the index of the original one it came from."""
    out: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        base = "".join(c for c in unicodedata.normalize("NFD", ch)
                       if not unicodedata.combining(c)).lower()
        for c in base:
            out.append(c)
            index.append(i)
    return "".join(out), index


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _alternation(keys: list[str]) -> re.Pattern | None:
    """One pattern for many folded entries, longest first (an alternation
    takes the first branch that matches, not the longest). ``-`` and ``_``
    are part of a word: ``assistente-alessandro`` is an identifier, not a
    name inside one."""
    if not keys:
        return None
    branches = [r"\s+".join(re.escape(w) for w in k.split())
                for k in sorted(keys, key=len, reverse=True)]
    return re.compile(r"(?<![\w-])(?:" + "|".join(branches) + r")(?![\w-])")


def phone_digits(text: str) -> str:
    """The digits a phone number is found by. Without the Italian prefix
    (``+39``, ``0039``): a text writes it or not, and the rest must match
    either way. Another country's prefix stays, optional in the text only
    before it (``+44 20...`` and ``0044 20...``)."""
    digits = re.sub(r"\D", "", text)
    head = text.strip()
    if head.startswith("+39"):
        return digits[2:]
    if head.startswith("0039"):
        return digits[4:]
    return digits


def _phone_alternation(numbers: list[str]) -> re.Pattern | None:
    """Every number by its digits, with up to two separators between two of
    them: ``345 67 89 012``, ``(010) 123456`` and ``345.6789012`` are one
    number. Never inside a longer run of digits or letters."""
    if not numbers:
        return None
    branches = [r"[ .\-/()]{0,2}".join(n) for n in sorted(numbers, key=len, reverse=True)]
    return re.compile(r"(?<![\w+])(?:(?:\+|00)\s?(?:39[ .\-]?)?)?(?:"
                      + "|".join(branches) + r")(?!\w)")


def exact_spans(text: str, values) -> list[tuple[int, int, str, int]]:
    """Every occurrence of each ``(value, kind)``, as written, at rank 0."""
    out: list[tuple[int, int, str, int]] = []
    for value, kind in values:
        start = text.find(value)
        while start >= 0:
            out.append((start, start + len(value), kind, 0))
            start = text.find(value, start + len(value))
    return out


class Recognizer:
    """What to look for, compiled once for a set of sources."""

    def __init__(self, secrets: list[str], entries: list[tuple[str, str]],
                 ids: list[str] = (), as_written: bool = False, formats: bool = True,
                 rules: tuple[pii_formats.Rule, ...] = ()):
        # The formats (1) and the passwords under a label (0) are rules of
        # their own: off with the rest when the user unticks them.
        self.formats = formats
        #: The rules the user wrote in the settings (app.engine.privacy), already
        #: compiled: they run with the formats, and are off with them.
        self._rules = tuple(rules)
        # Found as written, with no word boundary. ``ids`` are a plugin's: a
        # handle as it sits inside a session id (``bot_name.surname_gmail.com``
        # carries a mail that is no longer an EMAIL).
        exact = {s: "SECRET" for s in secrets if s and len(s) >= MIN_SECRET}
        for value in ids:
            if value and len(value) >= MIN_SECRET:
                exact.setdefault(value, "ID")
        self.exact = sorted(exact.items(), key=lambda e: len(e[0]), reverse=True)
        whole: dict[str, str] = {}
        words: dict[str, str] = {}
        written: dict[str, str] = {}
        phones: set[str] = set()
        for text, kind in entries:
            if kind == "PHONE":
                digits = phone_digits(text)
                if len(digits) >= 6:
                    phones.add(digits)
                continue
            key = _collapse(fold(text)[0])
            if len(key) < 2:
                continue
            if as_written and " " not in key:
                # A detector's single word, case and accents as it found
                # them: "Stella" may be a name, "stella" is a star, and a
                # "Bianca" found once must not take every "bianca".
                written.setdefault(text.strip(), kind)
                continue
            whole.setdefault(key, kind)
            if kind == "NAME" and " " in key:
                for word in key.split():
                    # Particles (De, Di, La) are words of every sentence.
                    if len(word) >= 3:
                        words.setdefault(word, kind)
        self._whole_kind, self._word_kind, self._written_kind = whole, words, written
        self._whole = _alternation(list(whole))
        self._words = _alternation(list(words))
        self._written = _alternation(list(written))
        self._phones = _phone_alternation(sorted(phones))

    def spans(self, text: str) -> list[tuple[int, int, str, int]]:
        """Every candidate ``(start, end, kind, rank)``; overlaps included,
        ``select`` resolves them."""
        found = pii_formats.spans(text, self._rules) if self.formats else []
        return exact_spans(text, self.exact) + found + self.entry_spans(text)

    def entry_spans(self, text: str, rank: int = 2) -> list[tuple[int, int, str, int]]:
        """The entries' matches alone, at ``rank``: the dictionary's (2), or
        a detector's findings (3, a Recognizer of their own)."""
        out: list[tuple[int, int, str, int]] = []
        if self._phones is not None:
            out += [(m.start(), m.end(), "PHONE", rank) for m in self._phones.finditer(text)]
        if self._written is not None:
            out += [(m.start(), m.end(), self._written_kind[m.group()], rank)
                    for m in self._written.finditer(text)]
        if self._whole is None:
            return out
        folded, index = fold(text)

        def original(m: re.Match) -> tuple[int, int]:
            return index[m.start()], index[m.end() - 1] + 1

        for m in self._whole.finditer(folded):
            start, end = original(m)
            out.append((start, end, self._whole_kind[_collapse(m.group())], rank))
        if self._words is not None:
            for m in self._words.finditer(folded):
                start, end = original(m)
                if text[start].isupper():
                    out.append((start, end, self._word_kind[m.group()], rank))
        return out


def select(spans: list[tuple[int, int, str, int]],
           taken: list[tuple[int, int]]) -> list[tuple[int, int, str, int]]:
    """Non-overlapping spans, by rank, then length, then position. ``taken``
    are spans that must stay as they are (placeholders already written).

    One exception: a span holding a higher-ranked one takes its rank when
    both are of one kind (``0039 345...`` from the dictionary holds the
    mobile number the format found), and a detector's span always takes a
    dictionary's. Else ``Rossi`` in the dictionary would beat ``Mario Rossi``
    found by a detector, and ``Mario`` would leave in clear."""
    def rank(span):
        start, end, kind, r = span
        return min((r2 for s2, e2, k2, r2 in spans
                    if r2 < r and start <= s2 and e2 <= end and e2 - s2 < end - start
                    and (k2 == kind or (r == DETECTED and r2 == 2))), default=r)

    chosen: list[tuple[int, int]] = list(taken)
    out: list[tuple[int, int, str, int]] = []
    for span in sorted(((s, e, k, rank((s, e, k, r))) for s, e, k, r in spans),
                       key=lambda s: (s[3], s[0] - s[1], s[0])):
        start, end = span[0], span[1]
        if end <= start or any(start < e and s < end for s, e in chosen):
            continue
        chosen.append((start, end))
        out.append(span)
    return sorted(out)


# ------------------------------------------------------------------ masking

class Masker:
    """One payload's placeholders: assigned in order of first appearance,
    never a number already written in it. ``detected``: the values a
    detector found in this payload, as (value, kind) pairs."""

    def __init__(self, recognizer: Recognizer, detected=()):
        self.recognizer = recognizer
        self.detected = Recognizer([], list(detected), as_written=True) if detected else None
        self.forward: dict[tuple[str, str], str] = {}
        self.reverse: dict[tuple[str, int], str] = {}
        # The source of each placeholder (SOURCES): the Try box shows it.
        self.sources: dict[str, str] = {}
        self.reserved: set[int] = set()
        # Passwords written under a label somewhere in the payload, masked
        # everywhere like a stored secret: the same value in a later tool
        # call, or under a name that is no label (``local_key``), has none.
        self.passwords: dict[str, str] = {}
        # The values replaced, in order (a dict as an ordered set).
        self.found: dict[str, None] = {}
        self._next = 1

    def scan(self, text: str) -> str:
        """The first pass over the payload: the numbers already written
        (never handed out) and the passwords under a label."""
        for m in PLACEHOLDER.finditer(text or ""):
            self.reserved.add(int(m.group(2) or m.group(4)))
        if self.recognizer.formats:
            self.passwords.update((v, "SECRET") for v in pii_formats.passwords(text or "")
                                  if len(v) >= MIN_SECRET)
        return text

    def tag(self, kind: str, value: str, rank: int = 2) -> str:
        """The placeholder for ``value``, handed out now if it has none. A
        picture (app.engine.picture_privacy) calls it to write the placeholder
        over the pixels, and the value counts as masked like one in the text."""
        key = (kind, value)
        if key not in self.forward:
            while self._next in self.reserved:
                self._next += 1
            n = self._next
            self._next += 1
            self.forward[key] = f"[{kind}_{n}]"
            self.reverse[(kind, n)] = value
            self.sources[self.forward[key]] = SOURCES[rank]
        # Recorded on every occurrence, not only on the first: mask() drops
        # what the tool schemas hold (the whole address book is in there), and
        # a value that reached the model in a message is still masked.
        self.found[value] = None
        return self.forward[key]

    def text(self, text: str) -> str:
        if not text:
            return text
        taken = [m.span() for m in PLACEHOLDER.finditer(text)]
        spans = self.recognizer.spans(text) + exact_spans(text, self.passwords.items())
        if self.detected is not None:
            spans += self.detected.entry_spans(text, DETECTED)
        chosen = select(spans, taken)
        if not chosen:
            return text
        parts, last = [], 0
        for start, end, kind, rank in chosen:
            parts += [text[last:start], self.tag(kind, text[start:end], rank)]
            last = end
        parts.append(text[last:])
        return "".join(parts)


def _each_string(value, fn):
    """``value`` with ``fn`` applied to every string inside it (dict values,
    list items); keys, numbers and the rest as they are."""
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_each_string(v, fn) for v in value]
    if isinstance(value, dict):
        return {k: _each_string(v, fn) for k, v in value.items()}
    return value


def _arguments(arguments, fn):
    """Tool-call arguments as stored: JSON text, sometimes ASCII-escaped
    (``Nicol\\u00f2``), so they are masked DECODED and written back without
    the escapes. What does not decode is masked as text."""
    if isinstance(arguments, dict):
        return _each_string(arguments, fn)
    if not isinstance(arguments, str) or not arguments:
        return arguments
    try:
        decoded = json.loads(arguments)
    except ValueError:
        return fn(arguments)
    if not isinstance(decoded, (dict, list)):
        return fn(arguments)
    return json.dumps(_each_string(decoded, fn), ensure_ascii=False)


def _part(part, fn, pictures=None, tag=None):
    """One item of a multimodal content: a text part masked, a picture
    replaced by the same picture covered (app.engine.picture_privacy hands in
    objects that render themselves), or, when it could not be covered, a line
    saying so. ``pictures`` None: this payload carries no pictures to handle,
    and every part passes as it is."""
    if not isinstance(part, dict):
        return part
    if part.get("type") == "text":
        return {**part, "text": fn(part.get("text") or "")}
    if pictures is None or part.get("type") != "image_url":
        return part
    url = (part.get("image_url") or {}).get("url") or ""
    prepared = pictures.get(url)
    covered = prepared.render(tag) if prepared is not None else None
    if covered is None:
        return {"type": "text", "text": NOT_SHOWN}
    return {**part, "image_url": {**(part.get("image_url") or {}), "url": covered}}


def _message(message: dict, fn, pictures=None, tag=None) -> dict:
    out = dict(message)
    content = out.get("content")
    if isinstance(content, str):
        out["content"] = fn(content)
    elif isinstance(content, list):
        out["content"] = [_part(part, fn, pictures, tag) for part in content]
    if out.get("tool_calls"):
        calls = []
        for call in out["tool_calls"]:
            call = copy.deepcopy(call)
            fn_part = call.get("function") or {}
            if "arguments" in fn_part:
                fn_part["arguments"] = _arguments(fn_part["arguments"], fn)
            calls.append(call)
        out["tool_calls"] = calls
    return out


def _enums(schema, fn):
    """The schema with only its ``enum`` strings passed through ``fn``: the
    address book reaches notify_user's schema that way, while names and
    descriptions are configuration and stay as they are."""
    if isinstance(schema, list):
        return [_enums(v, fn) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k == "enum" and isinstance(v, list):
            out[k] = [fn(x) if isinstance(x, str) else x for x in v]
        else:
            out[k] = _enums(v, fn)
    return out


def _with_note(messages: list[dict]) -> list[dict]:
    """The note at the end of the system prompt, or as one when there is none.
    Added whenever masking is on, found or not: a system prompt that changed
    from one turn to the next would throw away the provider's prompt cache."""
    if messages and messages[0].get("role") == "system" \
            and isinstance(messages[0].get("content"), str):
        first = dict(messages[0])
        first["content"] = f"{first['content'].rstrip()}\n\n{NOTE}"
        return [first, *messages[1:]]
    return [{"role": "system", "content": NOTE}, *messages]


def mask(messages: list[dict], tools: list[dict] | None,
         recognizer: Recognizer, detected=(),
         pictures: dict | None = None,
         extra_texts=()) -> tuple[list[dict], list[dict] | None, "Unmasker"]:
    """``(messages, tools, unmasker)``: copies with the private data replaced,
    and what puts it back into the answer. The inputs are never touched: they
    are the turn's own history and the registry's cached definitions.

    ``pictures``: when the payload holds pictures, ``{url: prepared}``, where
    a ``prepared`` renders itself with the placeholder this payload's Masker
    hands out (``tag``), or None when it could not be written. A URL missing
    from it is a picture that could not be covered: it is replaced by
    :data:`NOT_SHOWN`, not sent. ``extra_texts``: text the payload carries
    without it being in the messages, the words read in a picture.
    """
    masker = Masker(recognizer, detected)
    # Two passes: every number already written anywhere is reserved before
    # the first one is handed out, every password found before the first
    # text is masked.
    for m in messages:
        _message(m, masker.scan)
    # What a picture says is part of the payload too: a placeholder already
    # printed on a screen must not be handed out again, and a password written
    # there under its label is a password here as well.
    for text in extra_texts:
        masker.scan(text)
    _enums(tools or [], masker.scan)
    # The schemas first, so their numbers stay the same from one call to the
    # next (they come first in the prompt: a provider's cache keeps them).
    out_tools = _enums(tools, masker.text) if tools else tools
    # What the schemas hold is not the conversation's: the whole address book
    # sits in notify_user's enum, on every call.
    masker.found.clear()
    out = [_message(m, masker.text, pictures, masker.tag) for m in messages]
    return _with_note(out), out_tools, Unmasker(masker.reverse, masker.found)


# ---------------------------------------------------------------- unmasking

class Unmasker:
    """Puts the values back into a streamed answer.

    A placeholder may arrive cut between two chunks (``[NA`` + ``ME_1]``), so
    each stream (answer, reasoning, the arguments of each tool call) holds
    back a tail that could still become one, and releases it with the next
    chunk or at ``flush``. A placeholder not in the map stays as it is."""

    def __init__(self, reverse: dict[tuple[str, int], str], found=()):
        self.reverse = reverse
        self.found = list(found)
        self.restored: dict[str, None] = {}
        self._forms = {f"[{k}_{n}]" for k, n in reverse} | {f"{k}_{n}" for k, n in reverse}
        self._longest = max((len(f) for f in self._forms), default=0)
        self._held: dict = {}

    def restore(self, text: str, json_escape: bool = False) -> str:
        """``text`` with every known placeholder replaced. In a tool call's
        arguments (``json_escape``) the value is written as JSON string
        content: a secret may hold ``"`` or ``\\``."""
        if not text or not self.reverse:
            return text

        def swap(m: re.Match) -> str:
            kind = (m.group(1) or m.group(3)).upper()
            value = self.reverse.get((kind, int(m.group(2) or m.group(4))))
            if value is None:
                return m.group()
            self.restored[value] = None
            return json.dumps(value, ensure_ascii=False)[1:-1] if json_escape else value

        return PLACEHOLDER.sub(swap, text)

    @property
    def values(self) -> list[str]:
        """The conversation's private values: masked in its messages, or put
        back into the answer. What the chat greys out, and counts."""
        return list(dict.fromkeys([*self.found, *self.restored]))

    def _tail(self, text: str) -> int:
        """How many trailing characters may still become a placeholder."""
        for k in range(min(len(text), self._longest), 0, -1):
            tail = text[-k:]
            # Bracketed in any case; bare only as written, in upper case.
            probe = tail.upper() if tail.startswith("[") else tail
            if any(f != probe and f.startswith(probe) for f in self._forms):
                return k
        return 0

    def _release(self, key, piece: str, json_escape: bool = False) -> str:
        text = self._held.pop(key, "") + piece
        keep = self._tail(text)
        if keep:
            self._held[key] = text[-keep:]
            text = text[:-keep]
        return self.restore(text, json_escape)

    def feed(self, chunk: dict) -> dict:
        """The chunk with the values back in (a copy: chunks may be reused)."""
        try:
            choice = (chunk.get("choices") or [None])[0]
        except (AttributeError, TypeError):
            return chunk
        if not isinstance(choice, dict) or not isinstance(choice.get("delta"), dict):
            return chunk
        delta = dict(choice["delta"])
        for key in ("content", *DELTA_FIELDS):
            if isinstance(delta.get(key), str) and delta[key]:
                delta[key] = self._release(key, delta[key])
        if delta.get("tool_calls"):
            calls = []
            for call in delta["tool_calls"]:
                call = dict(call)
                fn = dict(call.get("function") or {})
                if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                    fn["arguments"] = self._release(("tool", call.get("index", 0)),
                                                    fn["arguments"], json_escape=True)
                    call["function"] = fn
                calls.append(call)
            delta["tool_calls"] = calls
        return {**chunk, "choices": [{**choice, "delta": delta},
                                     *chunk["choices"][1:]]}

    def flush(self) -> dict | None:
        """A last chunk with whatever is still held, or None."""
        if not self._held:
            return None
        delta: dict = {}
        calls = []
        for key, text in self._held.items():
            if isinstance(key, tuple):
                calls.append({"index": key[1],
                              "function": {"arguments": self.restore(text, True)}})
            else:
                delta[key] = self.restore(text)
        self._held = {}
        if calls:
            delta["tool_calls"] = calls
        return {"choices": [{"index": 0, "delta": delta}]}
