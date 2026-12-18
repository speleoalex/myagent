"""Who a notification goes to, as the connectors plugin knows it: the address
book, a person's name resolved to chats, the running bot of a binding."""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


# A guard against a runaway list, not a design limit: the same number the
# executor shows as the address book enum (_NOTIFY_TARGETS_MAX). A broadcast
# ("all") is one name here, so it is not counted against it.
MAX_NOTIFY_RECIPIENTS = 20


def connector_for(state, binding_id: str):
    """The running connector for a binding, or a message explaining why not.

    Returns ``(connector, error)``. The plugin may not be installed at all —
    which is a normal configuration, not a crash — so this has to read as an
    instruction to the model rather than a traceback.
    """
    services = getattr(state, "connectors", None) if state is not None else None
    if services is None:
        return None, ("ERROR: the connectors plugin is not installed on this "
                      "server, so there is no messaging channel to notify.")
    connector = services.manager.get_connector(binding_id)
    if connector is None:
        return None, (f"ERROR: binding '{binding_id}' is not running. Check that "
                      f"it exists, is enabled and has a valid token.")
    return connector, ""


def notify_targets(state) -> dict:
    """The address book, shaped for a tool schema: ``{contacts, channels, broadcast}``.

    Empty when the connectors plugin is absent — which is a normal installation,
    so this degrades to "no enum" instead of raising: it runs while a turn's tool
    definitions are being built, and nothing there may take the turn down. Read at
    call time because the plugin registers itself into app state later.
    """
    services = getattr(state, "connectors", None) if state is not None else None
    provider = getattr(services, "notify_targets", None) if services is not None else None
    if provider is None:
        return {}
    try:
        return provider() or {}
    except Exception as e:
        log.warning("notify_user: could not read the address book: %s", e)
        return {}


def resolve_by_name(state, to: str, channel: str, binding_id: str = "",
                    agent_id: str = ""):
    """Ask the connectors plugin to turn a person's name into recipients.

    Returns ``(binding_id, recipients, note, error)``. The plugin owns the address
    book and the channel labels, so the resolution lives there; this only bridges
    it to the tool's arguments. ``binding_id`` (a bot the caller asked for, if
    any) and ``agent_id`` (the caller) are passed IN as well: with several bots
    they are what the plugin picks one by.
    """
    services = getattr(state, "connectors", None) if state is not None else None
    if services is None:
        return "", [], "", ("ERROR: the connectors plugin is not installed on this "
                            "server, so there is no messaging channel to notify.")
    resolver = getattr(services, "resolve_recipients", None)
    if resolver is None:
        return "", [], "", ("ERROR: this connectors plugin cannot look recipients up "
                            "by name. Update the plugin.")
    try:
        result = resolver(to, channel, binding_id, agent_id)
    except TypeError:
        # A plugin predating agent_id: core and plugin are installed separately,
        # so degrade rather than crash. A TypeError raised inside the resolver
        # still surfaces — the retry raises it again.
        result = resolver(to, channel, binding_id)
    found, error, *rest = result
    note = rest[0] if rest else ""
    if error or not found:
        return "", [], "", f"ERROR: {error or 'no recipient resolved'}"
    return found[0].binding_id, list(found), note, ""


def resolve_names(state, names: list[str], channel: str, binding_id: str,
                  agent_id: str = "", partial: bool = True):
    """Several names through the resolver: ``(targets, note, error)``, each
    target ``(binding_id, chat_id, display)``.

    Each target keeps the bot ITS name resolved to. One bot for the whole list
    — the last one resolved, as this used to keep — sent "Alessandro, Mario"
    through Mario's mail bot when Alessandro lives on Telegram.

    ``partial`` is for the agent's configured ``notify_to``: what resolves is
    delivered and what does not is NAMED in the note — the treatment
    ``_broadcast`` gives a contact with no handle — because nobody in the turn
    can fix a configuration. A ``to`` the model wrote is all-or-nothing
    instead: the model CAN fix it, and "sent to Mario" with Lucia unknown is
    the sentence a small model reports as "done". Only when nothing resolves
    is a partial list an error, the resolver's own, which lists who exists.
    """
    targets, unknown, notes, first_error = [], [], [], ""
    for one in names:
        _, found, note, error = resolve_by_name(
            state, one, channel, binding_id, agent_id)
        if error:
            if not partial:
                return [], "", error
            first_error = first_error or error
            unknown.append(one)
            continue
        targets += [(r.binding_id, r.chat_id, r.display) for r in found]
        if note:
            notes.append(note)
    if not targets:
        return [], "", first_error
    if unknown:
        notes.append(f"the agent's configured target names nobody reachable: "
                     f"{', '.join(unknown)}")
    return targets, "; ".join(notes), ""
