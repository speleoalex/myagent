"""The token classifiers of the "ner" method of app.engine.pii_detect, run in
this process.

Models for personal data in Italian text (MIT, ModernBERT), run with
onnxruntime and the tokenizers package, no torch. MODELS is the catalog the
user picks from in Settings -> Privacy. A model's files are pinned and
checked by sha256 while they download into its own folder of
config.PII_MODELS_DIR, and a file counts as there only if verified.json says
it matched today's pin: a new pin can keep a file's size (the tokenizer did)
and must still fetch it again. Nothing is fetched unless the method is chosen
in Settings -> Privacy or install.sh is told to (``__main__`` below).

- rizzo-pii-0.3B-secret, the default: rizzo-pii-0.3B with one tag more,
  SECRET (passwords, PINs, API keys, tokens), a fine-tune of ours published
  with its recipe until the official model has an equivalent tag. Its 22
  other tags were trained to give what the original gives. The file is its
  int8 quantization, the one the model card's scores were measured with.
- rizzo-pii-0.3B, the original: no SECRET, about 1.5x faster on long pieces
  and 58 MB lighter. Its int8 quantization of onnx/model.onnx is a release
  asset of MyAgent (onnxruntime.quantization.quantize_dynamic, QInt8: about
  6 GB of memory, which a small node has not); the release notes hold the
  command and the license.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import urllib.request

from app import config, heap

log = logging.getLogger(__name__)

def _hf(repo: str, revision: str, path: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/{revision}/{path}"


_SECRET = ("speleoalex/rizzo-pii-0.3B-secret", "e4d2a98e3fac5746704598716622dbf553f90691")
_ORIGINAL = ("rizzoaiacademy/rizzo-pii-0.3B", "c21b36ac2784f837737a408be9f5273ea48847e4")
MODEL = "model.int8.onnx"
#: id (its folder) -> where its card is, whether it finds SECRET, and its
#: files: name in the folder -> (url, bytes, sha256).
MODELS = {
    "rizzo-pii-0.3B-secret": {"card": "https://huggingface.co/" + _SECRET[0], "secret": True, "files": {
        "config.json": (_hf(*_SECRET, "config.json"), 3945,
                        "f6bf17ab591152ca531616b3e8120c5f165f8a72612d303fbf000e4b469b1ca3"),
        "tokenizer.json": (_hf(*_SECRET, "tokenizer.json"), 34363286,
                           "f34b44a6dc8a0eef651bfa10e8325057530152606a69d9c3b6ae02efb1558f0a"),
        MODEL: (_hf(*_SECRET, "onnx/model.int8.onnx"), 371227928,
                "c9ff5f02d31648e4e5715c91ba435eab2c08d4daa30860162fb509dda8f6e803"),
    }},
    "rizzo-pii-0.3B": {"card": "https://huggingface.co/" + _ORIGINAL[0], "secret": False, "files": {
        "config.json": (_hf(*_ORIGINAL, "config.json"), 3137,
                        "6b9d5bdd4a194d40fb40c53fdc302e225514cd7940d97f657c4082454ee7e91b"),
        "tokenizer.json": (_hf(*_ORIGINAL, "tokenizer.json"), 34363286,
                           "a0ab5772a8c5450f45a66c95985d6df2205bf09449ba7ff7bb46de034eaa118a"),
        MODEL: ("https://github.com/speleoalex/myagent/releases/download/"
                "rizzo-pii-0.3B-int8-c21b36a/rizzo-pii-0.3B-int8.onnx", 308531918,
                "2da2495b040f9df58941fb0443df5207384b02c695c2f2375db3a1b9ac2817d4"),
    }},
}
DEFAULT = "rizzo-pii-0.3B-secret"

#: The models' labels as masking kinds. DATE, TIME, AGE, AMOUNT and GENDER
#: are left out on purpose: they are the substance of most tasks.
KINDS = {
    "FULLNAME": "NAME", "ORG": "ORG", "CITY": "PLACE", "PROVINCE": "PLACE",
    "DOCID": "ID", "ID_DOC": "ID", "TARGA": "ID", "CATASTO": "ID",
    "CF": "TAXCODE", "PIVA": "VAT", "IBAN": "IBAN", "CREDITCARDNUMBER": "CARD",
    "EMAIL": "EMAIL", "TELEPHONENUM": "PHONE",
    "STREET": "ADDRESS", "BUILDINGNUM": "ADDRESS", "ZIPCODE": "ADDRESS",
    "SECRET": "SECRET",
}
_ADDRESS = {"STREET", "BUILDINGNUM", "ZIPCODE"}
_PLACE = {"CITY", "PROVINCE"}
# What may sit between two parts of one address: "Via Roma 1, 16100 Genova (GE)".
_JOIN = re.compile(r"[\s,.\-()]{0,4}")
_QUOTES = "\"'`"
_SECRET_LEAD = re.compile(r"_*[:=]")
#: Below this probability a token is not an entity. From the measure in
#: docs_local/PLAN-privacy.md.
THRESHOLD = 0.5
#: Tokens a model reads at once, its own first and last included: what it
#: was trained on, which its tokenizer's truncation says (512 for the
#: fine-tune, 768 for the original); this when it says nothing. A longer
#: piece is read in windows that overlap by _OVERLAP, never cut: the
#: truncation left the end of real pieces unread, one in 22 at 768, one in
#: seven at 512.
WINDOW = 512
_OVERLAP = 64
_VERIFIED = "verified.json"     # file name -> the sha256 it was checked against

_downloads: dict[str, dict] = {}     # model id -> {"running", "done", "error"}
_state_lock = threading.Lock()
#: Seconds unused before the model is dropped: loaded it holds 0.7-0.8 GB,
#: which a node serving its chat model has not to spare, and loading it again
#: takes 4-5 s. Each instance loads its own.
IDLE_S = 600
_loaded: dict[str, tuple] = {}  # id -> (session, tokenizer, labels, input names, window)
_timers: dict[str, threading.Timer] = {}
_run_lock = threading.Lock()


def packages_ok() -> bool:
    try:
        import numpy, onnxruntime, tokenizers  # noqa: F401
    except ImportError:
        return False
    # tokenizers 1.0 gives no character offsets, which the spans are cut
    # with, and has no Tokenizer.encode: install.sh keeps it below 1.
    return hasattr(tokenizers.Tokenizer, "encode")


def model_dir(model_id: str):
    return config.PII_MODELS_DIR / model_id


def ready(model_id: str) -> bool:
    verified = _verified(model_id)
    return all(_have(model_id, name, size, sha256, verified)
               for name, (_, size, sha256) in MODELS[model_id]["files"].items())


def _verified(model_id: str) -> dict:
    try:
        return json.loads((model_dir(model_id) / _VERIFIED).read_text())
    except (OSError, ValueError):
        return {}


def _have(model_id: str, name: str, size: int, sha256: str, verified: dict) -> bool:
    path = model_dir(model_id) / name
    return verified.get(name) == sha256 and path.is_file() and path.stat().st_size == size


def _size(model_id: str) -> int:
    return sum(size for _, size, _ in MODELS[model_id]["files"].values())


def catalog() -> list[dict]:
    """The models with what the page shows of each: its card, whether it
    finds SECRET, its size and its download."""
    with _state_lock:
        downloads = {k: dict(v) for k, v in _downloads.items()}
    return [{"id": model_id, "card": model["card"], "secret": model["secret"],
             "size": _size(model_id), "ready": ready(model_id),
             **downloads.get(model_id, {"running": False, "done": 0, "error": None})}
            for model_id, model in MODELS.items()]


def start_download(model_id: str) -> None:
    """Fetch a model's files in a thread, once; ``catalog()`` follows it."""
    with _state_lock:
        if _downloads.get(model_id, {}).get("running") or ready(model_id):
            return
        _downloads[model_id] = {"running": True, "done": 0, "error": None}
    threading.Thread(target=download, args=(model_id,), daemon=True,
                     name=f"pii-model-download-{model_id}").start()


def download(model_id: str) -> None:
    with _state_lock:
        _downloads.setdefault(model_id, {"running": True, "done": 0, "error": None})
    error = None
    try:
        for name, (url, size, sha256) in MODELS[model_id]["files"].items():
            _fetch(model_id, name, url, size, sha256)
    except Exception as e:      # the network, the disk, a checksum
        log.warning("privacy: %s download failed: %r", model_id, e)
        error = str(e) or repr(e)
    with _state_lock:
        _downloads[model_id].update(running=False, error=error)


def _count(model_id: str, size: int) -> None:
    with _state_lock:
        _downloads[model_id]["done"] += size


def _fetch(model_id: str, name: str, url: str, size: int, sha256: str) -> None:
    folder = model_dir(model_id)
    target = folder / name
    if _have(model_id, name, size, sha256, _verified(model_id)):
        _count(model_id, size)
        return
    folder.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
        while chunk := response.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
            _count(model_id, len(chunk))
    if digest.hexdigest() != sha256:
        part.unlink()
        raise ValueError(f"{name}: checksum mismatch")
    os.replace(part, target)
    verified = _verified(model_id)
    verified[name] = sha256
    _write_verified(folder, verified)


def _write_verified(folder, verified: dict) -> None:
    stamp = folder / (_VERIFIED + ".part")
    stamp.write_text(json.dumps(verified, indent=1))
    os.replace(stamp, folder / _VERIFIED)


def _sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _adopt_old_folder() -> None:
    """Before the catalog the one model sat in cache/models/rizzo-pii. Its
    folder becomes the folder of the model its files are, so nobody fetches
    400 MB again; files that are no model's are deleted (the cache holds
    nothing else). TODO remove in 2027, once every install has run it."""
    old = config.CACHE_DIR / "models" / "rizzo-pii"
    if not old.is_dir():
        return
    try:
        found = {name: _sha256(old / name)
                 for name in ("config.json", "tokenizer.json", MODEL) if (old / name).is_file()}
        for model_id, model in MODELS.items():
            pins = {name: pin[2] for name, pin in model["files"].items()}
            if found.get(MODEL) == pins[MODEL] and not model_dir(model_id).exists():
                _write_verified(old, {n: s for n, s in found.items() if pins[n] == s})
                config.PII_MODELS_DIR.mkdir(parents=True, exist_ok=True)
                os.replace(old, model_dir(model_id))
                log.info("privacy: %s adopted from %s", model_id, old)
                return
        shutil.rmtree(old)
    except OSError as e:
        log.warning("privacy: could not adopt %s: %r", old, e)


_adopt_old_folder()


def _load(model_id: str):
    import onnxruntime
    from tokenizers import Tokenizer
    folder = model_dir(model_id)
    options = onnxruntime.SessionOptions()
    # Half the cores: the turn, the web server and a local model share them.
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    session = onnxruntime.InferenceSession(
        str(folder / MODEL), options, providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    window = (tokenizer.truncation or {}).get("max_length") or WINDOW
    tokenizer.no_truncation()
    tokenizer.no_padding()
    id2label = json.loads((folder / "config.json").read_text())["id2label"]
    labels = [id2label[str(i)] for i in range(len(id2label))]
    return session, tokenizer, labels, {i.name for i in session.get_inputs()}, window


def find(texts: list[str], model_id: str) -> list[list[tuple[str, str]]]:
    """For each text, the (value, kind) pairs a model finds in it. Blocking:
    run it in a thread. Cities and provinces alone come out as PLACE; the
    caller decides whether to keep them. Each model is dropped IDLE_S after
    its own last use: one unticked in Settings goes by itself."""
    with _run_lock:
        if model_id not in _loaded:
            _loaded[model_id] = _load(model_id)
        if model_id in _timers:
            _timers[model_id].cancel()
        timer = _timers[model_id] = threading.Timer(IDLE_S, _drop, (model_id,))
        timer.daemon = True
        timer.start()
        return [_find_one(_loaded[model_id], text) for text in texts]


def _drop(model_id: str) -> None:
    with _run_lock:
        # A find that ran while this timer waited for the lock started another.
        if threading.current_thread() is not _timers.get(model_id):
            return
        del _loaded[model_id], _timers[model_id]
    heap.give_back()


def _find_one(model: tuple, text: str) -> list[tuple[str, str]]:
    session, tokenizer, labels, inputs, window = model
    offsets, probs = token_probs(session, inputs, tokenizer.encode(text), window)
    spans: list[list] = []          # [start, end, label]
    for (start, end), row in zip(offsets, probs):
        best = int(row.argmax())
        label = labels[best]
        if end <= start or label == "O" or row[best] < THRESHOLD:
            continue
        tag, kind = label[:2], label[2:]
        last = spans[-1] if spans else None
        if last and last[2] == kind and (tag == "I-" or start <= last[1] + 1) \
                and not text[last[1]:start].strip():
            last[1] = end
        else:
            spans.append([start, end, kind])
    return _kinds(text, spans)


def token_probs(session, inputs: set, encoding, window: int = WINDOW) -> tuple:
    """The character offsets of the text's tokens and their label
    probabilities, read in windows of ``window`` tokens, each with the model's
    own first and last token. Where two windows overlap a token is taken
    from the one that gives it more context on both sides. The model's
    recipe measures real text with this function (real_text_check.py)."""
    import numpy as np
    ids, special = encoding.ids, encoding.special_tokens_mask
    head = ids[:1] if ids and special[0] else []
    tail = ids[-1:] if len(ids) > len(head) and special[-1] else []
    body = ids[len(head):len(ids) - len(tail)]
    offsets = encoding.offsets[len(head):len(ids) - len(tail)]
    size = window - len(head) - len(tail)
    probs = None
    start = 0
    while body:
        end = min(start + size, len(body))
        window = head + body[start:end] + tail
        feeds = {"input_ids": np.array([window], dtype=np.int64),
                 "attention_mask": np.ones((1, len(window)), dtype=np.int64)}
        logits = session.run(None, {k: v for k, v in feeds.items() if k in inputs})[0][0]
        logits = logits[len(head):len(window) - len(tail)]
        p = np.exp(logits - logits.max(axis=-1, keepdims=True))
        p /= p.sum(axis=-1, keepdims=True)
        if probs is None:
            probs = np.zeros((len(body), p.shape[1]), dtype=p.dtype)
        keep_from = start if start == 0 else start + _OVERLAP // 2
        keep_to = end if end == len(body) else end - _OVERLAP // 2
        probs[keep_from:keep_to] = p[keep_from - start:keep_to - start]
        if end == len(body):
            break
        start = end - _OVERLAP
    return offsets, probs if probs is not None else []


def _kinds(text: str, spans: list[list]) -> list[tuple[str, str]]:
    """The spans as (value, kind): the parts of one address joined, a city
    inside an address part of it, the labels left out dropped."""
    merged: list[list] = []
    for start, end, label in spans:
        last = merged[-1] if merged else None
        if last and (last[2] in _ADDRESS or label in _ADDRESS) \
                and {last[2], label} <= _ADDRESS | _PLACE \
                and _JOIN.fullmatch(text[last[1]:start]):
            last[1], last[2] = end, "STREET"
        else:
            merged.append([start, end, label])
    out = []
    for start, end, label in merged:
        if label == "SECRET":
            start, end = _secret_bounds(text, start, end)
            value = text[start:end]
        else:
            value = text[start:end].strip(" \t\n,.;:()[]'\"")
        if label in KINDS and value:
            out.append((value, KINDS[label]))
    return out


def _secret_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    """A SECRET span cut to its value. The model labels whole tokens, and a
    token can hold what sits beside a secret: the ``=`` or ``:`` after its
    label, a quote, the comma of the sentence, the ``@host`` after the
    password of a URL. The generic strip would cut a password's own last
    character (``Sunshine2023.``) and leave a closing quote it does not list.
    Same cut as ``trim_secret`` in the model's recipe, the one its scores
    were measured with."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    lead = _SECRET_LEAD.match(text, start, end)
    if lead and lead.end() < end:
        start = lead.end()
    line = text.rfind("\n", 0, start) + 1
    if "://" in text[line:start] and "@" in text[start:end]:
        end = text.index("@", start, end)
    if end - start > 1 and text[start] in _QUOTES:
        if text[end - 1] == text[start]:
            start, end = start + 1, end - 1
        elif end < len(text) and text[end] == text[start]:
            start += 1
    elif end - start > 1 and text[end - 1] in _QUOTES and start > 0 \
            and text[start - 1] == text[end - 1]:
        end -= 1
    if end - start > 1 and text[end - 1] in ",;" and (end == len(text) or text[end].isspace()):
        end -= 1
    return start, end


if __name__ == "__main__":
    # install.sh, as the service user so the files land in its MYAGENT_HOME.
    # --refresh, on every install: the models ticked in Settings -> Privacy
    # whose files do not match the pin. --download, when the user says yes:
    # the same, or the default if none is ticked.
    import sys
    from app.engine import privacy
    if sys.argv[1:] not in (["--download"], ["--refresh"]):
        sys.exit("usage: python -m app.engine.pii_ner --download | --refresh")
    wanted = [d for d in privacy.load()["detectors"] if d in MODELS]
    if not wanted and sys.argv[1] == "--download":
        wanted = [DEFAULT]
    failed = []
    for model_id in (m for m in wanted if not ready(m)):
        # flush: during an update install.sh's output goes to a file, and the
        # page showing it would sit on the line before for the whole download.
        print(f"  Fetching {model_id} ({_size(model_id) // 1_000_000} MB) ...", flush=True)
        download(model_id)
        if not ready(model_id):
            failed.append(f"{model_id}: {_downloads[model_id]['error']}")
    sys.exit(f"  Download failed: {'; '.join(failed)}" if failed else 0)
