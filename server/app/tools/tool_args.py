"""Tool arguments as a model writes them: words that mean "omitted", lists
written as one string, an id left out in favour of the configured one."""

from __future__ import annotations

import re


# Values a model types when the schema says "omit this to use the default" — it
# helpfully writes the word instead of leaving the argument out. Observed live:
# a wake passed binding_id="default", which is truthy, so it beat the agent's
# configured target and the send failed with 409 Binding is not running. Treating
# these as "not supplied" is safe: none of them is a plausible binding or chat id.
# "user" and friends belong here for the same reason: the schema says the target
# is the user's chat, so a model writes the word. It is never a valid chat id, and
# one seed agent shipped with a configured target of "user", which failed at send.
# NOT in this set: "all", which is now a recipient (broadcast).
PLACEHOLDER_ARGS = frozenset({
    "default", "none", "null", "nil", "undefined", "n/a", "na", "-", "...",
    "binding_id", "chat_id", "<binding_id>", "<chat_id>",
    "user", "utente", "me", "the user", "<user>", "user_id",
})


def or_configured(supplied, configured: str | None) -> str:
    """An explicitly supplied id, else the agent's configured one."""
    value = str(supplied or "").strip()
    if value.lower() in PLACEHOLDER_ARGS:
        value = ""
    return value or (configured or "")


def split_chat_ids(raw) -> list[str]:
    """One or more chat ids, from a comma/semicolon/whitespace-separated string.

    A single field holding several recipients is the natural thing for a user to
    write, and it MUST be split before it reaches the transport — see the note in
    notify_user_handler about Telegram silently delivering only to the first.
    Order is preserved and duplicates dropped, so the same chat is never messaged
    twice in one call."""
    parts = [p.strip() for p in re.split(r"[,;\s]+", str(raw or ""))]
    out, seen = [], set()
    for p in parts:
        if p and p.lower() not in PLACEHOLDER_ARGS and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def split_list(raw) -> list[str]:
    """An array argument — ``attachments``, ``to``, the configured
    ``notify_to`` — as a list of strings.

    A JSON array is the schema; a small model writing a text-based tool call
    also produces one string with newlines or commas, and the file names it
    quotes come straight from file_write's output. Whitespace INSIDE a value is
    kept (no split on spaces, unlike split_chat_ids): "Alessandro Vernassa"
    is one person and "my report.pdf" one file."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        items = [str(x) for x in raw]
    else:
        text = str(raw).strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1]
        items = re.split(r"[\n,;]+", text)
    out, seen = [], set()
    for one in items:
        one = one.strip().strip("\"'")
        if one and one.lower() not in PLACEHOLDER_ARGS and one not in seen:
            seen.add(one)
            out.append(one)
    return out
