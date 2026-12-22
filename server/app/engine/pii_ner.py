"""rizzo-pii in this process: the "ner" method of app.engine.pii_detect.

A token classifier for personal data in Italian text (MIT, ModernBERT), run
with onnxruntime and the tokenizers package, no torch. Its files are pinned
and checked by sha256 while they download into config.PII_MODEL_DIR, and a
file counts as there only if verified.json says it matched today's pin: a new
pin can keep a file's size (the tokenizer did) and must still fetch it again.
Nothing is fetched unless the method is chosen in Settings -> Privacy or
install.sh is told to (``--download`` below).

The model is rizzo-pii-0.3B with one tag more, SECRET (passwords, PINs, API
keys, tokens): a fine-tune of ours, published on Hugging Face with its recipe
until the official model has an equivalent tag. Its 22 other tags were
trained to give what the original gives. The file downloaded is its int8
quantization (onnx/model.int8.onnx in the same repository), the one the
model card's scores on real text were measured with.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import urllib.request

from app import config, heap

log = logging.getLogger(__name__)

REPO = "speleoalex/rizzo-pii-0.3B-secret"
REVISION = "e4d2a98e3fac5746704598716622dbf553f90691"
_HF = f"https://huggingface.co/{REPO}/resolve/{REVISION}/"
MODEL = "model.int8.onnx"
#: file in PII_MODEL_DIR -> (url, bytes, sha256)
FILES = {
    "config.json": (_HF + "config.json", 3945,
                    "f6bf17ab591152ca531616b3e8120c5f165f8a72612d303fbf000e4b469b1ca3"),
    "tokenizer.json": (_HF + "tokenizer.json", 34363286,
                       "f34b44a6dc8a0eef651bfa10e8325057530152606a69d9c3b6ae02efb1558f0a"),
    MODEL: (_HF + "onnx/model.int8.onnx", 371227928,
            "c9ff5f02d31648e4e5715c91ba435eab2c08d4daa30860162fb509dda8f6e803"),
}
SIZE = sum(size for _, size, _ in FILES.values())

#: rizzo-pii's labels as masking kinds. DATE, TIME, AGE, AMOUNT and GENDER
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
#: Tokens the model reads at once, its own first and last included: what it
#: was trained on. A longer piece is read in windows that overlap by
#: _OVERLAP, never cut: the tokenizer's own truncation left the end of real
#: pieces unread, one in 22 at the original's 768 tokens, one in seven at 512.
WINDOW = 512
_OVERLAP = 64
_VERIFIED = "verified.json"     # file name -> the sha256 it was checked against

_state = {"running": False, "done": 0, "error": None}
_state_lock = threading.Lock()
#: Seconds unused before the model is dropped: loaded it holds 0.7-0.8 GB,
#: which a node serving its chat model has not to spare, and loading it again
#: takes 4-5 s. Each instance loads its own.
IDLE_S = 600
_model = None                   # (session, tokenizer, labels, input names)
_run_lock = threading.Lock()
_idle_timer: threading.Timer | None = None


def packages_ok() -> bool:
    try:
        import numpy, onnxruntime, tokenizers  # noqa: F401
    except ImportError:
        return False
    # tokenizers 1.0 gives no character offsets, which the spans are cut
    # with, and has no Tokenizer.encode: install.sh keeps it below 1.
    return hasattr(tokenizers.Tokenizer, "encode")


def ready() -> bool:
    verified = _verified()
    return all(_have(name, size, sha256, verified) for name, (_, size, sha256) in FILES.items())


def _verified() -> dict:
    try:
        return json.loads((config.PII_MODEL_DIR / _VERIFIED).read_text())
    except (OSError, ValueError):
        return {}


def _have(name: str, size: int, sha256: str, verified: dict) -> bool:
    path = config.PII_MODEL_DIR / name
    return verified.get(name) == sha256 and path.is_file() and path.stat().st_size == size


def status() -> dict:
    with _state_lock:
        state = dict(_state)
    return {"packages": packages_ok(), "ready": ready(), "size": SIZE, **state}


def start_download() -> None:
    """Fetch the files in a thread, once; ``status()`` follows it."""
    with _state_lock:
        if _state["running"] or ready():
            return
        _state.update(running=True, done=0, error=None)
    threading.Thread(target=download, daemon=True, name="pii-model-download").start()


def download() -> None:
    error = None
    try:
        for name, (url, size, sha256) in FILES.items():
            _fetch(name, url, size, sha256)
    except Exception as e:      # the network, the disk, a checksum
        log.warning("privacy: rizzo-pii download failed: %r", e)
        error = str(e) or repr(e)
    with _state_lock:
        _state.update(running=False, error=error)


def _fetch(name: str, url: str, size: int, sha256: str) -> None:
    target = config.PII_MODEL_DIR / name
    if _have(name, size, sha256, _verified()):
        with _state_lock:
            _state["done"] += size
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
        while chunk := response.read(1 << 20):
            digest.update(chunk)
            out.write(chunk)
            with _state_lock:
                _state["done"] += len(chunk)
    if digest.hexdigest() != sha256:
        part.unlink()
        raise ValueError(f"{name}: checksum mismatch")
    os.replace(part, target)
    verified = _verified()
    verified[name] = sha256
    stamp = config.PII_MODEL_DIR / (_VERIFIED + ".part")
    stamp.write_text(json.dumps(verified, indent=1))
    os.replace(stamp, config.PII_MODEL_DIR / _VERIFIED)


def _load():
    import onnxruntime
    from tokenizers import Tokenizer
    options = onnxruntime.SessionOptions()
    # Half the cores: the turn, the web server and a local model share them.
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    session = onnxruntime.InferenceSession(
        str(config.PII_MODEL_DIR / MODEL), options,
        providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(config.PII_MODEL_DIR / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    id2label = json.loads((config.PII_MODEL_DIR / "config.json").read_text())["id2label"]
    labels = [id2label[str(i)] for i in range(len(id2label))]
    return session, tokenizer, labels, {i.name for i in session.get_inputs()}


def find(texts: list[str]) -> list[list[tuple[str, str]]]:
    """For each text, the (value, kind) pairs found in it. Blocking: run it
    in a thread. Cities and provinces alone come out as PLACE; the caller
    decides whether to keep them."""
    global _model, _idle_timer
    with _run_lock:
        if _model is None:
            _model = _load()
        if _idle_timer is not None:
            _idle_timer.cancel()
        _idle_timer = threading.Timer(IDLE_S, _drop)
        _idle_timer.daemon = True
        _idle_timer.start()
        return [_find_one(text) for text in texts]


def _drop() -> None:
    global _model
    with _run_lock:
        # A find that ran while this timer waited for the lock started another.
        if threading.current_thread() is not _idle_timer:
            return
        _model = None
    heap.give_back()


def _find_one(text: str) -> list[tuple[str, str]]:
    session, tokenizer, labels, inputs = _model
    offsets, probs = token_probs(session, inputs, tokenizer.encode(text))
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


def token_probs(session, inputs: set, encoding) -> tuple:
    """The character offsets of the text's tokens and their label
    probabilities, read in windows of WINDOW tokens, each with the model's
    own first and last token. Where two windows overlap a token is taken
    from the one that gives it more context on both sides. The model's
    recipe measures real text with this function (real_text_check.py)."""
    import numpy as np
    ids, special = encoding.ids, encoding.special_tokens_mask
    head = ids[:1] if ids and special[0] else []
    tail = ids[-1:] if len(ids) > len(head) and special[-1] else []
    body = ids[len(head):len(ids) - len(tail)]
    offsets = encoding.offsets[len(head):len(ids) - len(tail)]
    size = WINDOW - len(head) - len(tail)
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
    # install.sh: ``python -m app.engine.pii_ner --download``, as the
    # service user so the files land in its MYAGENT_HOME.
    import sys
    if sys.argv[1:] != ["--download"]:
        sys.exit("usage: python -m app.engine.pii_ner --download")
    if ready():
        sys.exit(0)
    print(f"  Fetching {REPO} ({SIZE // 1_000_000} MB) ...")
    download()
    sys.exit(0 if ready() else f"  Download failed: {status()['error']}")
