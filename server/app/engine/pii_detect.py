"""Personal data no list names, found by the detectors ticked in Settings ->
Privacy (docs/PRIVACY.md).

app.engine.privacy calls ``find`` for a masked call with the detectors
ticked. What comes back are (value, kind) pairs for masking's rank 3,
matched like dictionary entries over the WHOLE payload: a name found in one
message is masked in every other one, the older messages included.

Detectors of two shapes, any number of them, their findings joined since
they miss different things: a model of app.engine.pii_ner's catalog, in this
process, named by its id, and "llm", a local model chosen by the user (the
4B). Each piece of text (a paragraph) is read once per detector and cached
by its hash: the history is a stable prefix, and a system prompt whose date
line changed is not read again whole.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections import OrderedDict
from contextvars import ContextVar

from app.engine import masking, pii_ner, prompts, trace

log = logging.getLogger(__name__)

#: The local model among the detectors; the others are pii_ner's catalog.
LLM = "llm"
#: The kinds a detector may give: the dictionary's, the formats rizzo-pii
#: also labels (they count only where the rules found nothing), and its
#: SECRET (never proposed for the dictionary: a password is not a name).
KINDS = ("NAME", "ADDRESS", "PLACE", "ORG", "ID", "PHONE", "EMAIL",
         "IBAN", "TAXCODE", "VAT", "CARD", "SECRET")
PIECE_CHARS = 2000          # a paragraph longer than this is cut at sentences
LLM_BATCH_CHARS = 6000      # text in one call to the local model
#: New text the local model reads for one masked call. A guard, not a design
#: limit: what is left over goes out with the rules and the dictionary only,
#: and the next call reads it.
LLM_CALL_CHARS = 12000
LLM_TIMEOUT = 120

_SCHEMA = {"type": "json_schema", "json_schema": {"name": "found", "schema": {
    "type": "object", "required": ["found"], "properties": {"found": {
        "type": "array", "items": {
            "type": "object", "required": ["text", "kind"], "properties": {
                "text": {"type": "string"},
                "kind": {"enum": ["NAME", "ADDRESS", "PLACE", "ORG", "ID"]}}}}}}}}

_DETECTING: ContextVar[bool] = ContextVar("myagent_pii_detecting", default=False)
_cache: OrderedDict[tuple, tuple[tuple[str, str], ...]] = OrderedDict()
_CACHE_SIZE = 20000
_llm_lock = asyncio.Lock()
_problems: dict[str, str] = {}


def detecting() -> bool:
    """True inside the local model's own call: that call must not be masked,
    or with the chat's shield on the detector would mask its own input."""
    return _DETECTING.get()


def problem() -> str | None:
    """Why the last attempt of a detector failed, until one succeeds."""
    return "; ".join(_problems.values()) or None


def _failed(detector: str, reason: str) -> None:
    if _problems.get(detector) != reason:
        log.warning("privacy: detector %s: %s", detector, reason)
    _problems[detector] = reason


# ------------------------------------------------------------------ pieces

_PARAGRAPH = re.compile(r"\n\s*\n")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)


def _texts(messages: list[dict]):
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            yield content
        elif isinstance(content, list):
            yield from (p.get("text") or "" for p in content
                        if isinstance(p, dict) and p.get("type") == "text")
        for call in m.get("tool_calls") or []:
            arguments = (call.get("function") or {}).get("arguments")
            try:
                arguments = json.loads(arguments) if isinstance(arguments, str) else arguments
            except ValueError:
                pass
            yield from _strings(arguments)


def _cut(paragraph: str):
    """``paragraph`` in pieces of at most PIECE_CHARS, cut after a sentence,
    else at a space: slices of the text as written, nothing left out."""
    start = 0
    while len(paragraph) - start > PIECE_CHARS:
        window = paragraph[start:start + PIECE_CHARS]
        cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "), window.rfind("\n"))
        if cut <= 0:
            cut = window.rfind(" ")
        cut = cut + 1 if cut > 0 else PIECE_CHARS
        yield paragraph[start:start + cut]
        start += cut
    yield paragraph[start:]


def pieces(messages: list[dict]) -> list[str]:
    """The payload's text in paragraphs of at most PIECE_CHARS, each once."""
    return _pieces_of(_texts(messages))


def _pieces_of(texts) -> list[str]:
    out: dict[str, None] = {}
    for text in texts:
        for paragraph in _PARAGRAPH.split(text):
            for piece in _cut(paragraph):
                piece = piece.strip()
                if any(c.isalpha() for c in piece):
                    out[piece] = None
    return list(out)


#: Digits a value of these kinds needs at least: a detector labels pieces of
#: numbers too, and a piece is found again in every date and price.
_MIN_DIGITS = {"PHONE": 6, "VAT": 11, "CARD": 13}

#: The places MyAgent's own traffic puts numbers that are nobody's: the id of
#: a listing or a page, a version. A detector labels them as documents, and
#: masking them costs a placeholder wherever the number appears again.
_VERSION = re.compile(r"\d+(?:\.\d+){2,}")
_IPV4 = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}")
_ID_KEY = re.compile(r"""([A-Za-z_][A-Za-z0-9_]*)[\"']?\s*[:=]\s*[\"']?$""")
_URL = re.compile(r"""(?:https?://|ftp://|www\.)[^\s\"'<>]*$""")


def _ours_only(text: str, value: str) -> bool:
    """True when every place ``value`` sits in ``text`` is the traffic's own:
    after a key ending in id (``"id": 4504366215``, ``osm_id=``), inside a
    URL, or shaped like a version. A number that also sits somewhere neutral
    is kept: one masked too many costs a placeholder, one left costs a
    document. An IPv4 address is kept (a host is someone's too), and a value
    with a letter in it never comes here."""
    if any(c.isalpha() for c in value) or _IPV4.fullmatch(value):
        return False
    if _VERSION.fullmatch(value):
        return True
    seen = False
    pos = text.find(value)
    while pos >= 0:
        end = pos + len(value)
        if (pos == 0 or not text[pos - 1].isalnum()) \
                and (end == len(text) or not text[end].isalnum()):
            seen = True
            line = text[max(0, pos - 120):pos].rsplit("\n", 1)[-1]
            key = _ID_KEY.search(line)
            name = key.group(1) if key else ""
            lower = name.lower()
            if not (lower == "id" or lower.endswith("_id")
                    or name.endswith(("Id", "ID"))) and not _URL.search(line):
                return False
        pos = text.find(value, pos + 1)
    return seen


def accept(value: str, kind: str, text: str = "") -> bool:
    """A finding worth masking everywhere it is written. Each kind needs its
    least shape: what falls short is a fragment, and a fragment found again
    over the whole payload hits common words and numbers (on the Orin "12"
    taken for an IBAN masked every December date, "Al" for a name every
    "al"). A single word for a NAME needs its capital initial: in lower case
    it is far more often a common word.

    ``text`` is the piece the value came from, when the caller knows it: an
    ID made of digits only is dropped there when it sits only in the
    traffic's own places (``_ours_only``). On 1,500 pieces of real sessions
    this took about one ID in five (52 of 244, 56 of 258 on a second sample),
    all ids of listings and pages, and no ID of validation_real (568, all
    digits in prose, kept)."""
    if kind not in KINDS:
        return False
    letters = sum(c.isalpha() for c in value)
    digits = sum(c.isdigit() for c in value)
    if kind == "ID":                # the 4B called a file name a document number
        if not (digits > 0 and letters + digits >= 5):
            return False
        return not (text and _ours_only(text, value))
    if kind in _MIN_DIGITS:
        return digits >= _MIN_DIGITS[kind]
    if kind == "IBAN":
        return letters + digits >= 15
    if kind == "TAXCODE":
        return letters + digits >= 16
    if kind == "EMAIL":
        return "@" in value
    if kind == "SECRET":            # as masking's own: a PIN "2024" would mask every 2024
        return len(value) >= masking.MIN_SECRET
    if letters < 3:                 # NAME, ORG, PLACE, ADDRESS ("1987" was one)
        return False
    return not (kind == "NAME" and " " not in value.strip() and not value.strip()[0].isupper())


# ------------------------------------------------------------------- find

async def find(messages: list[dict], detectors: list[str], places: bool, model=None,
               extra_texts=()):
    """``(found, fresh, degraded)``: the (value, kind) pairs in this payload,
    those among them seen in text read for the first time (the proposals
    for the dictionary), and whether a detector could not read it all.
    ``model``: the local model of the "llm" detector, None if it is not
    local anymore. ``extra_texts``: text a turn brings without it being in the
    payload, the words read in a picture (app.engine.privacy): a name found
    there is masked in the picture and in the messages alike."""
    texts = _pieces_of((*_texts(messages), *extra_texts))
    found: dict[str, str] = {}
    fresh: dict[str, str] = {}
    degraded = False
    for unticked in set(_problems) - set(detectors):
        _problems.pop(unticked, None)
    for model_id in (d for d in detectors if d in pii_ner.MODELS):
        async def read(missing, model_id=model_id):
            return await _ner(model_id, missing)
        degraded |= await _run(model_id, ("ner", model_id), texts, read, found, fresh)
    if LLM in detectors:
        if model is None:
            _failed(LLM, "no local model chosen, or it is not local anymore")
            degraded = True
        else:
            async def ask(missing):
                return await _llm(model, missing)
            degraded |= await _run(LLM, (LLM, model.id), texts, ask, found, fresh)
    keep = [(v, k) for v, k in found.items() if places or k != "PLACE"]
    return keep, [(v, k) for v, k in fresh.items() if places or k != "PLACE"], degraded


async def _run(detector: str, key: tuple, texts: list[str], compute, found: dict,
               fresh: dict) -> bool:
    """One detector over the pieces, the cached ones for free. True when it
    could not read them all."""
    keys = {t: (*key, hashlib.sha1(t.encode()).hexdigest()) for t in texts}
    missing = [t for t in texts if keys[t] not in _cache]
    degraded = False
    if missing:
        try:
            results = await compute(missing)
        except Exception as e:      # a model that does not answer, a broken file
            _failed(detector, str(e) or repr(e))
            results, degraded = {}, True
        else:
            _problems.pop(detector, None)
        if len(results) < len(missing):
            degraded = True
        for text, pairs in results.items():
            kept = tuple((v, k) for v, k in pairs if accept(v, k, text))
            # More refused than kept: the model copied the text, word by
            # word, instead of listing what is in it (the 4B on the Orin, on
            # a line of code). Nothing in it is trusted.
            if len(pairs) - len(kept) > max(3, len(kept)):
                trace.log(f"privacy detect: {len(pairs)} values, the text copied: dropped")
                kept = ()
            pairs = kept
            _cache[keys[text]] = pairs
            for value, kind in pairs:
                fresh.setdefault(value, kind)
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    for text in texts:
        for value, kind in _cache.get(keys[text], ()):
            found.setdefault(value, kind)
        if keys[text] in _cache:
            _cache.move_to_end(keys[text])
    return degraded


async def _ner(model_id: str, missing: list[str]) -> dict[str, list]:
    if not pii_ner.packages_ok():
        raise RuntimeError("onnxruntime, tokenizers or numpy missing")
    if not pii_ner.ready(model_id):
        pii_ner.start_download(model_id)
        raise RuntimeError(f"{model_id} is not downloaded yet")
    results = await asyncio.to_thread(pii_ner.find, missing, model_id)
    return dict(zip(missing, results))


# --------------------------------------------------------- the local model

async def _llm(model, missing: list[str]) -> dict[str, list]:
    """What the local model finds, per piece. Within LLM_CALL_CHARS: the
    pieces past it are left out, read by the next call."""
    batches, batch, size = [], [], 0
    for text in missing:
        if size + len(text) > LLM_CALL_CHARS:
            break
        if batch and sum(map(len, batch)) + len(text) > LLM_BATCH_CHARS:
            batches.append(batch)
            batch = []
        batch.append(text)
        size += len(text)
    if batch:
        batches.append(batch)
    out: dict[str, list] = {}
    async with _llm_lock:           # one slot on a local server: one at a time
        for batch in batches:
            pairs = await _ask(model, "\n\n".join(batch))
            for text in batch:
                out[text] = [(v, k) for v, k in pairs if v in text]
    return out


async def _ask(model, text: str) -> list[tuple[str, str]]:
    from app.engine.llm_provider import LLMProvider
    provider = LLMProvider(model)
    provider.trace_label = "privacy detect"
    provider.reasoning = False
    provider.response_format = _SCHEMA
    answer = ""

    async def collect():
        nonlocal answer
        async for chunk in provider.chat_completion_stream(
                [{"role": "system", "content": prompts.PII_DETECT},
                 {"role": "user", "content": text}], temperature=0):
            answer += ((chunk.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""

    token = _DETECTING.set(True)
    try:
        await asyncio.wait_for(collect(), LLM_TIMEOUT)
    except asyncio.TimeoutError:
        raise RuntimeError(f"{model.id} did not answer within {LLM_TIMEOUT} s") from None
    finally:
        _DETECTING.reset(token)
        await provider.close()
    return parse(answer, text)


def parse(answer: str, text: str) -> list[tuple[str, str]]:
    """The model's findings that are really in ``text``: a value it made up
    or rewrote is dropped, whatever it says. An answer that does not parse is
    nothing found, and a line in the trace."""
    try:
        data = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])
        items = data["found"]
        pairs = [(str(i["text"]).strip(), str(i["kind"]).upper()) for i in items]
    except (ValueError, KeyError, TypeError):
        trace.log(f"privacy detect: unreadable answer: {answer[:200]!r}")
        return []
    return [(v, k) for v, k in pairs if v and v in text]
