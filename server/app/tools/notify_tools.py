"""notify_user: a message, with a subject and files, to people through the
bots of the connectors plugin. One send per chat, never the same text twice in
a turn, each appended to the chat's own conversation. notify_agent_owner sends
through it too."""

from __future__ import annotations

import asyncio
import logging

from app.storage.channel_sessions import held_by_caller
from app.storage.sessions import now_iso
from app.tools.notify_attachments import CLAIMS_ATTACHMENT, resolve_notify_files
from app.tools.notify_recipients import (MAX_NOTIFY_RECIPIENTS, connector_for,
                                         resolve_by_name, resolve_names)
from app.tools.tool_args import PLACEHOLDER_ARGS, or_configured, split_chat_ids, split_list

log = logging.getLogger(__name__)


async def _deliver(connector, chat_id, text: str, subject: str,
                   files: list[tuple[str, bytes, str]]) -> tuple[bool, list[str]]:
    """One notification through one connector: ``(delivered, failed_files)``.

    ``notify`` is the connector hook that composes subject, text and files the
    way its transport wants (mail: one message with a Subject header and
    attachments). A plugin predating it — core and plugin are installed
    separately — still has ``send``, so the subject is folded into the text
    here and the files are reported as not delivered rather than dropped."""
    notify = getattr(connector, "notify", None)
    if notify is not None:
        return await notify(chat_id, text, subject=subject, files=files)
    if subject:
        text = f"{subject}\n\n{text}"
    ok = await connector.send(chat_id, text)
    return ok, [name for name, _, _ in files]


#: What _deliver_once sent: everything, only the files the text had not carried
#: yet, or nothing at all because the whole of it had already gone out.
_SENT_ALL, _SENT_FILES, _SENT_NOTHING = "all", "files", "nothing"


def _said_key(chat_id, text: str) -> tuple[str, str]:
    """What the per-turn dedup remembers a send by: the chat and the text."""
    return str(chat_id), " ".join(text.split())


async def _deliver_once(connector, chat_id, text: str, subject: str,
                        files: list[tuple[str, bytes, str]], delivered_texts
                        ) -> tuple[bool, list[str], str, list[str]]:
    """``_deliver``, minus what this turn already said to this chat:
    ``(delivered, failed_files, what_was_sent, files_sent)``.

    The key is the chat and the text — not the bot, the subject or the files.
    Orin, 2026-12-02 and 03: the evening message reached Sylvia twice, once per
    spelling of ``channel`` ("master-it", then "Telegram"), and the weather went
    out twice to both people, the second time with the picture the model had
    meanwhile made. The (name, arguments) dedup of the executor saw two
    different calls both times. The same text again is dropped; the same text
    with files not yet sent becomes those files alone, so the picture still
    arrives without the message arriving twice. A send that failed is not
    recorded, so retrying it still works.

    ``delivered_texts`` is the executor's per-turn ``notified``; None = no turn
    to remember, everything goes out."""
    key = _said_key(chat_id, text)
    already = None if delivered_texts is None else delivered_texts.get(key)
    if already is None:
        delivered, lost = await _deliver(connector, chat_id, text, subject, files)
        arrived = [n for n, _, _ in files if n not in set(lost)]
        if delivered is not False and delivered_texts is not None:
            delivered_texts[key] = set(arrived)
        return delivered, lost, _SENT_ALL, arrived
    new = [f for f in files if f[0] not in already]
    if not new:
        return True, [], _SENT_NOTHING, []
    send_file = getattr(connector, "send_file", None)
    lost = []
    for name, data, mime in new:
        if send_file is None or not await send_file(chat_id, name, data, mime, name):
            lost.append(name)
    arrived = [n for n, _, _ in new if n not in set(lost)]
    already.update(arrived)
    return True, lost, _SENT_FILES, arrived


async def notify_user_handler(
    text: str = "", binding_id: str = "", chat_id: str = "",
    to: str | list[str] = "", channel: str = "", subject: str = "", attachments=None,
    executor=None, _named=None, _state=None, **kwargs,
) -> str:
    """Push a message to a person through a messaging channel.

    Besides ``text`` a notification may carry a ``subject`` and ``attachments``
    (files from the workspace or the agent's folder). Both were born from one
    live turn: asked for "a mail with subject ciao", the model wrote
    "Oggetto: ciao" as the first line of the body, because the body was the only
    parameter there was. How they render is the CONNECTOR's call (``notify``):
    a Subject header and MIME attachments on mail, a first line and one upload
    per file on Telegram, a first line and nothing else on a voice satellite —
    which is why the files that did NOT arrive are listed in the result.

    Three ways to say where it goes, in this order of precedence:

    1. ``to`` (+ optional ``channel``) — one or more names from the address
       book, resolved by the connectors plugin. This is what makes *"message
       Alessandro on Telegram"* work without the model knowing any numeric id.
       Several names on one bot that has ``notify_group`` (mail) become ONE
       message to all of them; elsewhere, one send each.
    2. ``chat_id`` passed in this call — the caller already knows the id. This
       one and ``binding_id`` are NOT in the schema the model sees any more:
       together they were 141 tokens whose whole content was "do not use this",
       and every real send resolves by name or falls back to the configured
       target. They stay in the signature because an older user-layer copy of
       tool.json may still declare them, and because a model did pass them —
       that is what ``PLACEHOLDER_ARGS`` was written for.
    3. the agent's configured ``notify_to`` — a FALLBACK for when the caller
       named nobody. It goes through the SAME resolver as (1), so it may hold a
       person's name and not only a number: one definition of "who is the
       recipient", and a default that survives the person changing chat id.

    The order matters, and it used to be the reverse: the configured default was
    applied first, so an agent with a default target delivered every notification
    there and silently dropped ``to``. Observed live — the model was asked to
    message Sylvia, the message reached Alessandro, and the tool's own answer
    ("sent to 123456789") gave nothing away. Hence also the recipient DISPLAY names
    in the result: a raw id is unauditable by the one reader who could catch this.

    The connector is reached in-process; ``_state`` is the app state, read at
    call time, so the plugin can be registered after this handler is bound."""
    if not (text or "").strip():
        return "ERROR: 'text' is required"
    subject = " ".join(str(subject or "").split())
    if subject.lower() in PLACEHOLDER_ARGS:
        subject = ""
    # Files first: a path that does not exist is the ONE error the model can fix
    # on its own, and nothing should reach the recipient before it is settled —
    # with several attachments and one bad path, the good ones are still sent
    # and the bad one is named in the result.
    files, file_problems, origins = await asyncio.to_thread(
        resolve_notify_files, attachments, executor)
    if file_problems and not files and split_list(attachments):
        return "ERROR: " + "; ".join(file_problems)
    if not files:
        claim = CLAIMS_ATTACHMENT.search(f"{subject}\n{text}")
        if claim:
            return (f"ERROR: nothing was sent. The text says a file is attached "
                    f"(\"{claim.group(0)}\") but 'attachments' has none. Pass the "
                    "file in 'attachments' — its name in the workspace, or the "
                    "http(s) address of the file (a PDF link, an image) — or "
                    "rewrite the text without promising an attachment.")
    agent = getattr(executor, "agent", None)
    cfg = getattr(agent, "autonomous", None)
    agent_id = getattr(agent, "id", "") or ""
    binding_id = or_configured(binding_id, "")
    channel = or_configured(channel, "")
    names = split_list(to)
    if len(names) > MAX_NOTIFY_RECIPIENTS:
        return (f"ERROR: nothing was sent: {len(names)} names in 'to', at most "
                f"{MAX_NOTIFY_RECIPIENTS} per call.")

    note = ""
    ids = split_chat_ids(chat_id)
    if names:
        targets, note, error = resolve_names(
            _state, names, channel, binding_id, agent_id, partial=False)
        if error:
            return error
    elif ids:
        # The model already knows the id, so its own id is all the display there
        # is — there is no name to report. The bot is still the plugin's pick.
        if not binding_id:
            binding_id, _, _, error = resolve_by_name(
                _state, ids[0], channel, "", agent_id)
            if error:
                return error
        targets = [(binding_id, one, one) for one in ids]
    else:
        targets, note, error = resolve_names(
            _state, split_list(cfg and cfg.notify_to), channel, binding_id,
            agent_id, partial=True)
        if error:
            return error
    # The same person can be reached twice — two contacts sharing a handle, or a
    # broadcast overlapping an explicit name. One send per chat, always.
    targets = list({(b, one): (b, one, d) for b, one, d in targets}.values())
    if not targets:
        # Only what the model can do is said to the model: 'to' and 'channel'
        # are its whole schema. The rest is the operator's, and reads as such in
        # the Tasks page (see autonomy._delivery_error).
        return ("ERROR: no notification target. Pass 'to' with a contact name "
                "(optionally 'channel'). The agent has no default recipient "
                "configured.")
    groups: dict[str, list[tuple[str, str]]] = {}
    for b, one, display in targets:
        groups.setdefault(b, []).append((one, display))

    sent_by: dict[str, list[str]] = {}
    together: set[str] = set()      # bots that carried ONE message to several
    failed, undelivered, answering, repeated, files_only = [], [], [], [], []
    lone_error = ""
    # What this turn already put in front of each person (see _deliver_once).
    # None on a caller that keeps no turn (notify_agent_owner): no dedup there.
    delivered_texts = getattr(executor, "notified", None)

    async def record(connector, b, one, display, what, lost, arrived, others=()):
        """The bookkeeping of one delivered recipient: the result's lists and
        the append to their own conversation."""
        if what == _SENT_NOTHING:
            repeated.append(display)
            return
        if lost:
            undelivered.append(f"{display}: {', '.join(lost)}")
        if what == _SENT_FILES:
            # The text is already in the history; only the files are news.
            files_only.append(display)
        # The session key is asked of the connector: it derives from the
        # binding's session_prefix, and that connector is the only thing that
        # knows how to build it.
        sid = connector.session_id_for(one)
        said = (_as_said("", "", arrived).strip() if what == _SENT_FILES
                else _as_said(text, subject, arrived, others))
        if sid and _named is not None and held_by_caller(_named, sid):
            # The recipient is the person THIS turn is answering: the turn holds
            # their session's lock and will save the session when it ends, so
            # appending now would deadlock (and be overwritten anyway). Queued
            # behind the turn instead — it still lands if the turn fails.
            _log_after_turn(sid, said, executor, _named)
            answering.append(display)
            sent_by.setdefault(b, []).append(display)
            return
        logged = await _log_to_channel(sid, said, executor, _named)
        sent_by.setdefault(b, []).append(
            display if logged else f"{display} (not added to its history)")

    for b, members in groups.items():
        connector, error = connector_for(_state, b)
        if connector is None:
            lone_error = error
            failed += [f"{display} (bot '{b}' is not running)" for _, display in members]
            continue
        # Several recipients the text is new to, on a transport that can carry
        # them in ONE message (mail: everyone in To:): one call. Everyone else —
        # one recipient, a chat transport, an older plugin, someone this turn
        # already told — goes through the per-recipient loop below.
        group_send = getattr(connector, "notify_group", None)
        fresh = [m for m in members if delivered_texts is None
                 or _said_key(m[0], text) not in delivered_texts]
        if group_send is not None and len(fresh) > 1:
            members = [m for m in members if m not in fresh]
            try:
                delivered, lost = await group_send(
                    [one for one, _ in fresh], text, subject=subject, files=files)
            except Exception as e:
                log.warning("notify_user: group send via %s failed: %s", b, e)
                failed += [f"{display} ({type(e).__name__})" for _, display in fresh]
            else:
                if delivered is False:
                    failed += [f"{display} (the channel rejected it — see the "
                               "server log)" for _, display in fresh]
                else:
                    together.add(b)
                    arrived = [n for n, _, _ in files if n not in set(lost)]
                    for one, display in fresh:
                        if delivered_texts is not None:
                            delivered_texts[_said_key(one, text)] = set(arrived)
                        others = [d for o, d in fresh if o != one]
                        await record(connector, b, one, display, _SENT_ALL,
                                     lost, arrived, others)
        # One send per recipient. Never hand a comma-joined string to a chat
        # transport: Telegram ACCEPTS "123456789,987654321", parses the leading
        # digits, delivers to the first chat only and returns ok:true. No error,
        # no warning, second recipient silently dropped (verified against the
        # live API).
        for one, display in members:
            try:
                # A connector's send() is best-effort for inbound replies, so it
                # REPORTS failure instead of raising. Ignoring that return told
                # the agent "message sent" over a dead token.
                delivered, lost, what, arrived = await _deliver_once(
                    connector, one, text, subject, files, delivered_texts)
            except Exception as e:
                # Detail to the log, not to the model: a transport error can
                # quote a URL that embeds the bot token.
                log.warning("notify_user: send to %s failed: %s", one, e)
                failed.append(f"{display} ({type(e).__name__})")
                continue
            if delivered is False:
                failed.append(f"{display} (the channel rejected it — see the server log)")
                continue
            await record(connector, b, one, display, what, lost, arrived)

    sent = [d for ds in sent_by.values() for d in ds]
    if repeated and not sent and not failed:
        return (f"Already delivered earlier in this turn to: {', '.join(repeated)} — "
                "the same text was NOT sent again. Do not send it again; go on "
                "with the next task or write your final answer.")
    if not sent:
        if lone_error and len(groups) == 1:
            return lone_error
        bots = ", ".join(f"'{b}'" for b in groups)
        return f"ERROR: nothing was sent via binding {bots}: {'; '.join(failed)}"
    # "(one message)": told, or the model reports "I sent two emails".
    out = "Message sent " + "; ".join(
        f"via binding '{b}' to: {', '.join(ds)}"
        + (" (one message)" if b in together else "")
        for b, ds in sent_by.items()) + "."
    if subject:
        out += f" Subject: {subject}."
    if files:
        out += f" Attached: {'; '.join(origins)}."
    if failed:
        out += f" FAILED for: {'; '.join(failed)}."
    # Files the transport could not carry, per recipient: a voice satellite
    # speaks the text and has nowhere to put a PDF. Said here, or the agent tells
    # the user "I sent you the report" about a report that never left.
    if undelivered:
        out += f" NOT delivered (the channel cannot carry files): {'; '.join(undelivered)}."
    if file_problems:
        out += f" Skipped: {'; '.join(file_problems)}."
    if files_only:
        out += (f" {', '.join(files_only)} already had this text from earlier in "
                "this turn, so only the attachments were sent now.")
    if repeated:
        out += (f" NOT sent again to {', '.join(repeated)}: this text already "
                "reached them earlier in this turn.")
    # Said to the model because what it writes next reaches the same person:
    # "I sent you the details by email", inside the reply that carries them
    # (on mail the two are ONE message), is the follow-up this prevents.
    if answering:
        out += (f" {', '.join(answering)} is who you are answering in this "
                "conversation: your reply reaches them too, so do not repeat "
                "this message and do not announce that it was sent.")
    # Who the address book could NOT reach on this channel. Last, and never folded
    # into the sent list: "everyone was told" is exactly the sentence this prevents.
    if note:
        out += f" Note: {note}."
    return out


class _AgentOnly:
    """The only thing notify_user_handler reads off an executor: ``.agent``."""

    __slots__ = ("agent",)

    def __init__(self, agent):
        self.agent = agent


async def notify_agent_owner(agent, text: str, named=None, state=None) -> str:
    """Send *text* to an agent's configured notify target, with no agent turn.

    Used by the autonomy scheduler to report its OWN state — repeated wake
    failures, and recovery — which the agent cannot report itself, because a
    failing agent never gets to run a turn.

    Deliberately routed through ``notify_user_handler`` rather than calling a
    connector directly: recipient resolution by name, the configured-target
    fallback, one send per recipient and the append to the chat's own
    conversation all live there, each for a reason that was a bug first. A
    second implementation would drift from all four.
    """
    return await notify_user_handler(
        text=text, executor=_AgentOnly(agent), _named=named, _state=state)


def _as_said(text: str, subject: str, attached: list[str],
             also_to: list[str] = ()) -> str:
    """What goes into the chat's history for a notification: the text, with the
    subject as its first line and the files that arrived named at the end. The
    history is what the model replays next turn, so it has to record the whole
    thing that was said — a subject the agent cannot see again is one it repeats
    with different words, and a file it does not remember sending is one it
    sends twice."""
    out = f"{subject}\n\n{text}" if subject else text
    if attached:
        out += f"\n\n[attached: {', '.join(attached)}]"
    # One message to several people: whoever replies next may mean the others.
    if also_to:
        out += f"\n\n[also to: {', '.join(also_to)}]"
    return out


#: Appends queued behind the turn that holds their session (see
#: _log_after_turn). Referenced here because the event loop keeps only a weak
#: reference to a task: an unreferenced one can be collected mid-wait.
_PENDING_LOGS: set[asyncio.Task] = set()


def _log_after_turn(sid: str, text: str, executor, named) -> None:
    """Append a sent notification once the current turn releases the session.

    asyncio.Lock wakes its waiters in FIFO order, so this lands right after the
    turn saves — before any later turn of the same chat reads the history."""
    task = asyncio.create_task(_log_to_channel(sid, text, executor, named))
    _PENDING_LOGS.add(task)
    task.add_done_callback(_PENDING_LOGS.discard)


async def _log_to_channel(sid: str, text: str, executor, named) -> bool:
    """Append a sent notification to the chat's own conversation.

    Without this the message exists only in Telegram: the channel session has no
    record, so the next inbound turn replays a history in which the agent never
    said it — ask "repeat that" and it repeats the message BEFORE the
    notification. Appending it to ``conversation`` (what the model replays) and to
    ``messages`` (what the UI shows) closes that gap.

    The session id comes from the connectors server, which owns the naming; with
    no id there is nothing to append to. Best-effort by design: the message has
    already been delivered, so a bookkeeping failure must never turn a successful
    send into an error — it only annotates the result.
    """
    if not sid or named is None:
        return False
    try:
        agent_id = getattr(getattr(executor, "agent", None), "id", "") or ""
        async with named.lock(sid):
            session = await asyncio.to_thread(named.get, sid, agent_id)
            # Marked so the UI (and a human reading the log) can tell an
            # unprompted push from a reply to something the user asked — and
            # signed: any agent may write through any bot, but the one who
            # ANSWERS here is the bot's own, and it must not take a guest's
            # message for something it said (agent_router.mark_guest_notifications).
            session.setdefault("messages", []).append(
                {"role": "assistant", "text": text, "ts": now_iso(),
                 "notification": True, "agent_id": agent_id})
            session.setdefault("conversation", []).append(
                {"role": "assistant", "content": text})
            # save_rotating, not save: a notification-only channel never gets a
            # normal chat turn, so this append is its ONLY chance to rotate.
            await asyncio.to_thread(named.save_rotating, sid, session)
        return True
    except Exception as e:
        log.warning("notify_user: could not append to session %s: %s", sid, e)
        return False
