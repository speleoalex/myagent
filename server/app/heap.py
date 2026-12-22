"""Memory of a dropped model, given back to the system."""
from __future__ import annotations

import ctypes


def give_back() -> None:
    """Call after dropping a model loaded in this process (rizzo-pii, a Piper
    voice). glibc keeps what they freed in the process heap: dropping
    rizzo-pii alone gave back a third of what it held, malloc_trim all of it.
    Without malloc_trim (macOS, musl) there is nothing to do."""
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (AttributeError, OSError, TypeError):
        pass
