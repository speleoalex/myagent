"""Privacy of a turn: what leaves for a model, and what a chat leaves behind.

Two features, one shared piece:

* masking (docs/PRIVACY.md): personal data in a payload is replaced by
  placeholders on its way to a model whose ``ModelConfig.masking`` (or the
  chat's shield) says so, and put back in the answer. Only the wire changes:
  sessions, memory, logs and tools keep the real values. The finding and the
  swapping are app.engine.masking; this module decides and gathers.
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

import logging
import re
from contextvars import ContextVar
from dataclasses import dataclass

from app import config
from app.engine import masking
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
    ``always`` wins, then the chat's shield if touched, then the model."""
    flag = getattr(model_config, "masking", "off")
    if flag == "always":
        return True
    chosen = shield()
    return chosen if chosen is not None else flag == "on"


# ------------------------------------------------------------- the settings

def _defaults() -> dict:
    # The address book is on by default: whoever filled it named exactly the
    # people a conversation is about.
    return {"dictionary": [], "contacts": True}


def load() -> dict:
    data = read_json(config.PRIVACY_FILE) if config.PRIVACY_FILE.exists() else None
    out = _defaults()
    if isinstance(data, dict):
        out["contacts"] = bool(data.get("contacts", True))
        out["dictionary"] = [e for e in data.get("dictionary") or []
                             if isinstance(e, dict) and e.get("text")]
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
    return {"text": text, "kind": kind}


def save(data: dict) -> dict:
    out = {"contacts": bool(data.get("contacts", True)),
           "dictionary": [check_entry(e) for e in data.get("dictionary") or []]}
    config.PRIVACY_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_json(config.PRIVACY_FILE, out, mode=0o600)
    return out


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


def recognizer() -> masking.Recognizer:
    """What to look for now. Rebuilt only when a source changed: the sources
    are read on every masked call, the patterns compiled once per change."""
    global _cache
    settings = load()
    entries = [(e["text"], e["kind"]) for e in settings["dictionary"]]
    ids: list[str] = []
    if settings["contacts"]:
        plugin = _connectors()
        entries += [(name, "NAME") for name in plugin.get("names") or [] if name]
        ids = [i for i in plugin.get("ids") or [] if i]
    secrets = _secrets()
    key = (tuple(secrets), tuple(entries), tuple(ids))
    if _cache is None or _cache[0] != key:
        _cache = (key, masking.Recognizer(secrets, entries, ids))
    return _cache[1]


# ------------------------------------------------------------------ the wire

def mask_call(model_config, messages: list[dict], tools: list[dict] | None):
    """``None`` when this call goes out as it is (nothing read, nothing
    scanned: with masking off a call is byte for byte what it was), else
    ``(messages, tools, unmasker)``."""
    if not masks(model_config):
        return None
    return masking.mask(messages, tools, recognizer())


def preview(text: str) -> dict:
    """What ``text`` would look like on its way to a masked model: the Try
    box of the Privacy settings."""
    masker = masking.Masker(recognizer())
    masker.reserve(text)
    return {"text": masker.text(text), "count": len(masker.reverse)}
