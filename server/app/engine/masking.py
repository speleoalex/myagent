"""Private data out of a model payload, and back into the model's answer.

Pure functions, no I/O: app.engine.privacy decides WHEN to mask and gathers
WHAT to look for (secrets, the dictionary, the address book); this module finds
it and swaps it.

Three sources, in order of precedence (a text two of them claim goes to the
first, and between equals to the longer match; a span already taken is not
scanned again, so a mail holding a dictionary name is one EMAIL):

  0  secrets the system holds, matched exactly; credentials inside a URL
  1  formats with a check digit (IBAN, codice fiscale, partita IVA, card) or a
     strict shape (mail, phone, GPS pair)
  2  the user's dictionary: whole words, case and accents ignored; a NAME of
     several words also word by word, then only with a capital initial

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

from .reasoning import DELTA_FIELDS

#: Kinds a dictionary entry may have. A closed list: the UI offers it, and a
#: placeholder name must be a word the model reads as a category.
DICTIONARY_KINDS = ("NAME", "ADDRESS", "ORG", "PLACE", "ID", "OTHER")
_FORMAT_KINDS = ("SECRET", "EMAIL", "PHONE", "IBAN", "TAXCODE", "VAT", "CARD", "GPS")
_KINDS = "|".join(DICTIONARY_KINDS + _FORMAT_KINDS)

#: A secret shorter than this is common text, not a credential.
MIN_SECRET = 8

#: The line added to the system prompt of a masked payload, and only there.
NOTE = "Text like [NAME_1] stands for private data. Copy it unchanged."

#: A placeholder as models write it back: bracketed in any case, or bare in
#: upper case (a bare lower-case ``name_1`` is too often a variable).
PLACEHOLDER = re.compile(
    rf"(?i:\[({_KINDS})_(\d+)\])|(?<![A-Za-z0-9_])({_KINDS})_(\d+)(?![A-Za-z0-9_])")


def has_placeholder(text: str) -> bool:
    return bool(PLACEHOLDER.search(text or ""))


# ------------------------------------------------------------------ formats

_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
_URL_CREDENTIALS = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://([^\s:/@]+:[^\s/@]+)@")
_IBAN = re.compile(
    r"\b[A-Z]{2}\d{2}(?:[A-Z0-9]{11,30}|(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,4})?)\b")
_OMOCODE = "0-9LMNPQRSTUVlmnpqrstuv"
_TAXCODE = re.compile(
    rf"\b[A-Za-z]{{6}}[{_OMOCODE}]{{2}}[A-EHLMPRSTa-ehlmprst][{_OMOCODE}]{{2}}"
    rf"[A-Za-z][{_OMOCODE}]{{3}}[A-Za-z]\b")
_VAT = re.compile(r"(?<![\w])(IT ?)?(\d{11})(?!\w)")
_VAT_CONTEXT = re.compile(r"(?i)(p\.?\s?iva|partita\s+iva|\bvat\b|\biva\b)")
# Digits in one run, or grouped as printed on a card: 4-4-4-4(-3), Amex
# 4-6-5, Diners 4-6-4. A 5-8 split is an id, not a card.
_CARD = re.compile(
    r"(?<![\d\w])(?:\d{13,19}|\d{4}([ -])\d{4}\1\d{4}\1\d{4}(?:\1\d{3})?"
    r"|\d{4}([ -])\d{6}\2\d{4,5})(?![\d\w])")
# (first digits low, high, lengths) of the networks. One number in ten passes
# Luhn by chance: without these a memory chunk id (20261216214258) was a card.
_MAESTRO = tuple(range(13, 20))
_CARD_RANGES = (
    (4, 4, (13, 16, 19)),                                   # Visa
    (51, 55, (16,)), (2221, 2720, (16,)),                   # Mastercard
    (34, 34, (15,)), (37, 37, (15,)),                       # American Express
    (300, 305, (14,)), (36, 36, (14,)), (38, 39, (14, 16)),  # Diners
    (6011, 6011, (16, 19)), (644, 649, (16, 19)), (65, 65, (16, 19)),  # Discover
    (3528, 3589, (16, 19)),                                 # JCB
    (62, 62, (16, 17, 18, 19)),                             # UnionPay
    (50, 50, _MAESTRO), (56, 58, _MAESTRO), (639, 639, _MAESTRO), (67, 67, _MAESTRO),
)
# International (+code), Italian mobile, landline with a separator after the
# area code. Nothing looser: an order number, a date or a row of decimals
# (``345.678 901.234``) must not match.
_PHONE = re.compile(
    r"(?<![\w+.,])(?:\+\d{1,3}[ .-]?(?:\(?\d{1,4}\)?[ .-]?){2,5}\d{2,4}"
    r"|3\d{2}[ .-]?\d{3}[ .-]?\d{3,4}|0\d{1,3}[ -]\d{5,8})(?!\w|[.,]\d)")
_GPS = re.compile(r"(?<![\w.])(-?\d{1,2}\.(\d{4,}))\s*,\s*(-?\d{1,3}\.(\d{4,}))(?![\w.])")
# Four decimals (about 11 m) are a pair of coordinates only with a sign of it
# just before: a bracket, a map URL (@ or =), or a word. Alone they may be a
# row of decimals; five or more need nothing.
_GPS_CONTEXT = re.compile(
    r"(?i)(?:[(\[@=]|\b(?:gps|lat|lng|lon|latitude|longitude|latitudine|longitudine"
    r"|coord\w*|posizione|position|location)\b[^\n]{0,20})\s*$")


def _iban_ok(text: str) -> bool:
    s = text.replace(" ", "")
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


_CF_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19,
                    21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))


def _taxcode_ok(text: str) -> bool:
    s = text.upper()
    total = 0
    for i, c in enumerate(s[:15]):
        if i % 2 == 0:                  # odd position, counted from 1
            total += _CF_ODD[c]
        else:
            total += int(c) if c.isdigit() else ord(c) - 65
    return chr(65 + total % 26) == s[15]


def _vat_ok(digits: str) -> bool:
    d = [int(c) for c in digits]
    odd = sum(d[0:10:2])
    even = sum(x * 2 - 9 if x * 2 > 9 else x * 2 for x in d[1:10:2])
    return (10 - (odd + even) % 10) % 10 == d[10]


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c)
        if i % 2:
            n = n * 2 - 9 if n * 2 > 9 else n * 2
        total += n
    return total % 10 == 0


def _card_ok(digits: str) -> bool:
    return _luhn_ok(digits) and any(
        len(digits) in lengths and low <= int(digits[:len(str(low))]) <= high
        for low, high, lengths in _CARD_RANGES)


def _in_url(text: str, start: int) -> bool:
    """Whether ``start`` falls inside a URL: its word holds ``://``."""
    return "://" in re.search(r"\S*$", text[max(0, start - 300):start]).group()


def _phone_ok(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    if text.startswith("+"):
        return 8 <= len(digits) <= 15
    if text.startswith("3"):
        return 9 <= len(digits) <= 10
    return 6 <= len(digits) <= 11


def _format_spans(text: str) -> list[tuple[int, int, str, int]]:
    out: list[tuple[int, int, str, int]] = []
    for m in _URL_CREDENTIALS.finditer(text):
        out.append((m.start(1), m.end(1), "SECRET", 0))
    for m in _EMAIL.finditer(text):
        out.append((m.start(), m.end(), "EMAIL", 1))
    for m in _IBAN.finditer(text):
        value, end = m.group(), m.end()
        # A grouped IBAN may have swallowed a following word: drop groups
        # from the end until the check digits agree.
        while value and not _iban_ok(value):
            cut = value.rfind(" ")
            if cut < 0:
                value = ""
                break
            value = value[:cut]
            end = m.start() + len(value)
        if value:
            out.append((m.start(), end, "IBAN", 1))
    for m in _TAXCODE.finditer(text):
        if _taxcode_ok(m.group()):
            out.append((m.start(), m.end(), "TAXCODE", 1))
    for m in _VAT.finditer(text):
        before = text[max(0, m.start() - 30):m.start()]
        if _vat_ok(m.group(2)) and (m.group(1) or _VAT_CONTEXT.search(before)):
            out.append((m.start(), m.end(), "VAT", 1))
    for m in _CARD.finditer(text):
        # In a URL a digit run is a path or query id (a listing), not a card.
        if _card_ok(re.sub(r"\D", "", m.group())) and not _in_url(text, m.start()):
            out.append((m.start(), m.end(), "CARD", 1))
    for m in _PHONE.finditer(text):
        if _phone_ok(m.group()):
            out.append((m.start(), m.end(), "PHONE", 1))
    for m in _GPS.finditer(text):
        lat, lon = float(m.group(1)), float(m.group(3))
        precise = min(len(m.group(2)), len(m.group(4))) >= 5
        if (abs(lat) <= 90 and abs(lon) <= 180 and (abs(lat) >= 1 or abs(lon) >= 1)
                and (precise or _GPS_CONTEXT.search(text[max(0, m.start() - 30):m.start()]))):
            out.append((m.start(), m.end(), "GPS", 1))
    return out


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


class Recognizer:
    """What to look for, compiled once for a set of sources."""

    def __init__(self, secrets: list[str], entries: list[tuple[str, str]],
                 ids: list[str] = ()):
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
        for text, kind in entries:
            key = _collapse(fold(text)[0])
            if len(key) < 2:
                continue
            whole.setdefault(key, kind)
            if kind == "NAME" and " " in key:
                for word in key.split():
                    # Particles (De, Di, La) are words of every sentence.
                    if len(word) >= 3:
                        words.setdefault(word, kind)
        self._whole_kind, self._word_kind = whole, words
        self._whole = _alternation(list(whole))
        self._words = _alternation(list(words))

    def spans(self, text: str) -> list[tuple[int, int, str, int]]:
        """Every candidate ``(start, end, kind, rank)``; overlaps included,
        ``select`` resolves them."""
        out: list[tuple[int, int, str, int]] = []
        for value, kind in self.exact:
            start = text.find(value)
            while start >= 0:
                out.append((start, start + len(value), kind, 0))
                start = text.find(value, start + len(value))
        out += _format_spans(text)
        if self._whole is None:
            return out
        folded, index = fold(text)

        def original(m: re.Match) -> tuple[int, int]:
            return index[m.start()], index[m.end() - 1] + 1

        for m in self._whole.finditer(folded):
            start, end = original(m)
            out.append((start, end, self._whole_kind[_collapse(m.group())], 2))
        if self._words is not None:
            for m in self._words.finditer(folded):
                start, end = original(m)
                if text[start].isupper():
                    out.append((start, end, self._word_kind[m.group()], 2))
        return out


def select(spans: list[tuple[int, int, str, int]],
           taken: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    """Non-overlapping spans, by rank, then length, then position. ``taken``
    are spans that must stay as they are (placeholders already written)."""
    chosen: list[tuple[int, int]] = list(taken)
    out: list[tuple[int, int, str]] = []
    for start, end, kind, _ in sorted(spans, key=lambda s: (s[3], s[0] - s[1], s[0])):
        if end <= start or any(start < e and s < end for s, e in chosen):
            continue
        chosen.append((start, end))
        out.append((start, end, kind))
    return sorted(out)


# ------------------------------------------------------------------ masking

class Masker:
    """One payload's placeholders: assigned in order of first appearance,
    never a number already written in it."""

    def __init__(self, recognizer: Recognizer):
        self.recognizer = recognizer
        self.forward: dict[tuple[str, str], str] = {}
        self.reverse: dict[tuple[str, int], str] = {}
        self.reserved: set[int] = set()
        # The values replaced, in order (a dict as an ordered set).
        self.found: dict[str, None] = {}
        self._next = 1

    def reserve(self, text: str) -> str:
        for m in PLACEHOLDER.finditer(text or ""):
            self.reserved.add(int(m.group(2) or m.group(4)))
        return text

    def _placeholder(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self.forward:
            while self._next in self.reserved:
                self._next += 1
            n = self._next
            self._next += 1
            self.forward[key] = f"[{kind}_{n}]"
            self.reverse[(kind, n)] = value
        return self.forward[key]

    def text(self, text: str) -> str:
        if not text:
            return text
        taken = [m.span() for m in PLACEHOLDER.finditer(text)]
        chosen = select(self.recognizer.spans(text), taken)
        if not chosen:
            return text
        parts, last = [], 0
        for start, end, kind in chosen:
            parts += [text[last:start], self._placeholder(kind, text[start:end])]
            self.found[text[start:end]] = None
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


def _message(message: dict, fn) -> dict:
    out = dict(message)
    content = out.get("content")
    if isinstance(content, str):
        out["content"] = fn(content)
    elif isinstance(content, list):
        out["content"] = [
            {**part, "text": fn(part.get("text") or "")}
            if isinstance(part, dict) and part.get("type") == "text" else part
            for part in content]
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
         recognizer: Recognizer) -> tuple[list[dict], list[dict] | None, "Unmasker"]:
    """``(messages, tools, unmasker)``: copies with the private data replaced,
    and what puts it back into the answer. The inputs are never touched: they
    are the turn's own history and the registry's cached definitions."""
    masker = Masker(recognizer)
    # Two passes: every number already written anywhere is reserved before
    # the first one is handed out.
    for m in messages:
        _message(m, masker.reserve)
    _enums(tools or [], masker.reserve)
    # The schemas first, so their numbers stay the same from one call to the
    # next (they come first in the prompt: a provider's cache keeps them).
    out_tools = _enums(tools, masker.text) if tools else tools
    # What the schemas hold is not the conversation's: the whole address book
    # sits in notify_user's enum, on every call.
    masker.found.clear()
    out = [_message(m, masker.text) for m in messages]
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
