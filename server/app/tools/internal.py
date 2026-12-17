"""Internal tool handlers that require Python executor context."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import mimetypes
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from email.message import Message
from pathlib import Path

# Module-level on purpose (no import cycle: executor -> registry, and neither
# imports this module; main.py wires the handlers after both are loaded).
from app import config as app_config, skills
from app.engine import cron as cron_parser, prompts, task_check
from app.engine.executor import AgentExecutor
from app.models import INTROSPECTION, Task, TaskCheck
from app.storage.channel_sessions import held_by_caller
from app.storage.sessions import now_iso

log = logging.getLogger(__name__)

MAX_AGENT_DEPTH = 5


def _trace_resources(trace: dict | None) -> list[dict]:
    """Every file the called agent's turn delivered (its steps' ``resources``),
    deepest delegations included, in order and without duplicates by path."""
    out, seen = [], set()
    for step in (trace or {}).get("steps") or []:
        found = list(step.get("resources") or [])
        found.extend(_trace_resources(step.get("sub_trace")))
        for res in found:
            path = res.get("path")
            if path and path not in seen:
                seen.add(path)
                out.append(res)
    return out


def _produced_files_note(agent_id: str, resources: list[dict],
                         unattended: bool = False) -> str:
    """The line appended to a sub-agent's reply naming the files it produced.

    Born from the heart-on-Telegram task: the illustrator drew the picture,
    generate_image told it "do not paste the path", and its prose reply was ALL
    the master got back — so the master, asked to send the picture with
    notify_user, invented ``/workspace/heart_image.png`` twice and gave up on the
    attachment the third time. The resources travel in the sub-trace for the
    UI, but the calling MODEL reads only the reply text; this is where the
    names reach it."""
    names = ", ".join(
        f"{r.get('path')} ({r.get('mime')})" if r.get("mime") else str(r.get("path"))
        for r in resources)
    head = f"\n\n[files produced by '{agent_id}', in the workspace: {names}. "
    if unattended:
        # Same correction as resources._note, one level up: during a wake the
        # sub-agent's files were shown to nobody either, and this line is all
        # the caller reads of them.
        return head + ("Nobody has seen them: this turn is unattended. To let "
                       "the user see one, pass its name in notify_user's "
                       "attachments.]")
    return head + ("In a chat they are already shown to the user, so refer to "
                   "them by name and do not paste the path; to send one to "
                   "somebody, pass its name in notify_user's attachments.]")


def _resolve_attachments(executor, indices) -> list[dict]:
    """Map attachment_indices (from a call_agent tool-call) to the parent turn's
    actual attachments. The tool-call only carries small integer indices, so the
    model never has to reproduce base64 blobs. Accepts an int, a list, or a
    loose string (e.g. "[0, 1]" / "0,1") since text-based tool calls vary."""
    pool = executor.turn_attachments if executor is not None else []
    if not pool or indices is None:
        return []
    if isinstance(indices, str):
        indices = [p for p in re.split(r"[,\s]+", indices.strip().strip("[]")) if p]
    elif isinstance(indices, int):
        indices = [indices]
    if not isinstance(indices, (list, tuple)):
        return []

    resolved: list[dict] = []
    seen: set[int] = set()
    for raw in indices:
        try:
            i = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(pool) and i not in seen:
            seen.add(i)
            resolved.append(pool[i])
    return resolved


async def call_agent_handler(
    agent_id: str, message: str, executor=None, attachment_indices=None,
    background=False, _jobs=None, **kwargs
) -> str:
    """Call another agent and return its response.

    ``attachment_indices`` optionally forwards a subset of the current user
    turn's attachments (referenced by 0-based index) to the sub-agent, so a
    router agent can hand an image/file to a specialized sub-agent.

    ``background`` hands the delegation to the job runner (``_jobs``,
    app.engine.jobs) and returns at once; the result comes back as a later
    turn of the caller's session. Honoured only where the executor offered it
    (``may_background``): a model that writes it anyway gets the call run in
    the foreground, which is the safe reading of a parameter it was not given."""
    if executor is None:
        return "ERROR: No executor context available for agent chaining"

    # An empty message is never a real delegation: it is what a small model
    # produces when the prompt pushes it to delegate and it has nothing to say
    # (or when the text-tool-call parser could not find a message). Refuse here,
    # before spawning a sub-agent — the sub-agent would just answer "send me
    # something". The error goes back as the tool result, so the model gets a
    # chance to retry properly or answer the user itself.
    if not (message or "").strip() and not _resolve_attachments(executor, attachment_indices):
        return (
            "ERROR: 'message' is empty. call_agent needs the actual request for "
            f"'{agent_id}' (or an attachment to forward via attachment_indices). "
            "Send the user's request as 'message', or answer the user yourself."
        )

    depth = executor.depth
    if depth >= MAX_AGENT_DEPTH:
        return f"ERROR: Maximum agent chaining depth ({MAX_AGENT_DEPTH}) reached"

    try:
        # Access gate: the caller may only delegate to agents it's allowed to
        # reach (target enabled + callable + in the caller's allowlist). This is
        # the real enforcement — the system-prompt directory is only advisory.
        target = executor.stores.agents.get(agent_id)
        if target is None:
            return f"ERROR: agent '{agent_id}' not found"
        if not executor.can_call(target):
            return f"ERROR: agent '{agent_id}' is not callable from '{executor.agent.id}'"

        if (_jobs is not None and str(background).lower() in ("true", "1", "yes")
                and executor.may_background()):
            # The attachments are this turn's, inline: a job outlives the turn.
            if _resolve_attachments(executor, attachment_indices):
                return prompts.JOB_REFUSED.format(
                    why="attachments cannot go to a background job")
            return _jobs.launch(executor, agent_id, message)

        sub_executor = await AgentExecutor.create_for_agent(
            agent_id,
            executor.tool_registry,
            executor.stores,
            depth=depth + 1,
            # The chat's model pick follows the delegation: a sub-agent on
            # "default" runs on the same model the user chose for this chat
            # (depth > 0, so a pinned one keeps its own).
            model_override=executor.model_override,
            reasoning=executor.reasoning_choice,
            sandboxed=bool(getattr(executor, "sandboxed", False)),
        )
        # A wake delegating to another agent is still a wake: the sub-agent
        # must not be told its files reached anybody either.
        unattended = bool(getattr(executor, "unattended", False))
        sub_executor.unattended = unattended
        # So does a turn from outside (executor.external): an agent called
        # from a channel cannot change MyAgent either.
        sub_executor.external = bool(getattr(executor, "external", False))
        # The user's device follows the delegation; the called agent's own
        # device_tools flag still decides whether it gets the tools.
        sub_executor.device = getattr(executor, "device", None)
        forwarded = _resolve_attachments(executor, attachment_indices)
        # The event_sink streams the sub-agent's activity (tokens + tools)
        # into the parent's SSE stream WHILE it runs — the parent's tool loop
        # drains the queue concurrently (see executor._follow).
        response = await sub_executor.run(
            message,
            attachments=forwarded or None,
            event_sink=lambda ev: executor.push_sub_event(agent_id, ev),
        )
        # What the called agent changed is this turn's change too: an
        # unattended caller reports it (AutonomyService._report_changes).
        if getattr(executor, "restore_point", None) is None:
            executor.restore_point = getattr(sub_executor, "restore_point", None)

        # Hand the sub-agent's full trace to the parent so the whole flow is
        # persisted recursively (consumed by the parent's call_agent step).
        executor.record_sub_trace(
            response.trace or {
                "agent_id": agent_id,
                "iterations": response.iterations,
                "reply": response.reply,
                "steps": [],
            }
        )

        # The reply is all the calling model sees of this turn (the trace goes
        # to the UI, not to the prompt): name the files the sub-agent produced,
        # or the caller cannot attach them to a notification.
        produced = _trace_resources(response.trace)
        if produced:
            return (response.reply or "") + _produced_files_note(
                agent_id, produced, unattended)
        return response.reply
    except Exception as e:
        return f"ERROR: Failed to call agent '{agent_id}': {e}"


# ------------------------------------------------------------------ recall
# The other half of delegation. A sub-agent's reply is the only record of what
# it found, and it never survives into conversation[] (the scaffolding
# predicate drops every `tool` message, or the model would mimic the protocol
# next turn) — so the newest few are quoted verbatim in the system prompt
# (executor._build_findings_section) and the full text is served here on
# demand. Same split as the memory: memory.md injected whole, chunks read
# through memory_read.
#
# Budget lives HERE, under the registry's max_output: that cut appends only
# "... [truncated]", which a small model cannot tell from "that is all".
_RECALL_MAX_ENTRIES = 8
_RECALL_SNIPPET = 160
_RECALL_MAX_CHARS = 6000

# Every refusal opens with this and asks for a retry in the SAME turn: the
# lesson of manage_tasks' _NOT_SCHEDULED — given a bare "ERROR: ...", the
# model abandoned the call and told the user the thing was unavailable.
_NOT_RECALLED = "NOTHING RECALLED — "


def _recall_line(d: dict) -> str:
    """One index line: id | time | agent | question -> snippet."""
    reply = " ".join((d.get("reply") or "").split())
    if len(reply) > _RECALL_SNIPPET:
        reply = reply[:_RECALL_SNIPPET].rstrip() + "…"
    question = " ".join((d.get("message") or "").split())
    if len(question) > 60:
        question = question[:60].rstrip() + "…"
    ts = (d.get("ts") or "")[11:16]
    return f"{d.get('id')} | {ts} | {d.get('agent_id') or '?'} | {question} -> {reply}"


async def recall_delegation_handler(id: str = "", agent_id: str = "",
                                    executor=None, **kwargs) -> str:
    """List, or read in full, what agents reported earlier in this chat.

    No ``id`` -> index (newest first, capped and the cap declared). With
    ``id`` -> that delegation's full reply. The data comes from the session
    the turn was started with (executor.delegations): the CURRENT turn's own
    delegations are still in the model's own message list, so they are
    deliberately not here."""
    if executor is None:
        return "ERROR: No executor context available for recall"
    entries = list(executor.delegations or [])
    if not entries:
        return (_NOT_RECALLED + "no agent has been called earlier in this chat. "
                "The information was never obtained, so delegate it NOW with "
                "call_agent instead of telling the user it is unavailable.")

    id = (id or "").strip()
    if id:
        match = next((d for d in entries if d.get("id") == id), None)
        if match is None:
            return (_NOT_RECALLED + f"no delegation with id '{id}' in this chat. "
                    "Call recall_delegation with no arguments to see which ids "
                    "exist (they look like d1, d2, …).")
        reply = match.get("reply") or "(the agent returned an empty reply)"
        if len(reply) > _RECALL_MAX_CHARS:
            reply = (reply[:_RECALL_MAX_CHARS].rstrip()
                     + f"\n[cut here — {len(match['reply'])} chars in full]")
        return (f"{match.get('id')} | {(match.get('ts') or '')[:16].replace('T', ' ')} | "
                f"agent '{match.get('agent_id') or '?'}'\n"
                f"You asked: {match.get('message') or '(no message)'}\n\n{reply}")

    wanted = (agent_id or "").strip()
    if wanted:
        entries = [d for d in entries if d.get("agent_id") == wanted]
        if not entries:
            return (_NOT_RECALLED + f"agent '{wanted}' was not called earlier in "
                    "this chat. Call recall_delegation with no arguments to see "
                    "who was, or delegate to it NOW with call_agent.")
    shown = entries[-_RECALL_MAX_ENTRIES:]
    # A reached cap is DECLARED: "8" and "8 of 23" are opposite messages.
    head = (f"Replies from agents earlier in this chat ({len(shown)} of "
            f"{len(entries)}, newest first):")
    lines = [_recall_line(d) for d in reversed(shown)]
    return "\n".join([head] + lines
                     + ["Call recall_delegation with id=<id> for the full reply."])


# ----------------------------------------------------------------------
# activate_tools — the gate of Agent.lazy_tools
# ----------------------------------------------------------------------

# Same lesson as manage_tasks' _NOT_SCHEDULED and recall_delegation's
# _NOT_RECALLED: a bare "ERROR: ..." makes a small model give up and tell the
# user the capability is missing. Every refusal here names the valid keys and
# asks for the retry in the SAME turn.
_NOT_ACTIVATED = "NOTHING ACTIVATED — "


async def activate_tools_handler(category: str = "", executor=None,
                                 **kwargs) -> str:
    """Switch a category of tools on for the rest of this turn, or load a
    skill: its instructions come back, with its tools switched on.

    The schema advertises ONE category, because that is what a small model
    handles reliably and the round it costs is refunded. The handler still
    accepts a comma- or space-separated list: models write one anyway, and
    rejecting it would spend a real iteration teaching syntax.

    The executor does the work (activate_tool_categories); this only talks. The
    reply names the tools that just became callable, so the model can call one
    immediately instead of asking what it got.
    """
    if executor is None:
        return "ERROR: No executor context available for activate_tools"
    keys = [k for k in re.split(r"[,\s]+", (category or "").strip()) if k]
    available = executor.lazy_catalogue_keys()
    # A skill key returns its instructions, with its tools switched on
    # (executor.load_skill). Answered first: the model asked to be told how.
    loaded = []
    for key in [k for k in keys if executor.turn_skill(k) is not None]:
        keys.remove(key)
        text = executor.load_skill(executor.turn_skill(key))
        loaded.append(text if text is not None else
                      f"The instructions of skill {key} could not be read: "
                      "go on with your tools.")
    if loaded and not keys:
        return "\n\n".join(loaded)
    categories = [k for k in available if executor.turn_skill(k) is None]
    if not categories:
        # The flag is off (the gate lists only skills), or every category is
        # already on. Either way the schemas are already there: say so rather
        # than offering the skills as the categories to pick.
        return "\n\n".join(loaded + [
            "Every tool you hold is already available. Call the one you "
            "need directly, without activating anything."])
    if not keys:
        return (_NOT_ACTIVATED + "no category was given. Call activate_tools "
                f"again with category set to one of: {', '.join(available)}.")

    # An agent's name is not a category: switch call_agent on and say how to
    # reach that agent, instead of a refusal the model reads as "no coder".
    agents = [k for k in keys if executor.delegation_target(k)]
    if agents:
        keys = [k for k in keys if k not in agents] + ["call_agent"]
        loaded.append(f"{', '.join(agents)} is an agent, not a category. "
                      "call_agent is now on: call it with agent_id="
                      f"'{agents[0]}' and the request as message.")
    activated, unknown = executor.activate_tool_categories(keys)
    if unknown and not activated:
        return (_NOT_ACTIVATED + f"unknown category: {', '.join(unknown)}. "
                f"Call activate_tools again with one of: {', '.join(available)}.")

    parts = []
    if activated:
        names = executor.lazy_tool_names(activated)
        parts.append(f"OK, you can now call: {', '.join(names)}.")
    else:
        parts.append(f"Already active: {', '.join(keys)}. Call its tools "
                     "directly.")
    if unknown:
        parts.append(f"Ignored unknown category: {', '.join(unknown)}.")
    return "\n\n".join(loaded + [" ".join(parts)])


# Values a model types when the schema says "omit this to use the default" — it
# helpfully writes the word instead of leaving the argument out. Observed live:
# a wake passed binding_id="default", which is truthy, so it beat the agent's
# configured target and the send failed with 409 Binding is not running. Treating
# these as "not supplied" is safe: none of them is a plausible binding or chat id.
# "user" and friends belong here for the same reason: the schema says the target
# is the user's chat, so a model writes the word. It is never a valid chat id, and
# one seed agent shipped with a configured target of "user", which failed at send.
# NOT in this set: "all", which is now a recipient (broadcast).
_PLACEHOLDER_ARGS = frozenset({
    "default", "none", "null", "nil", "undefined", "n/a", "na", "-", "...",
    "binding_id", "chat_id", "<binding_id>", "<chat_id>",
    "user", "utente", "me", "the user", "<user>", "user_id",
})


def _or_configured(supplied, configured: str | None) -> str:
    """An explicitly supplied id, else the agent's configured one."""
    value = str(supplied or "").strip()
    if value.lower() in _PLACEHOLDER_ARGS:
        value = ""
    return value or (configured or "")


def _split_chat_ids(raw) -> list[str]:
    """One or more chat ids, from a comma/semicolon/whitespace-separated string.

    A single field holding several recipients is the natural thing for a user to
    write, and it MUST be split before it reaches the transport — see the note in
    notify_user_handler about Telegram silently delivering only to the first.
    Order is preserved and duplicates dropped, so the same chat is never messaged
    twice in one call."""
    parts = [p.strip() for p in re.split(r"[,;\s]+", str(raw or ""))]
    out, seen = [], set()
    for p in parts:
        if p and p.lower() not in _PLACEHOLDER_ARGS and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _connector_for(state, binding_id: str):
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


def _resolve_by_name(state, to: str, channel: str, binding_id: str = "",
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


def _resolve_names(state, names: list[str], channel: str, binding_id: str,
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
        _, found, note, error = _resolve_by_name(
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


# Caps on what one notification may carry. Same numbers as the connectors
# plugin applies to the files a turn delivers in a reply (MAX_FILES_PER_REPLY /
# MAX_FILE_BYTES in channels/base.py): the two live on opposite sides of the
# plugin boundary, so neither can import the other's constant.
MAX_NOTIFY_FILES = 5
# A guard against a runaway list, not a design limit: the same number the
# executor shows as the address book enum (_NOTIFY_TARGETS_MAX). A broadcast
# ("all") is one name here, so it is not counted against it.
MAX_NOTIFY_RECIPIENTS = 20
MAX_NOTIFY_FILE_BYTES = 15 * 1024 * 1024

# A text that tells the reader a file is attached. Observed 2026-11-05: the
# model wrote "In allegato trovi il rilievo", passed attachments=[] (it had no
# file), and the mail went out promising one. Refused BEFORE sending, so the
# model either attaches it or rewords — and only the affirmative phrasings:
# "non ho potuto allegare" or "senza allegati" must not trip it, or the model
# could not even explain that the file is missing.
_CLAIMS_ATTACHMENT = re.compile(
    r"\bin allegato\b|\b(?:ti |vi |le |gli )?allego\b|\btrovi(?:te)? allegat|"
    r"\b(?:please )?(?:find|see) (?:the )?attached\b|\battached (?:is|are|you|please)\b|"
    r"\bI(?:'ve| have) attached\b|\bin attachment\b|\bas an attachment\b|"
    r"\bci-joint\b|\ben pi[eè]ce jointe\b|\banbei\b|\bim anhang\b|\badjunto\b",
    re.IGNORECASE)


def _split_list(raw) -> list[str]:
    """An array argument — ``attachments``, ``to``, the configured
    ``notify_to`` — as a list of strings.

    A JSON array is the schema; a small model writing a text-based tool call
    also produces one string with newlines or commas, and the file names it
    quotes come straight from file_write's output. Whitespace INSIDE a value is
    kept (no split on spaces, unlike _split_chat_ids): "Alessandro Vernassa"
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
        if one and one.lower() not in _PLACEHOLDER_ARGS and one not in seen:
            seen.add(one)
            out.append(one)
    return out


def _notify_roots(executor) -> list[Path]:
    """Where a notification may take its files from: the shared workspace
    (the resource channel's one root) and, if the agent has one, its own
    folder. Nothing else — the argument is model-written, and a path that
    escapes these is a way to mail anything the server can read."""
    roots = [app_config.workspace_dir()]
    folder = getattr(getattr(executor, "agent", None), "folder", None)
    if folder is not None and getattr(folder, "path", ""):
        roots.append(Path(folder.path).expanduser())
    return [r.resolve() for r in roots]


# --- attachments given as a URL -------------------------------------------
# Born 2026-11-05 on the catasto mailbox: asked to "mail a cave's survey", the
# agent had the PDF sheet's address (pdf_url, from the catasto MCP) and no way
# to turn it into a file — no download tool, and attachments took workspace
# names only. It sent the mail without it, writing "in allegato trovi il
# rilievo". An http(s) URL in ``attachments`` is now downloaded and attached.
_URL_ATTACHMENT = re.compile(r"^https?://", re.I)
URL_FETCH_TIMEOUT = 20      # seconds per socket operation
URL_FETCH_DEADLINE = 60     # seconds for the whole download
# Tests serve their files from 127.0.0.1; nothing else may turn this on.
_ALLOW_PRIVATE_URLS = False


class _UrlRefused(urllib.error.URLError):
    """A URL (or a redirect hop) that points somewhere it must not."""


def _url_problem(url: str) -> str:
    """Why ``url`` may not be fetched, or "".

    Only public addresses. The URL is model-written, and the model may be
    answering a stranger's mail: "attach http://192.168.1.1/backup" would
    otherwise mail out whatever the server can reach on its own network —
    files an agent without http_request could never read before this
    existed. Every redirect hop is checked again (_CheckedRedirect). What is
    NOT covered: a DNS answer that changes between this check and the
    connection (rebinding); the window is one lookup wide."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return "only http and https addresses can be attached"
    if _ALLOW_PRIVATE_URLS:
        return ""
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or None,
                                   proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, ValueError):
        return f"host {parts.hostname} not found"
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            return f"host {parts.hostname} has an unusable address"
        if not ip.is_global:
            return f"{parts.hostname} is a local or private address"
    return ""


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        problem = _url_problem(newurl)
        if problem:
            raise _UrlRefused(f"redirected to a refused address ({problem})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _url_was_given(url: str, executor) -> bool:
    """Whether the model was GIVEN this address — by a tool result, the user,
    the history — rather than composing it. Observed 2026-11-05: asked for a
    cave's PDF sheet, the model copied the pattern of other records' pdf_url
    with the cadastral number (571) in place of the id (575), and the mail
    carried the sheet of another cave; the download succeeded, so nothing
    else could have caught it. A caller with no turn record (no
    ``saw_text``) is not checked: there is nothing to check against."""
    saw = getattr(executor, "saw_text", None)
    return True if saw is None else bool(saw(url))


def _attachment_name(headers, url: str, mime: str) -> str:
    """The file name a download gets: the server's (Content-Disposition), else
    the last segment of the address, with an extension from the type when it
    has none — ``.../caves/view/1/?export_pdf=1`` is "1.pdf", not "1"."""
    name = ""
    disposition = headers.get("Content-Disposition") if headers else None
    if disposition:
        holder = Message()
        holder["Content-Disposition"] = disposition
        name = holder.get_filename() or ""
    if not name:
        path = urllib.parse.urlsplit(url).path.rstrip("/")
        name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]+', "_", name).strip(" .")[:120] or "download"
    if not Path(name).suffix and mime:
        name += mimetypes.guess_extension(mime) or ""
    return name


def _fetch_attachment(url: str) -> tuple[tuple[str, bytes, str] | None, str]:
    """Download one attachment: ``((name, bytes, mime), "")`` or ``(None, why)``.

    Blocking (urllib): the handler runs the whole resolution in a thread. A web
    PAGE is refused rather than attached — asked for "the sheet", a model hands
    over the record's page as readily as its PDF, and a mail carrying the
    site's HTML source is worse than one carrying the link."""
    def refused(why: str):
        return None, f"'{url}' not attached: {why}"

    problem = _url_problem(url)
    if problem:
        return refused(problem)
    request = urllib.request.Request(url, headers={
        "User-Agent": "MyAgent (notify_user attachment)", "Accept": "*/*"})
    opener = urllib.request.build_opener(_CheckedRedirect)
    deadline = time.monotonic() + URL_FETCH_DEADLINE
    try:
        with opener.open(request, timeout=URL_FETCH_TIMEOUT) as resp:
            mime = resp.headers.get_content_type() if resp.headers.get("Content-Type") else ""
            if mime in ("text/html", "application/xhtml+xml"):
                # Observed 2026-11-05: the model built
                # .../uploads/survey/Priamara2021.png out of a stored file
                # name, and the site answered with its "not found" page. Saying
                # "link it instead" would have mailed that broken address.
                return refused("it is a web page, not a file. Attach only a file "
                               "address a tool gave you, never one built by hand; "
                               "a page you were given can go in the text as a link")
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > MAX_NOTIFY_FILE_BYTES:
                return refused(f"larger than {MAX_NOTIFY_FILE_BYTES // (1024 * 1024)} MB")
            chunks, size = [], 0
            while True:
                if time.monotonic() > deadline:
                    return refused(f"download took longer than {URL_FETCH_DEADLINE} s")
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_NOTIFY_FILE_BYTES:
                    return refused(f"larger than {MAX_NOTIFY_FILE_BYTES // (1024 * 1024)} MB")
                chunks.append(chunk)
            name = _attachment_name(resp.headers, resp.geturl() or url, mime)
    except _UrlRefused as e:
        return refused(str(e.reason))
    except urllib.error.HTTPError as e:
        return refused(f"the server answered HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        return refused(f"cannot download it ({type(reason).__name__}: {reason})"[:200])
    data = b"".join(chunks)
    if not data:
        return refused("the server sent an empty file")
    if not mime or mime == "application/octet-stream":
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return (name, data, mime), ""


def _resolve_notify_files(raw, executor) -> tuple[list[tuple[str, bytes, str]], list[str], list[str]]:
    """Turn the ``attachments`` argument into ``(name, bytes, mime)`` triples.

    Returns ``(files, problems, origins)``. ``origins`` says, per file, WHICH
    one was picked up — resolved path, size, modification time — because a bare
    name resolves against the workspace and a same-named stale copy there is
    sent without a murmur. Observed 2026-11-26: the model rebuilt a report in
    its repository, copied it to a directory it took for the workspace, and
    mailed the morning's version three times, each result reading a reassuring
    "Attached: report.html". ``problems`` is what can NOT be sent, one sentence
    per path, NAMED — the reader is a model that must tell the user "the
    report was not attached", and a silently shorter list would have it say the
    opposite. Relative paths resolve against the workspace (the tools' cwd, so
    the model's relative paths mean the same thing here as there); absolute
    paths and ``~`` are accepted as file_write prints them, provided they
    resolve inside one of :func:`_notify_roots`. An http(s) URL is downloaded
    (:func:`_fetch_attachment`) — which blocks, so the handler calls this in a
    thread."""
    files, problems, origins = [], [], []
    roots = _notify_roots(executor)
    for one in _split_list(raw):
        if len(files) >= MAX_NOTIFY_FILES:
            problems.append(f"'{one}' not attached: at most {MAX_NOTIFY_FILES} files per notification")
            continue
        if _URL_ATTACHMENT.match(one):
            if not _url_was_given(one, executor):
                problems.append(
                    f"'{one}' not attached: this address is not in anything a tool "
                    "returned or the user wrote in this conversation. An address "
                    "built by hand leads to the wrong file or to none: get the "
                    "file's address from the tool (a link line of the record, such "
                    "as pdf_url) and pass it exactly as returned")
                continue
            got, problem = _fetch_attachment(one)
            if got is None:
                problems.append(problem)
            else:
                files.append(got)
                origins.append(f"{got[0]} ({_kilobytes(len(got[1]))}, downloaded)")
            continue
        candidate = Path(one).expanduser()
        if not candidate.is_absolute():
            candidate = roots[0] / candidate
        try:
            target = candidate.resolve()
            inside = any(target.is_relative_to(r) for r in roots)
            if not inside:
                problems.append(f"'{one}' not attached: outside the workspace")
                continue
            if not target.is_file():
                problems.append(f"'{one}' not attached: no such file {target}")
                continue
            stat = target.stat()
            if stat.st_size > MAX_NOTIFY_FILE_BYTES:
                problems.append(f"'{one}' not attached: larger than "
                                f"{MAX_NOTIFY_FILE_BYTES // (1024 * 1024)} MB")
                continue
            data = target.read_bytes()
        except OSError as e:
            problems.append(f"'{one}' not attached: {type(e).__name__}")
            continue
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        files.append((target.name, data, mime))
        modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
        origins.append(f"{target} ({_kilobytes(len(data))}, modified {modified})")
    return files, problems, origins


def _kilobytes(size: int) -> str:
    return f"{max(1, round(size / 1024))} kB"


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
       that is what ``_PLACEHOLDER_ARGS`` was written for.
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
    if subject.lower() in _PLACEHOLDER_ARGS:
        subject = ""
    # Files first: a path that does not exist is the ONE error the model can fix
    # on its own, and nothing should reach the recipient before it is settled —
    # with several attachments and one bad path, the good ones are still sent
    # and the bad one is named in the result.
    files, file_problems, origins = await asyncio.to_thread(
        _resolve_notify_files, attachments, executor)
    if file_problems and not files and _split_list(attachments):
        return "ERROR: " + "; ".join(file_problems)
    if not files:
        claim = _CLAIMS_ATTACHMENT.search(f"{subject}\n{text}")
        if claim:
            return (f"ERROR: nothing was sent. The text says a file is attached "
                    f"(\"{claim.group(0)}\") but 'attachments' has none. Pass the "
                    "file in 'attachments' — its name in the workspace, or the "
                    "http(s) address of the file (a PDF link, an image) — or "
                    "rewrite the text without promising an attachment.")
    agent = getattr(executor, "agent", None)
    cfg = getattr(agent, "autonomous", None)
    agent_id = getattr(agent, "id", "") or ""
    binding_id = _or_configured(binding_id, "")
    channel = _or_configured(channel, "")
    names = _split_list(to)
    if len(names) > MAX_NOTIFY_RECIPIENTS:
        return (f"ERROR: nothing was sent: {len(names)} names in 'to', at most "
                f"{MAX_NOTIFY_RECIPIENTS} per call.")

    note = ""
    ids = _split_chat_ids(chat_id)
    if names:
        targets, note, error = _resolve_names(
            _state, names, channel, binding_id, agent_id, partial=False)
        if error:
            return error
    elif ids:
        # The model already knows the id, so its own id is all the display there
        # is — there is no name to report. The bot is still the plugin's pick.
        if not binding_id:
            binding_id, _, _, error = _resolve_by_name(
                _state, ids[0], channel, "", agent_id)
            if error:
                return error
        targets = [(binding_id, one, one) for one in ids]
    else:
        targets, note, error = _resolve_names(
            _state, _split_list(cfg and cfg.notify_to), channel, binding_id,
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
        connector, error = _connector_for(_state, b)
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


# Words a model writes for "myself" when the schema says the parameter is
# optional — same failure mode as _PLACEHOLDER_ARGS, different vocabulary.
_SELF_ARGS = frozenset({"self", "myself", "own", "mine", "same", "io"})


def _target_agent(executor, agent_id) -> tuple[str, str]:
    """Which agent a scheduling call acts on: ``(agent_id, error)``.

    Empty/placeholder ⇒ the caller itself, which is the whole behaviour when
    ``Agent.schedule_others`` is off (the executor then never advertises the
    parameter). Anything else is checked against
    ``executor.scheduling_target_ids()`` — the SAME list the injected enum
    offers, so the tool can only be talked into what the schema promised. The
    error names the candidates: the reader is a model that must be able to pick
    a valid one on its next call, and an id it cannot guess is an id it will
    invent."""
    me = executor.agent.id
    wanted = str(agent_id or "").strip()
    if not wanted or wanted == me:
        return me, ""
    if wanted.lower() in _PLACEHOLDER_ARGS or wanted.lower() in _SELF_ARGS:
        return me, ""
    allowed = executor.scheduling_target_ids()
    if not allowed:
        return "", (f"you may only act on yourself (agent '{me}'): scheduling for "
                    "other agents is not enabled for you. Omit agent_id.")
    if wanted not in allowed:
        return "", (f"you may not act on agent {wanted!r}. Allowed: "
                    f"{', '.join(allowed)} — or omit agent_id for yourself.")
    return wanted, ""


async def autonomy_control_handler(
    action: str = "", agent_id: str = "", executor=None, _autonomy=None,
    _tasks=None, **kwargs,
) -> str:
    """The "Autonomous" switch from the chat: ``start`` and ``stop`` switch
    the agent's self-check on and off (TaskStore.set_introspection), ``status``
    says whether it runs tasks on its own. Being live is having an enabled
    task, the self-check or any other (TaskStore.is_live). ``_autonomy`` and
    ``_tasks`` are bound at registration time, never by the model.

    With ``schedule_others`` the caller may pass ``agent_id`` and act on
    another agent instead (same gate as manage_tasks, see _target_agent); every
    line then names that agent, because "Autonomous mode: ON" read back to the
    user as being about the agent they were talking to."""
    if _autonomy is None or _tasks is None:
        return "ERROR: autonomy service not available"
    agent = getattr(executor, "agent", None)
    if agent is None:
        return "ERROR: No executor context available"
    aid, err = _target_agent(executor, agent_id)
    if err:
        return f"ERROR: {err}"
    act = (action or "").strip().lower()
    if act not in ("start", "stop", "status"):
        return f"ERROR: invalid action {action!r} (use start, stop or status)"
    subject = "Autonomous mode" if aid == agent.id else f"Agent '{aid}': autonomous mode"
    if executor.stores.agents.get(aid) is None:
        return f"ERROR: agent '{aid}' not found"
    if act != "status":
        # Never stops the wake in progress: during a self-check that is the
        # turn calling this tool.
        check = _tasks.set_introspection(aid, act == "start")
        if check is None or not check.get("enabled"):
            return f"OK: {subject} is OFF."
        return f"OK: {subject} is ON. Next self-check: {_when_summary(check)}."
    st = _autonomy.status().get(aid) or {}
    check = _tasks.introspection(aid) or {}
    on = check.get("enabled", False)
    lines = [f"{subject}: {'ON' if on else 'OFF'}"
             + (f" (self-check cron {check.get('cron')})" if on and check.get("cron") else "")]
    lines.append(f"Runs tasks on its own: {'YES' if st.get('live') else 'NO'}"
                 f" (state: {st.get('state', 'disabled')})")
    if st.get("last_wake"):
        lines.append(f"Last wake: {st['last_wake']} -> {st.get('last_result') or '?'}"
                     + (f" ({st['last_error']})" if st.get("last_error") else ""))
    if st.get("next_wake"):
        lines.append(f"Next scheduled wake: {st['next_wake']}")
    lines.append(f"Scheduled tasks: {st.get('tasks', 0)} "
                 f"({st.get('due_tasks', 0)} due now); "
                 f"wakes in the last hour: {st.get('wakes_last_hour', 0)}")
    return "\n".join(lines)


_CRON_HINT = ("Examples: '*/20 * * * *' = every 20 minutes, '0 9 * * 1' = "
              "Mondays at 09:00, '30 7 * * 1-5' = weekdays at 07:30.")

# Every rejection of an add/update opens with this. Measured twice with a small
# local model: handed a plain "ERROR: ...", it abandoned the call and told the
# user the task was scheduled — the one outcome worse than failing, because the
# user then waits for something that will never happen. The error has to say
# that NOTHING exists yet and that the fix is to call again now.
_NOT_SCHEDULED = "ERROR: nothing was scheduled (no task exists yet)."
_RETRY_NOW = ("Call manage_tasks again with the correction in THIS turn — do not "
              "tell the user it is scheduled until a call succeeds and returns a "
              "task id.")


def _when_summary(data: dict) -> str:
    """The human half of a confirmation: an ISO timestamp alone reads as
    correct even when it is a day off."""
    nxt = data.get("next_at")
    if not nxt:
        return "no future run scheduled"
    try:
        dt = datetime.fromisoformat(nxt)
    except ValueError:
        return nxt
    delta = dt - app_config.now_local()
    mins = int(delta.total_seconds() // 60)
    if mins < 60:
        rel = f"in {max(0, mins)} min"
    elif mins < 60 * 24:
        rel = f"in {mins // 60}h{mins % 60:02d}"
    else:
        rel = f"in {delta.days} days"
    return f"{dt.strftime('%a %d %b %H:%M')} ({rel})"


def _task_what(t: dict) -> str:
    """What a task does, as manage_tasks names it."""
    what = t.get("prompt", "")
    if t.get("kind") == INTROSPECTION:
        # Named, or the model takes the empty prompt for a broken task.
        what = "self-check" + (f": {what}" if what else "")
    if t.get("check"):
        what = f"[check: {task_check.describe(TaskCheck(**t['check']))}] {what}".strip()
    return what


def task_line(t: dict, due_now: bool = False) -> str:
    """One task as manage_tasks lists it and the self-check wake shows it."""
    when = f"cron {t['cron']}" if t.get("cron") else "once"
    what = _task_what(t)
    # The task the current wake was handed. Its stored `last_run` is the
    # PREVIOUS occurrence of a recurring task, and reported here as-is it reads
    # as this run's outcome: shown "last run 07:31: acted — Task completed:
    # Sent a heart image", the 17:01 wake sent the confirmation again and drew
    # nothing. Neither field is true of the run in progress, so neither is shown.
    if due_now:
        return (f"- {t['id']} | RUNNING NOW — this is the wake that must carry "
                f"it out, nothing has been done for it yet | {when} | {what}")
    # Spelled out, not raw ISO: handed "2026-08-03" the model narrated it to the
    # user as "Saturday 3 August" (it is a Monday). It cannot do calendar
    # arithmetic, so it must not be asked to.
    nxt = (_when_summary(t) if t.get("next_at")
           else ("done" if not t.get("enabled", True) else "not scheduled"))
    line = f"- {t['id']} | next: {nxt} | {when} | {what}"
    if t.get("last_run"):
        line += (f"\n    last run {t['last_run']}: {t.get('last_result') or '?'}"
                 + (f" — {t['last_reply']}" if t.get("last_reply") else ""))
    return line


async def manage_tasks_handler(
    action: str = "", prompt: str = "", cron: str = "", in_s=None, at: str = "",
    task_id: str = "", agent_id: str = "", check=None, executor=None, _tasks=None,
    **kwargs,
) -> str:
    """List/add/update/delete scheduled tasks — the caller's own by default.

    Scoped to the caller unless it holds ``schedule_others``, in which case
    ``agent_id`` selects another agent from the set the schema offered (see
    _target_agent); without the grant that parameter does not exist in the schema
    and is refused here too. ``_tasks`` is bound at registration time
    (functools.partial), never by the model.

    ``check`` (Task.check) is kept as given on update; an object with no tool
    removes it."""
    if _tasks is None:
        return "ERROR: task store not available"
    agent = getattr(executor, "agent", None)
    if agent is None:
        return "ERROR: No executor context available"
    act = (action or "").strip().lower()
    if act not in ("list", "add", "update", "delete"):
        return f"ERROR: invalid action {action!r} (use list, add, update or delete)"
    aid, err = _target_agent(executor, agent_id)
    if err:
        # add/update must fail with the "nothing was scheduled" opener like every
        # other rejection, or the model reports success it never got.
        return (f"{_NOT_SCHEDULED} {err} {_RETRY_NOW}"
                if act in ("add", "update") else f"ERROR: {err}")
    mine = aid == agent.id
    # Whose tasks these are, in the second or third person: told "your tasks" for
    # someone else's list, the model relays it to the user as its own schedule.
    owner = "Your" if mine else f"Agent '{aid}': its"
    doer = "your future self" if mine else f"agent '{aid}'"
    holder = "you have" if mine else f"agent '{aid}' has"
    # A task of a disabled agent never runs, and nothing in the chat says so.
    # From the STORE, not from executor.agent, which was loaded when the turn
    # started.
    stopped = not (executor.stores.agents.get(aid) or {}).get("enabled", True)
    off_note = ("you are disabled" if mine else f"agent '{aid}' is disabled") + \
        ", so none of these tasks will run until the user enables " + \
        ("you" if mine else "it") + " again."

    if act == "list":
        rows = _tasks.list_all(aid)
        if not rows:
            if mine:
                return ("You have no scheduled tasks. Use action 'add' with a prompt "
                        "and either in_s (one-off) or cron (recurring) to create one.")
            return (f"Agent '{aid}' has no scheduled tasks. Use action 'add' with "
                    f"agent_id '{aid}', a prompt and either in_s (one-off) or cron "
                    "(recurring) to create one.")
        head = f"{owner} scheduled tasks ({len(rows)}):"
        if stopped:
            head += f" NOTE: {off_note}"
        # Only the caller's OWN due tasks: another agent's wake is not this turn.
        due = set(getattr(executor, "due_task_ids", None) or ()) if mine else set()
        return head + "\n" + "\n".join(
            task_line(t, t.get("id") in due) for t in rows)

    # -- the task being changed must exist and belong to the target agent
    current = None
    if act in ("update", "delete"):
        if not (task_id or "").strip():
            return f"ERROR: 'task_id' is required for {act} (use action 'list' to see the ids)"
        current = _tasks.get(task_id.strip())
        # A background job is a delegation in flight, not a task: listing
        # never shows one, so an id that names one is as unknown as any other.
        if current is None or current.get("agent_id") != aid or current.get("job"):
            return (f"ERROR: {holder} no task with id {task_id!r} "
                    "(use action 'list'"
                    + ("" if mine else f" with agent_id '{aid}'") + ")")

    if act == "delete":
        _tasks.delete(current["id"])
        return f"Task {current['id']} cancelled ({_task_what(current)})."

    # -- add / update share the schedule parsing
    schedule: dict = {}
    if (cron or "").strip():
        try:
            cron_parser.parse(cron.strip())
        except ValueError as e:
            return (f"{_NOT_SCHEDULED} Invalid cron expression: {e}. "
                    f"{_CRON_HINT} {_RETRY_NOW}")
        schedule = {"cron": cron.strip(), "at": ""}
    elif (at or "").strip():
        try:
            when = datetime.fromisoformat(at.strip())
        except ValueError:
            return (f"{_NOT_SCHEDULED} 'at' must be an ISO timestamp "
                    f"(e.g. 2026-07-30T18:15), got: {at!r}. {_RETRY_NOW}")
        if when.tzinfo:
            # With an offset it names one instant: stored in the naive
            # installation clock like everything else.
            when = when.astimezone(app_config.now_in_timezone().tzinfo).replace(tzinfo=None)
        # A past 'at' is almost always a hallucinated clock: the model has no
        # reliable "now" and reuses a time it saw earlier in the conversation
        # (observed: it echoed the 16:23 from its own previous reply at 16:42).
        # Left alone the task is due on the spot, so it fires immediately
        # instead of when asked — while the reply the user reads still promises
        # the later time. Refuse, and hand back the real clock so the retry can
        # be right. The tolerance covers minute-rounding and skew.
        now = app_config.now_local()
        if when < now - timedelta(seconds=90):
            return (f"{_NOT_SCHEDULED} 'at' is in the past "
                    f"({when.isoformat(timespec='minutes')}); it is now "
                    f"{now.isoformat(timespec='seconds')}. Pass a future timestamp, "
                    f"or use in_s for a delay relative to now. {_RETRY_NOW}")
        schedule = {"at": when.isoformat(timespec="seconds"), "cron": ""}
    elif in_s is not None:
        try:
            seconds = max(0, int(in_s))
        except (TypeError, ValueError):
            return (f"{_NOT_SCHEDULED} 'in_s' must be a number of seconds, "
                    f"got: {in_s!r}. {_RETRY_NOW}")
        due = app_config.now_local() + timedelta(seconds=seconds)
        schedule = {"at": due.isoformat(timespec="seconds"), "cron": ""}
    elif act == "add":
        return (f"{_NOT_SCHEDULED} No schedule given: pass in_s (a delay in "
                f"seconds), at (an ISO timestamp) or cron (recurring). "
                f"{_CRON_HINT} {_RETRY_NOW}")

    # A skill only the user may start (disable-model-invocation) is not the
    # prompt of a task a model writes: the wake would start it for the model.
    invoked = skills.invocation(prompt or "")
    if invoked and not all(s.model_invocable for s in invoked.skills):
        return (f"{_NOT_SCHEDULED} /{invoked.skills[0].id} can be started only "
                "by the user, not by a task you schedule.")
    if act == "add":
        if not (prompt or "").strip() and not check:
            # Observed: the model put the task's NAME in task_id and left prompt
            # empty. Name the parameter it actually needs, and show the shape.
            return (f"{_NOT_SCHEDULED} The 'prompt' parameter is missing: it is "
                    f"the instruction {doer} will be given (task_id is "
                    "not a name, it identifies an EXISTING task). Example: "
                    "action='add', prompt='check the disk space', "
                    f"cron='0 9 * * 1'. {_RETRY_NOW}")
        data = {"id": _tasks.new_id(), "agent_id": aid, "prompt": (prompt or "").strip(),
                "source": "agent", **schedule}
    else:
        data = {**current, **schedule, "enabled": True}
        if (prompt or "").strip():
            data["prompt"] = prompt.strip()
    if check is not None:
        data["check"] = check

    try:
        task = Task(**data)
    except ValueError as e:
        return f"{_NOT_SCHEDULED} {e} {_RETRY_NOW}"
    refused = task_check.problem(
        task.check, (executor.stores.agents.get(aid) or {}).get("tools", []),
        executor.tool_registry)
    if refused:
        return f"{_NOT_SCHEDULED} Invalid check: {refused}. {_RETRY_NOW}"
    saved = _tasks.save(task)
    verb = "created" if act == "add" else "updated"
    out = f"Task {saved['id']} {verb}"
    if not mine:
        # Named in the confirmation, not only in the call: this line is what the
        # model repeats to the user, and "task created" for someone else's agent
        # reads as its own.
        out += f" for agent '{aid}'"
    out += f": {_task_what(saved)}\nNext run: {_when_summary(saved)}"
    if saved.get("cron"):
        out += f" (recurring, cron {saved['cron']})"
    if stopped:
        out += f"\nNOTE: {off_note}"
    return out
