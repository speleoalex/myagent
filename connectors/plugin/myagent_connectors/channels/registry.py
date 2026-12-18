"""Channel discovery — the pluggable part of the plugin.

A channel is a directory beside this file holding a ``channel.json`` manifest and
the module it names:

    channels/<type>/
        channel.json     {"type","label","module","class","hints":{…},"labels":{…},
                          "handle":{…},"url":{…},"device":{…},"inbound",
                          "settings":[…],"sections":[…],"icon":"bi-…","guide":{…}}
        channel.py       a BaseConnector subclass
        requirements.txt optional, installed by connectors/install.sh

Two layers are scanned, the second winning by channel type: the channels
bundled beside this file, and the user's own in ``config.USER_CHANNELS_DIR``
(``~/myagent/connectors/channels/``), where the Channels page installs them. A
bundled channel can therefore be replaced without touching the plugin's code,
and an installed one survives the plugin's reinstall.

Channels are **discovered, not imported by name**: nothing in the shared code
mentions a specific transport, so adding one is dropping in a folder. The manifest
carries what the rest of the system needs without importing the module — the label
and hint keys the UI renders, and the shape of a per-person handle
(``Contact.handles[<type>]``), which is what lets an agent be told "message
Alessandro on Telegram".

Failure handling mirrors the server's plugin loader (``server/app/plugins.py``):
a channel that cannot be loaded — a missing dependency, a malformed manifest — is
skipped with a warning and **reported** with its error rather than hidden, and it
never takes the plugin down with it.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

from myagent_connectors import config
from myagent_connectors.channels.base import BaseConnector
from myagent_connectors.core import CoreClient
from myagent_connectors.models import Binding
from myagent_connectors.storage import GrantStore

log = logging.getLogger("connectors.registry")

CHANNELS_DIR = Path(__file__).resolve().parent

# Prefix for the synthetic module names channels are registered under, so a
# channel folder cannot shadow a real dependency in sys.modules.
_MODULE_PREFIX = "myagent_connectors_channel_"


@dataclass
class Channel:
    """One discovered channel: its manifest, plus the class when it loaded."""

    type: str
    label: str = ""
    hints: dict = field(default_factory=dict)
    # Per-field LABEL overrides (i18n keys), for channels whose credential is
    # not what the generic form calls it: a Telegram "bot token" and a device's
    # shared key sit in the same field and must not share a name.
    labels: dict = field(default_factory=dict)
    handle: dict = field(default_factory=dict)
    # Shape of Binding.url for channels where WE call the device (the
    # placeholder `example`, and `required`). Missing/empty = the UI hides
    # the URL field.
    url: dict = field(default_factory=dict)
    # Declares that the far end is a DEVICE. `config` and `voices`: it holds
    # its own settings, which /bindings/{id}/device can read and write (flags
    # rather than a form schema: the UI renders whatever the device's own
    # answer contains, so no channel type is named anywhere). `agents`: the
    # binding names the agents that get its tools (Binding.agents).
    device: dict = field(default_factory=dict)
    # False when nothing ever writes in (a Device channel only offers tools):
    # the form then asks for no agent that answers.
    inbound: bool = True
    # Extra, NON-secret, per-binding settings the channel needs and the shared
    # form knows nothing about (a mail server and port, a protocol choice). A
    # list of field descriptors — {"key","type","label","hint","default",
    # "options","section","when","required"} — that the UI renders
    # generically and stores as Binding.settings; the connector reads them
    # back. `section` files the field under one of `sections` below, `when`
    # ({"protocol": "imap"}) hides it unless another field has that value,
    # `required` is enforced by the form on visible fields only. The secret
    # still goes in Binding.token, so the manager's "enabled and has a token"
    # gate holds.
    settings: list = field(default_factory=list)
    # How the settings form is GROUPED: [{"id","label","hint","tests":[{"id",
    # "label"}]}]. Each section is a titled fieldset; its `tests` become
    # buttons that call verify(check=<id>) — so a mail channel can prove its
    # incoming and its outgoing server one at a time, next to their fields.
    # Absent = one untitled group and the single generic Test button.
    sections: list = field(default_factory=list)
    # Bootstrap-icon class shown on the channel's type card in the form
    # ("bi-telegram"). Cosmetic: the UI falls back to a generic plug.
    icon: str = ""
    # Step-by-step setup instructions rendered ABOVE the credential fields when
    # a binding is being created: {"title": i18n key, "steps": [i18n keys],
    # "links": {"BotFather": "https://t.me/BotFather"}}. Each step text may
    # embed "{BotFather}" and gets it back as a link. Kept in the manifest
    # because the steps are the transport's business — the shared form knows
    # nothing about BotFather, and a channel without a guide shows none.
    guide: dict = field(default_factory=dict)
    # The channel's OWN translations, {"en": {key: text}, "it": {...}}, for the
    # i18n keys its manifest uses. The bundled channels keep theirs in the
    # core's dictionaries; an installed one cannot add to those, so it brings
    # them here and the UI merges them (never over an existing key).
    i18n: dict = field(default_factory=dict)
    version: str = ""
    # "bundled" or "user": which layer it was found in. Only a user channel
    # can be removed from the UI.
    layer: str = "bundled"
    connector: type[BaseConnector] | None = None
    error: str = ""

    @property
    def loaded(self) -> bool:
        return self.connector is not None

    def info(self) -> dict:
        """What the UI needs: how to name the channel, which hint keys to show,
        and how to label a person's handle on it (``handle.label`` may be an
        i18n key — the UI translates it and falls back to the raw text)."""
        return {
            "type": self.type,
            "label": self.label or self.type,
            "hints": self.hints,
            "labels": self.labels,
            "handle": self.handle,
            # None, not {}: the UI gates the URL field on this being truthy,
            # and an empty JS object is truthy.
            "url": self.url or None,
            "device": self.device or None,
            "inbound": self.inbound,
            "settings": self.settings or None,
            "sections": self.sections or None,
            "icon": self.icon,
            "guide": self.guide or None,
            "i18n": self.i18n or None,
            "version": self.version,
            "layer": self.layer,
            "loaded": self.loaded,
            "error": self.error,
        }


_channels: dict[str, Channel] = {}


def _enabled(name: str) -> bool:
    """Folders skipped on purpose. The ``.disabled`` suffix is the documented way
    to park a channel without deleting it, so it has to actually disable it."""
    return not (name.startswith((".", "_")) or name.endswith(".disabled"))


def _load_one(directory: Path) -> Channel:
    manifest = directory / "channel.json"
    try:
        meta = json.loads(manifest.read_text())
    except Exception as e:
        return Channel(type=directory.name, error=f"{type(e).__name__}: {e}")

    channel = Channel(
        type=meta.get("type") or directory.name,
        label=meta.get("label", ""),
        hints=meta.get("hints") or {},
        labels=meta.get("labels") or {},
        handle=meta.get("handle") or {},
        url=meta.get("url") or {},
        device=meta.get("device") or {},
        inbound=meta.get("inbound", True) is not False,
        settings=meta.get("settings") or [],
        sections=meta.get("sections") or [],
        icon=meta.get("icon", ""),
        guide=meta.get("guide") or {},
        i18n=meta.get("i18n") or {},
        version=str(meta.get("version") or ""),
    )
    try:
        entry = directory / (meta.get("module") or "channel.py")
        spec = importlib.util.spec_from_file_location(
            f"{_MODULE_PREFIX}{channel.type}", entry
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load {entry}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        cls = getattr(module, meta.get("class") or "", None)
        if not (isinstance(cls, type) and issubclass(cls, BaseConnector)):
            raise AttributeError(
                f"{entry.name} has no BaseConnector subclass named "
                f"{meta.get('class')!r}"
            )
        channel.connector = cls
    except Exception as e:
        channel.error = f"{type(e).__name__}: {e}"
        log.warning("Channel '%s' not loaded: %s", channel.type, channel.error)
        log.debug("Channel '%s' traceback", channel.type, exc_info=True)
    return channel


def discover(refresh: bool = False) -> dict[str, Channel]:
    """Scan for channels once and remember the result. ``refresh`` scans again:
    what makes a channel installed from the UI usable without a restart (a
    channel mounts no routes, unlike a plugin)."""
    global _channels
    if _channels and not refresh:
        return _channels
    found: dict[str, Channel] = {}
    for layer, root in (("bundled", CHANNELS_DIR), ("user", config.USER_CHANNELS_DIR)):
        if not root.is_dir():
            continue
        for directory in sorted(root.iterdir()):
            if not directory.is_dir() or not _enabled(directory.name):
                continue
            if not (directory / "channel.json").is_file():
                continue
            channel = _load_one(directory)
            channel.layer = layer
            found[channel.type] = channel  # the user layer is scanned last: it wins
    # Swapped in one assignment: a refresh runs while requests read the registry.
    _channels = found
    if _channels:
        log.info("Channels: %s", ", ".join(
            f"{c.type}{'' if c.loaded else ' (FAILED)'}" for c in _channels.values()
        ))
    return _channels


def available_types() -> list[dict]:
    """The channels the UI may offer, manifest included. Only loaded ones: a
    broken channel must not be selectable in the bot form."""
    return [c.info() for c in discover().values() if c.loaded]


def all_channels() -> list[dict]:
    """Every discovered channel, broken ones included — for the status endpoint."""
    return [c.info() for c in discover().values()]


def get_channel(channel_type: str) -> Channel | None:
    return discover().get(channel_type)


def resolve_type(name: str) -> str:
    """Map what a human wrote ("telegram", "Telegram") to a channel type.

    Needed because an agent is told *"send it via Telegram"*: the label is what
    the user says, the type is what the data uses."""
    wanted = (name or "").strip().lower()
    if not wanted:
        return ""
    for channel in discover().values():
        if wanted in (channel.type.lower(), (channel.label or "").lower()):
            return channel.type
    return ""


def create_connector(binding: Binding, client: CoreClient,
                     grants: GrantStore) -> BaseConnector:
    channel = get_channel(binding.type)
    if channel is None:
        raise ValueError(f"Unknown connector type: {binding.type}")
    if not channel.loaded:
        raise ValueError(
            f"Channel '{binding.type}' is installed but failed to load: {channel.error}"
        )
    return channel.connector(binding, client, grants)
