"""Privacy of a turn: what leaves for a model, and what a chat leaves behind.

Two features, one shared piece:

* masking (docs/PRIVACY.md): personal data in a payload is replaced by
  placeholders on its way to a model whose ``ModelConfig.masking`` (or the
  chat's shield) says so, and put back in the answer. Only the wire changes:
  sessions, memory, logs and tools keep the real values. The finding and the
  swapping are app.engine.masking; this module decides and gathers. A picture
  is covered too: its text is read (app.engine.picture_privacy), the same
  sources look for their values in it, and a picture nobody could read does
  not leave at all.
* the temporary chat: a web chat that, when it ends, leaves nothing on disk.

The shared piece is the TURN'S CHOICE, a ContextVar like ``_OPERATOR`` in
app.storage.channel_sessions and for the same reason: the tool calls, the
sub-agents, the auto-router's call and every task a turn spawns inherit it,
and a turn running beside it does not see it. It is set where a web-chat turn
starts (``from_session``: the chat endpoints and a job's report) and where a
job's own turn starts (``from_job``). Outside them it is empty, and every model
call follows its own flag.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import signal
import sys
import tempfile
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from app import config
from app.engine import masking, pii_detect, pii_formats, pii_ner, picture_privacy
from app.locality import model_in_cloud
from app.models import ModelConfig
from app.storage.sessions import read_json, write_json

log = logging.getLogger(__name__)

@dataclass(frozen=True)
class TurnChoice:
    mask: bool | None = None        # the chat's shield; None = not touched
    temporary: str | None = None    # id of the temporary chat this turn serves


_TURN: ContextVar[TurnChoice] = ContextVar("myagent_turn_privacy", default=TurnChoice())


def choose(mask: bool | None = None, temporary: str | None = None) -> None:
    _TURN.set(TurnChoice(mask, temporary or None))


def from_session(session: dict) -> None:
    """The choice of a web-chat turn, read from its session."""
    choose(session.get("mask"), session.get("id") if session.get("temporary") else None)


def from_job(job: dict) -> None:
    """The choice of a background job's turn, carried in its record."""
    choose(job.get("mask"), job.get("temporary") or None)


def shield() -> bool | None:
    return _TURN.get().mask


def temporary() -> str | None:
    """The id of the temporary chat the running turn serves, or None."""
    return _TURN.get().temporary


def masks(model_config) -> bool:
    """Whether a call to this model goes out masked. The one rule:
    ``always`` wins, then the chat's shield if touched, then the model.
    Never the detector's own call to a local model (pii_detect)."""
    if pii_detect.detecting():
        return False
    flag = getattr(model_config, "masking", "off")
    if flag == "always":
        return True
    chosen = shield()
    return chosen if chosen is not None else flag == "on"


# ------------------------------------------------------------- the settings

#: Proposals kept for Settings -> Privacy, the newest first.
MAX_SUGGESTED = 300
#: save, suggest and resolve read, change and write the one file; suggest
#: runs in a thread during a turn, while the page may be saving.
_write_lock = threading.Lock()


#: The detectors' ids in the settings, beside pii_ner's catalog and
#: pii_detect.LLM: the secrets, the formats and the dictionary.
RULES = "rules"


def _defaults() -> dict:
    # The address book is on by default: whoever filled it named exactly the
    # people a conversation is about.
    # Pictures are covered by default: with masking on, a screenshot full of
    # names is the thing the feature exists for. The switch is there for the
    # one who wants a masked chat that still sees photographs.
    # Faces are OFF, and the difference is honest: the text and the names a
    # picture carries are what masking promises, a face is a promise this
    # server keeps only if OpenCV is installed — and with the switch on and no
    # detector, the picture does not leave at all.
    return {"dictionary": [], "contacts": True, "detectors": [RULES],
            "detector_model": "", "unload_idle": False, "places": False,
            "pictures": True, "faces": False, "rules": [],
            "suggested": [], "ignored": []}


def _known(detector: str) -> bool:
    return detector in (RULES, pii_detect.LLM) or detector in pii_ner.MODELS


def _from_method(method) -> list[str]:
    """What a file written before the list of detectors meant by its one
    method. A function: pii_detect imports this module (through trace)."""
    ner, llm = pii_ner.DEFAULT, pii_detect.LLM
    return {"ner": [RULES, ner], "llm": [RULES, llm], "both": [RULES, ner, llm]}.get(method, [RULES])


def load() -> dict:
    data = read_json(config.PRIVACY_FILE) if config.PRIVACY_FILE.exists() else None
    out = _defaults()
    if isinstance(data, dict):
        out["contacts"] = bool(data.get("contacts", True))
        out["dictionary"] = [e for e in data.get("dictionary") or []
                             if isinstance(e, dict) and e.get("text")]
        detectors = data.get("detectors")
        if not isinstance(detectors, list):
            detectors = _from_method(data.get("detector"))
        # A model gone from the catalog is dropped, not an error.
        out["detectors"] = [d for d in dict.fromkeys(map(str, detectors)) if _known(d)]
        out["detector_model"] = str(data.get("detector_model") or "")
        out["unload_idle"] = bool(data.get("unload_idle"))
        out["places"] = bool(data.get("places"))
        out["pictures"] = bool(data.get("pictures", True))
        out["faces"] = bool(data.get("faces"))
        stored_rules = data.get("rules")
        out["rules"] = [r for r in map(_stored_rule, stored_rules
                                       if isinstance(stored_rules, list) else []) if r]
        out["suggested"] = [e for e in data.get("suggested") or []
                            if isinstance(e, dict) and e.get("text")]
        out["ignored"] = [str(x) for x in data.get("ignored") or [] if x]
    return out


def check_entry(entry: dict) -> dict:
    """A dictionary row as stored, or ValueError. No ``"``, ``\\`` or line
    break: a value is put back inside a tool call's JSON arguments by plain
    replacement, which those would break."""
    text = " ".join(str(entry.get("text") or "").split())
    kind = str(entry.get("kind") or "NAME").upper()
    if len(text) < 2:
        raise ValueError("an entry needs at least two characters")
    if any(c in text for c in '"\\'):
        raise ValueError(f"'{text}': quotes and backslashes are not allowed")
    if kind not in masking.DICTIONARY_KINDS:
        raise ValueError(f"unknown kind '{kind}'")
    if kind == "PHONE" and (re.search(r"[^\d\s+().\-/]", text)
                            or not 6 <= len(masking.phone_digits(text)) <= 15):
        raise ValueError(f"'{text}': a phone number is 6 to 15 digits")
    return {"text": text, "kind": kind}


def check_rule(entry: dict) -> dict:
    """A rule row as stored, or ValueError. A pattern of the user's, a kind out
    of the dictionary's, a check out of ``pii_formats.CHECKS``. The pattern is
    compiled here — once per change of the settings, not once per call — and
    refused when it does not compile or would match everything."""
    pattern = str(entry.get("pattern") or "").strip()
    kind = str(entry.get("kind") or "ID").upper()
    check = str(entry.get("check") or "none").lower()
    ignore_case = bool(entry.get("ignore_case"))
    if kind not in masking.DICTIONARY_KINDS:
        raise ValueError(f"unknown kind '{kind}'")
    pii_formats.user_rule(pattern, kind, check, ignore_case)
    return {"pattern": pattern, "kind": kind, "check": check, "ignore_case": ignore_case}


def _stored_rule(entry) -> dict | None:
    """A rule as stored, or None. One that no longer compiles is dropped at
    load, like a model gone from the catalog: never an error on the page."""
    if not isinstance(entry, dict):
        return None
    try:
        return check_rule(entry)
    except ValueError:
        return None


def _model_data(model_id: str) -> dict | None:
    stores = getattr(_state, "stores", None)
    return stores.models.get(model_id) if stores is not None and model_id else None


def _check_detectors(data: dict) -> None:
    """The detectors and the local model, or ValueError. Only a LOCAL model
    may find the data: a cloud one would receive what it must hide."""
    for detector in data["detectors"]:
        if not _known(detector):
            raise ValueError(f"unknown detector '{detector}'")
    if pii_detect.LLM not in data["detectors"]:
        return
    model = _model_data(data["detector_model"])
    if model is None:
        raise ValueError("choose the local model that finds the data")
    if model_in_cloud(model):
        raise ValueError(f"'{model.get('name') or model.get('id')}' is not a local model")


def save(data: dict) -> dict:
    """The user's settings. Proposals and ignored values are the server's:
    kept as stored, changed only through ``resolve``.

    A field the request does not name keeps what is stored. The page always
    sends every field; a partial write — a script, a PUT that changes one
    switch — must not switch the dictionary, the rules or the detectors off."""
    stored = load()
    detectors = data.get("detectors")
    dictionary = data.get("dictionary")
    rules = data.get("rules")
    out = {"contacts": bool(data.get("contacts", stored["contacts"])),
           "dictionary": ([check_entry(e) for e in dictionary]
                          if isinstance(dictionary, list) else stored["dictionary"]),
           "detectors": list(dict.fromkeys(map(str, detectors if isinstance(detectors, list)
                                               else stored["detectors"]))),
           "detector_model": str(data.get("detector_model", stored["detector_model"]) or ""),
           "unload_idle": bool(data.get("unload_idle", stored["unload_idle"])),
           "places": bool(data.get("places", stored["places"])),
           "pictures": bool(data.get("pictures", stored["pictures"])),
           "faces": bool(data.get("faces", stored["faces"])),
           "rules": ([check_rule(r) for r in rules] if isinstance(rules, list)
                     else stored["rules"])}
    _check_detectors(out)
    with _write_lock:
        current = load()
        out.update(suggested=current["suggested"], ignored=current["ignored"])
        _write(out)
    # Applied now: a model loaded before the switch was hit follows it too.
    pii_ner.set_idle_unload(out["unload_idle"])
    for model_id in out["detectors"]:
        if model_id in pii_ner.MODELS:
            pii_ner.start_download(model_id)
    return out


def _write(data: dict) -> None:
    config.PRIVACY_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_json(config.PRIVACY_FILE, data, mode=0o600)


def _key(text: str) -> str:
    return masking.fold(" ".join(text.split()))[0]


def suggest(found: list[tuple[str, str]]) -> None:
    """Values a detector found in text read for the first time, kept as
    proposals for the dictionary: counted, never added by themselves (a
    wrong one in the dictionary would be masked forever, everywhere)."""
    with _write_lock:
        data = load()
        known = {_key(e["text"]) for e in data["dictionary"]} | {_key(x) for x in data["ignored"]}
        if data["contacts"]:
            known |= {_key(n) for n in _connectors().get("names") or []}
        by_key = {_key(e["text"]): e for e in data["suggested"]}
        now = config.now_local().isoformat(timespec="seconds")
        changed = False
        for value, kind in found:
            key = _key(value)
            if key in known or kind not in masking.DICTIONARY_KINDS:
                continue
            entry = by_key.setdefault(key, {"text": value, "kind": kind, "count": 0})
            entry.update(count=int(entry.get("count") or 0) + 1, last=now)
            changed = True
        if changed:
            data["suggested"] = sorted(by_key.values(), key=lambda e: e.get("last") or "",
                                       reverse=True)[:MAX_SUGGESTED]
            _write(data)


def resolve(text: str, action: str) -> dict:
    """A proposal accepted into the dictionary (``add``) or set aside for
    good (``ignore``). Returns the settings as stored."""
    if action not in ("add", "ignore"):
        raise ValueError(f"unknown action '{action}'")
    with _write_lock:
        data = load()
        key = _key(text)
        entry = next((e for e in data["suggested"] if _key(e["text"]) == key), None)
        if entry is None:
            raise ValueError(f"'{text}' is not among the proposals")
        data["suggested"] = [e for e in data["suggested"] if e is not entry]
        if action == "add":
            data["dictionary"].append(check_entry(entry))
        else:
            data["ignored"].append(entry["text"])
        _write(data)
    return data


# --------------------------------------------------------------- the sources

#: app.state, bound by main.py: the stores, the MCP manager, the registry and
#: the connectors plugin (which registers itself later) are read at call time.
_state = None


def bind(state) -> None:
    global _state
    _state = state


# An env variable or header whose NAME says it holds a credential. Anything
# else (a log level, a content type) is configuration, and masking it would
# hide common words from the model for nothing.
_SECRET_NAME = re.compile(r"(?i)key|token|secret|pass|auth|credential|cookie|bearer")


def _secrets() -> list[str]:
    """Every credential the server keeps, as a value to find in a payload."""
    out = [config.get_api_key()]
    stores = getattr(_state, "stores", None)
    if stores is not None:
        out += [m.get("api_key") or "" for m in stores.models.list_all()]
    mcp = getattr(_state, "mcp", None)
    if mcp is not None:
        for raw in mcp.raw_all():
            out.append(raw.get("bearer") or "")
            for section in ("env", "headers"):
                for name, value in (raw.get(section) or {}).items():
                    if _SECRET_NAME.search(str(name)):
                        out.append(re.sub(r"(?i)^bearer\s+", "", str(value or "")))
    registry = getattr(_state, "tool_registry", None)
    if registry is not None and config.TOOL_CONFIG_DIR.is_dir():
        from app.tools import tool_config
        for path in config.TOOL_CONFIG_DIR.glob("*.json"):
            meta = registry.get_definition(path.stem) or {}
            stored = read_json(path) or {}
            out += [str(stored.get(f["key"]) or "")
                    for f in tool_config.fields(meta) if f["secret"]]
    out += _connectors().get("secrets") or []
    return [s for s in out if s]


def _connectors() -> dict:
    """The plugin's share: the address book's names, the bots' credentials.
    Absent plugin, or one older than this, = nothing."""
    services = getattr(_state, "connectors", None)
    provider = getattr(services, "privacy_sources", None)
    if provider is None:
        return {}
    try:
        return provider() or {}
    except Exception as e:
        log.warning("privacy: could not read the connectors' sources: %s", e)
        return {}


_cache: tuple[tuple, masking.Recognizer] | None = None


def _entries(settings: dict) -> list[tuple[str, str]]:
    """The dictionary and the address book as they are written: what the text
    path compiles into patterns, and what a picture is compared with
    tolerantly (app.engine.picture_privacy)."""
    entries = [(e["text"], e["kind"]) for e in settings["dictionary"]]
    if settings["contacts"]:
        plugin = _connectors()
        entries += [(name, "NAME") for name in plugin.get("names") or [] if name]
        entries += [(phone, "PHONE") for phone in plugin.get("phones") or [] if phone]
    return entries


def recognizer(settings: dict | None = None) -> masking.Recognizer:
    """What to look for now. Rebuilt only when a source changed: the sources
    are read on every masked call, the patterns compiled once per change."""
    global _cache
    settings = settings or load()
    if RULES not in settings["detectors"]:
        # Unticked: what the detectors find is all that is masked.
        return masking.Recognizer([], [], formats=False)
    entries = _entries(settings)
    ids = [i for i in _connectors().get("ids") or [] if i] if settings["contacts"] else []
    secrets = _secrets()
    # The rules of the user's are part of what "rules" means: unticked, none of
    # them compiles, and a new one recompiles the set (the cache's key).
    rules = tuple((r["pattern"], r["kind"], r["check"], r["ignore_case"])
                  for r in settings.get("rules") or [])
    key = (tuple(secrets), tuple(entries), tuple(ids), rules)
    if _cache is None or _cache[0] != key:
        compiled = tuple(pii_formats.user_rule(*rule) for rule in rules)
        _cache = (key, masking.Recognizer(secrets, entries, ids, rules=compiled))
    return _cache[1]


def _detector_model(settings: dict) -> ModelConfig | None:
    """The local model of the "llm" detector, checked again on every call: a
    model whose address changed may have become a cloud one."""
    model = _model_data(settings["detector_model"])
    if model is None or model_in_cloud(model):
        return None
    return ModelConfig(**model)


async def _detect(settings: dict, messages: list[dict], extra_texts=()):
    detectors = [d for d in settings["detectors"] if d != RULES]
    if not detectors:
        return [], [], False
    return await pii_detect.find(messages, detectors, settings["places"],
                                 _detector_model(settings), extra_texts)


# ------------------------------------------------------------------ the wire

async def mask_call(model_config, messages: list[dict], tools: list[dict] | None):
    """``None`` when this call goes out as it is (nothing read, nothing
    scanned: with masking off a call is byte for byte what it was), else
    ``(messages, tools, unmasker, degraded, withheld)``: ``degraded`` when the
    chosen detector could not read the whole payload, ``withheld`` how many
    pictures could not be covered and were not sent."""
    if not masks(model_config):
        return None
    settings = load()
    # The pictures before the text: what they say is read by the same
    # detectors, and a name read on a screen is a name to mask everywhere.
    # With the switch off no picture is read at all: the call goes out as the
    # text alone would, pixels untouched.
    urls = picture_privacy.urls(messages) if settings["pictures"] else []
    # Two pictures at a time: each already runs its two thresholds together,
    # and tesseract is a process per pass. Reading ten at once would take the
    # machine for nothing: the next chunk starts as soon as one is done.
    # A temporary chat leaves nothing on disk, and what the OCR read in its
    # pictures is the most private thing it carries: not stored, so not left
    # in cache/pictures after the chat is gone. A reading already there is
    # still used — it wrote nothing.
    keep = not temporary()
    readings: list = []
    for start in range(0, len(urls), 2):
        readings += await asyncio.gather(*(picture_privacy.read(url, store=keep)
                                           for url in urls[start:start + 2]))
    said = [reading.text for reading in readings if reading is not None and reading.text]
    detected, fresh, degraded = await _detect(settings, messages, said)
    if fresh and not temporary():
        await asyncio.to_thread(suggest, fresh)
    found = recognizer(settings)
    cover_faces = settings["faces"]
    pictures, withheld = None, 0
    if urls:
        entries = _entries(settings) if RULES in settings["detectors"] else []
        pictures = {}
        for url, reading in zip(urls, readings):
            if reading is None:
                withheld += 1        # nothing read it, so it does not leave
                continue
            if cover_faces and reading.faces is None:
                # The switch asks for faces to be covered and this server
                # cannot look for one: the picture does not leave, the same
                # rule as one that cannot be read. Diagnostics names the fix.
                withheld += 1
                continue
            pictures[url] = picture_privacy.covers(reading, found, entries, detected,
                                                   faces=cover_faces)
    # In a thread: painting the boxes is CPU work, and a picture of a few
    # megapixels would hold the event loop for the time it takes to draw it.
    sent = await asyncio.to_thread(masking.mask, messages, tools, found, detected,
                                   pictures, said)
    return (*sent, degraded, withheld)


async def preview(text: str) -> dict:
    """What ``text`` would look like on its way to a masked model: the Try
    box of the Privacy settings. Each placeholder with its source, and how
    long the detector took."""
    settings = load()
    started = time.monotonic()
    detected, _fresh, degraded = await _detect(settings, [{"role": "user", "content": text}])
    took = round((time.monotonic() - started) * 1000)
    masker = masking.Masker(recognizer(settings), detected)
    masker.scan(text)
    return {"text": masker.text(text), "count": len(masker.reverse),
            "sources": masker.sources, "ms": took, "degraded": degraded}


async def picture_preview(data: str) -> dict:
    """The same Try box for a PICTURE: the copy a model that masks would
    receive, with the values written in it covered, and how many. Nothing is
    stored, not the picture and not what was read in it (``store=False``): it
    is looked at once, and the placeholders belong to this one look, so their
    numbers are not the numbers of any chat. Raises ValueError when this server
    cannot read the picture at all (the chat would not send it either)."""
    settings = load()
    if not settings["pictures"]:
        # Covering the pictures is switched off: what a masked model receives
        # of this one is the picture itself, and the window says so instead of
        # showing boxes the call would not paint.
        return {"image": data, "count": 0, "degraded": False, "covered": False}
    reading = await picture_privacy.read(data, store=False)
    if reading is None:
        raise ValueError("this server cannot read the picture: it needs tesseract "
                         "and Pillow, and a picture a masked chat would send")
    cover_faces = settings["faces"]
    if cover_faces and reading.faces is None:
        # The same refusal a masked chat makes, said where the switch is: the
        # picture would not be sent, so there is nothing to show here either.
        raise ValueError("covering faces needs OpenCV: install it from Diagnostics "
                         "-> Libraries, or switch faces off")
    detected, _fresh, degraded = await _detect(settings, [], [reading.text])
    found = recognizer(settings)
    entries = _entries(settings) if RULES in settings["detectors"] else []
    prepared = picture_privacy.covers(reading, found, entries, detected,
                                      faces=cover_faces)
    masker = masking.Masker(found, detected)
    masker.scan(reading.text)
    image = prepared.render(masker.tag)
    if image is None:
        raise ValueError("the picture could not be covered")
    return {"image": image, "count": len(masker.reverse), "degraded": degraded,
            "covered": True, "faces": len(reading.faces or ()) if cover_faces else 0}


#: How long the Try box waits for a reader. A big PDF through LibreOffice is
#: the slowest thing one does (the conversion has a 180 s timeout of its own):
#: this is the outer guard, not the expected time.
READ_TIMEOUT_S = 120

#: How much of a file's text the Try box shows, and therefore masks: a
#: preview, not the whole document, with the detectors run on what is shown.
FILE_PREVIEW_CHARS = 20_000


async def file_preview(data: str, name: str = "", tool_env: dict | None = None) -> dict:
    """The Try box with a FILE of any kind: what a model that masks would
    receive of it, nothing sent.

    A picture answers as :func:`picture_preview` does (``kind: "picture"``),
    whether its type says so or only its bytes do (a phone sends
    ``application/octet-stream`` for a JPEG). Any other file is read by its
    reader — the one the ``file_read`` tool would pick, so a PDF comes back as
    its text — and that text is masked like any text (``kind: "text"``): it is
    what the model reads once a tool has read the file. ``name`` only picks the
    reader, by its extension. Raises ValueError when the file is not bytes this
    server has, no reader can take text out of it, or the reader failed."""
    decoded = picture_privacy.data_uri(data)
    if decoded is None:
        raise ValueError("this is not a file: its bytes are needed, not a link")
    mime, raw = decoded
    if mime.startswith("image/") or picture_privacy.looks_like_picture(raw):
        return {"kind": "picture", **await picture_preview(data)}
    text = await _document_text(raw, name, tool_env)
    chars = len(text)
    answer = await preview(text[:FILE_PREVIEW_CHARS])
    return {"kind": "text", **answer, "cut": chars > FILE_PREVIEW_CHARS, "chars": chars}


async def _document_text(raw: bytes, name: str, tool_env: dict | None) -> str:
    """The text a reader takes out of ``raw``, read in a process of its own
    (``readerkit.py --text``): a reader is code, and the server never imports
    one. The file is written to a temporary folder that goes with this call,
    under the extension that picks the reader."""
    suffix = Path(name).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,12}", suffix):
        suffix = ""
    kit = config.DEFAULT_READERS_DIR / "readerkit.py"
    if not kit.is_file():
        raise ValueError("the readers are missing from this install")
    with tempfile.TemporaryDirectory(prefix="myagent-try-") as tmp:
        path = Path(tmp) / ("file" + suffix)
        await asyncio.to_thread(path.write_bytes, raw)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, str(kit), "--text", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **(tool_env or {})}, start_new_session=True)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), READ_TIMEOUT_S)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()
            raise ValueError("the reader took too long on this file")
    try:
        answer = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
    except (IndexError, ValueError):
        said = (err or out).decode("utf-8", "replace").strip()
        raise ValueError(f"the reader failed: {said[:200] or 'it said nothing'}")
    if answer.get("error"):
        raise ValueError(str(answer["error"])[:300])
    text = str(answer.get("text") or "")
    if not text.strip():
        raise ValueError("the reader found no text in this file")
    return text
