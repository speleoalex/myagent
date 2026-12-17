"""Model providers, one module each.

A provider is a ``Provider`` subclass (see ``base``) in a module of this
package that exposes its instance as ``PROVIDER``. Adding one means adding that
module, nothing else: this package finds it, and every caller (LLMProvider,
model_probe, the models router, the model form) asks here.
"""
from __future__ import annotations

import importlib
import pkgutil

from app.engine.providers.base import Provider

# What an unknown name gets: any server copying the OpenAI API is this.
GENERIC = "openai"


def _discover() -> dict[str, Provider]:
    found: dict[str, Provider] = {}
    for module in pkgutil.iter_modules(__path__):
        provider = getattr(importlib.import_module(f"{__name__}.{module.name}"),
                           "PROVIDER", None)
        if isinstance(provider, Provider):
            found[provider.name] = provider
    return found


_PROVIDERS = _discover()


def listed() -> list[Provider]:
    """Every provider, in the order the model form offers them: the servers
    the user runs first, a command last."""
    return sorted(_PROVIDERS.values(), key=lambda p: (not p.local, p.command, p.name))


def get(name: str | None) -> Provider:
    """The provider called `name`, or the generic OpenAI-compatible one (which
    is not local: an unknown name never passes for a server the user runs)."""
    return _PROVIDERS.get(name or "") or _PROVIDERS[GENERIC]
