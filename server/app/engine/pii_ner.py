"""rizzo-pii-0.3B in this process: the "ner" method of app.engine.pii_detect.

A token classifier for personal data in Italian text (MIT, ModernBERT), run
with onnxruntime and the tokenizers package, no torch. Its files are pinned
and checked by sha256 while they download into config.PII_MODEL_DIR. Nothing
is fetched unless the method is chosen in Settings -> Privacy or install.sh is
told to (``--download`` below).

The model is a dynamic int8 quantization of the revision's onnx/model.onnx,
published once as a release asset of MyAgent: the same findings as the
1.2 GB original on our measure, 2-3 times faster, a quarter of the download.
Quantizing needs the onnx package and about 6 GB of memory, which a small
node has not; the result is deterministic, so a new REVISION means quantizing
once (onnxruntime.quantization.quantize_dynamic, weight_type QInt8) and
publishing a new asset. The release notes hold the command and the license.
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

REPO = "rizzoaiacademy/rizzo-pii-0.3B"
REVISION = "c21b36ac2784f837737a408be9f5273ea48847e4"
_HF = f"https://huggingface.co/{REPO}/resolve/{REVISION}/"
_RELEASE = ("https://github.com/speleoalex/myagent/releases/download/"
            "rizzo-pii-0.3B-int8-c21b36a/rizzo-pii-0.3B-int8.onnx")
MODEL = "model.int8.onnx"
#: file in PII_MODEL_DIR -> (url, bytes, sha256)
FILES = {
    "config.json": (_HF + "config.json", 3137,
                    "6b9d5bdd4a194d40fb40c53fdc302e225514cd7940d97f657c4082454ee7e91b"),
    "tokenizer.json": (_HF + "tokenizer.json", 34363286,
                       "a0ab5772a8c5450f45a66c95985d6df2205bf09449ba7ff7bb46de034eaa118a"),
    MODEL: (_RELEASE, 308531918,
            "2da2495b040f9df58941fb0443df5207384b02c695c2f2375db3a1b9ac2817d4"),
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
}
_ADDRESS = {"STREET", "BUILDINGNUM", "ZIPCODE"}
_PLACE = {"CITY", "PROVINCE"}
# What may sit between two parts of one address: "Via Roma 1, 16100 Genova (GE)".
_JOIN = re.compile(r"[\s,.\-()]{0,4}")
#: Below this probability a token is not an entity. From the measure in
#: docs_local/PLAN-privacy.md.
THRESHOLD = 0.5
MAX_TOKENS = 8192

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
    return all((config.PII_MODEL_DIR / name).is_file()
               and (config.PII_MODEL_DIR / name).stat().st_size == size
               for name, (_, size, _) in FILES.items())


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
    if target.is_file() and target.stat().st_size == size:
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
    import numpy as np
    session, tokenizer, labels, inputs = _model
    encoding = tokenizer.encode(text)
    ids = encoding.ids[:MAX_TOKENS]
    feeds = {"input_ids": np.array([ids], dtype=np.int64),
             "attention_mask": np.ones((1, len(ids)), dtype=np.int64)}
    logits = session.run(None, {k: v for k, v in feeds.items() if k in inputs})[0][0]
    probs = np.exp(logits - logits.max(axis=-1, keepdims=True))
    probs /= probs.sum(axis=-1, keepdims=True)
    spans: list[list] = []          # [start, end, label]
    for (start, end), row in zip(encoding.offsets[:len(ids)], probs):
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
        value = text[start:end].strip(" \t\n,.;:()[]'\"")
        if label in KINDS and value:
            out.append((value, KINDS[label]))
    return out


if __name__ == "__main__":
    # install.sh: ``python -m app.engine.pii_ner --download``, as the
    # service user so the files land in its MYAGENT_HOME.
    import sys
    if sys.argv[1:] != ["--download"]:
        sys.exit("usage: python -m app.engine.pii_ner --download")
    print(f"  Fetching {REPO} ({SIZE // 1_000_000} MB) ...")
    download()
    sys.exit(0 if ready() else f"  Download failed: {status()['error']}")
