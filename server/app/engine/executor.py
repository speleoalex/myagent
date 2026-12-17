from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from app import config, restore_points, skills
from app.engine import embedding, imagegen, prompts, trace
from app.models import CHAT_KIND, Agent, ChatMessage, ChatResponse, ModelConfig
from app.engine.default_model import resolve_default
from app.engine.llm_provider import LLMProvider
from app.engine.reasoning import ReasoningSplitter
from app.engine.toolcall_parser import parse_tool_calls_from_text, stray_tool_call
from app.tools import resources as resource_channel
from app.tools.registry import ToolRegistry
from app.storage.attachments import store_attachment
from app.storage.memory import MemoryStore, topic_slug
from app.storage.sessions import DELEGATION_TOOL, now_iso as _now_iso
from app.storage.store import JsonStore

log = logging.getLogger(__name__)


# How many of a delegatable agent's tools the "Available Agents" directory names
# before summarizing the rest. An MCP wildcard (mcp:<server>/*) can expand to
# dozens, and this block goes into a router agent's prompt on every single turn.
_DIRECTORY_TOOLS_PER_AGENT = 12

# How many contact names notify_user's 'to' parameter lists as an enum. Above this
# the enum is dropped entirely and the model goes back to discovering names from the
# tool's error, which lists candidates too: the text protocol renders an enum
# truncated to 20 values with no sign that it was cut (see _build_tools_prompt), and
# a silently shortened address book is worse than none — the missing name is
# unaskable rather than merely unknown.
_NOTIFY_TARGETS_MAX = 20

# The tools about an agent's own schedule, and therefore the ones that gain an
# ``agent_id`` parameter when Agent.schedule_others is on. Their tool.json says
# "your own": _with_scheduling_targets amends the description in the same pass
# that adds the parameter, so the schema and the prose can never disagree.
_SCHEDULING_TOOLS = ("manage_tasks", "autonomy_control")

# The gate of Agent.lazy_tools: the one schema an agent with the flag on
# starts its turn with. Named here rather than looked up, because three
# separate rules key on it (it is exempt from max_tool_calls, its round is
# refunded, and it is injected without a grant).
_ACTIVATE_TOOLS = "activate_tools"

# What a turn from a messaging channel is told about a tool that changes
# MyAgent (AgentExecutor.external): held, but not from there.
_FROM_CHANNEL = ("changes MyAgent: not from a messaging channel. "
                 "The user can ask for it in the web chat.")

# The delivery tool of an unattended turn. When a wake spends its whole
# max_tool_calls on gathering, the reply it is forced into reaches nobody (the
# wake prompt says so: the reply is only logged). So the budget check offers ONE
# extra round in which this is the only tool, and lets up to _DELIVERY_CALLS_MAX
# calls to it through — one per recipient, `to` takes a single name. Measured
# on a production install, 2026-09-21: a sysadmin agent hit the limit at call
# 21 in both runs of its daily report (6 of the 22 calls were the same
# time-tracking query cut in 2-day windows), wrote "non ho potuto inviare la
# notifica" and the report stayed in the log.
NOTIFY_USER = "notify_user"
_DELIVERY_CALLS_MAX = 3

# The same reserved round, for an ATTENDED turn whose user asked for a document.
# The forced reply does reach them, but it cannot be the PDF: observed on the
# catasto mailbox, 2026-11-11, an agent asked for "un report pdf" spent 25 calls
# out of 25 querying and answered with the report as mail text. The round costs
# nothing when no document was asked: it replaces the forced answer, and a
# model that just answers ends the turn as before.
_WRITE_PDF = "write_pdf"

# The reserved round is a CONCEPT, not a pair of ids: any tool can declare
# itself the one that produces the turn's artifact with `"delivery": true` in
# its tool.json, and this order only breaks ties between the ones an agent
# holds. Reported on the Orin, 2026-11-27 by the agent doing the daily work
# there (deepseek-v4.1-flash, not a small model): a turn spent its tool budget
# reading records and could not `file_write` the `todo.md` it already had the
# content for — the round existed, but only for notify_user and write_pdf.
#
# The plain writer comes first because the refused call outranks this list
# anyway (see _delivery_tool): an agent asked for a PDF calls write_pdf, and the
# call being refused is a better signal than any ordering. Measured end to end
# against Qwen3-VL-4B: with write_pdf leading, a turn asked for `notes.md` got
# the PDF tool offered, declined it, and answered in prose.
_DELIVERY_ORDER = ("file_write", "file_edit", "file_append", _WRITE_PDF)

# When the countdown starts riding the last tool result of a round.
#
# A fixed 2 was a dashboard lit with the engine off: the agent using it said the
# only decision left at that point is which call to spend, and it is right — one
# read plus one write leaves nothing to reorder. A QUARTER of the budget (never
# below 2, never above 5) is where the model can still choose: with 20 calls it
# is told at 5, which is two or three reads of room to stop and deliver.
# Fired at that count and once more at 1, so a long turn meets it twice and a
# short one never.
_BUDGET_WARN_FRACTION = 0.25
_BUDGET_WARN_MIN = 2
_BUDGET_WARN_MAX = 5


def _budget_warn_at(max_tool_calls: int) -> int:
    """The count at which the countdown first appears for this budget."""
    return max(_BUDGET_WARN_MIN,
               min(_BUDGET_WARN_MAX, int(max_tool_calls * _BUDGET_WARN_FRACTION)))

# Cap (chars) on the quoted transcript of history turns another agent answered
# (see _split_history). Generous on purpose: the user's rule is that the agent
# sees the whole conversation, and this is the channel those turns travel on.
_FOREIGN_CONTEXT_MAX = 6000

# Every injected string lives in app.engine.prompts — see its docstring for why
# the scaffolding markers in particular must have exactly one definition.
_FORCE_ANSWER_PROMPT = prompts.FORCE_ANSWER
_MALFORMED_CALL_PROMPT = prompts.MALFORMED_CALL
_REPEATED_CALLS_PROMPT = prompts.REPEATED_CALLS
#: After this many calls to the SAME tool in one turn, each further result
#: carries prompts.REPEATED_TOOL_NOTE. 3 because two pages of a document is
#: normal reading and ten is the loop this exists for.
_REPEAT_TOOL_NUDGE_AT = 3
_MAX_MALFORMED_RETRIES = 2


def newest_turns(messages: list[dict], budget: int, estimate) -> list[dict]:
    """The most recent whole turns of ``messages`` that fit in ``budget``
    tokens, oldest first. A turn starts at a user message. The newest turn
    always enters, every message of it cut by the same factor when it alone is
    over budget, with the cut declared: a chat whose last exchange vanished
    would answer a follow-up blind. ``estimate(text)`` returns tokens.

    The single rule for "how much history fits": the prompt build and
    autonomy.task_history both use it."""
    turns: list[list[dict]] = []
    for m in messages:
        if m.get("role") == "user" or not turns:
            turns.append([])
        turns[-1].append(m)
    kept: list[dict] = []
    used = 0
    for turn in reversed(turns):
        cost = sum(estimate(m.get("content") or "") for m in turn)
        if used + cost <= budget:
            kept[:0] = turn
            used += cost
            continue
        if not kept:
            scale = max(budget, 1) / cost
            kept = [{**m, "content": _cut(m.get("content") or "", scale)} for m in turn]
        break
    return kept


def _cut(text: str, scale: float) -> str:
    keep = int(len(text) * scale)
    return text if keep >= len(text) else text[:keep].rstrip() + " … [cut]"


async def _to_wav(raw: bytes) -> bytes | None:
    """``raw`` audio in any container as 16 kHz mono wav, or None. The output
    goes to a file, not a pipe: on a pipe ffmpeg cannot seek back to write the
    sizes in the wav header, and decoders read the result differently."""
    if not shutil.which("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in", Path(tmp) / "out.wav"
        src.write_bytes(raw)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(src),
            "-ar", "16000", "-ac", "1", str(dst),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(proc.wait(), timeout=60)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return None
        if proc.returncode != 0 or not dst.exists():
            return None
        return dst.read_bytes()


def _parsed_args(tc: dict) -> dict | None:
    """A tool call's arguments, None when they are not a JSON object."""
    raw = tc["function"].get("arguments", "{}")
    if isinstance(raw, dict):
        return raw
    try:
        args = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return args if isinstance(args, dict) else None


def _tool_call_args(tc: dict) -> dict:
    """A tool call's arguments as a dict — {} when they don't parse."""
    return _parsed_args(tc) or {}


# How many delegations of one round run at the same time. A guard, not a
# design limit: a model that fans out to more gets them in batches of this size.
_DELEGATIONS_AT_ONCE = 4

#: The number of the tool call the current task is running, unique in its
#: turn (the index of the trace step it becomes). Delegations of one round run
#: together, so what a sub-agent sends back — its events, its trace — must say
#: which call it answers; the handler reaches the executor with no call in
#: hand, and each call is its own task. Same shape as channel_sessions._HELD.
_CALL: ContextVar[int | None] = ContextVar("myagent_tool_call", default=None)

#: The events of a sub-agent its caller's stream shows (see push_sub_event).
#: `done` is dropped (its payload is the returned reply + record_sub_trace) and
#: `notice` never fires below depth 0. `error` IS forwarded so the user sees a
#: sub-agent fail while it happens, not only in the parent's tool result.
_FORWARDED_SUB_EVENTS = {"token", "reasoning", "clear_tokens",
                         "tool_start", "tool_result", "error"}


def _started_together(tool_calls: list[dict], index: int) -> list[dict]:
    """The calls to start when the round reaches ``index``: that one and, when
    it is a delegation, the delegations right after it. Only delegations: any
    other two tools may depend on each other (write a file, then read it). One
    whose arguments do not parse ends the run, and is refused at its own turn."""
    batch = [tool_calls[index]]
    if _tool_call_name(batch[0]) == DELEGATION_TOOL:
        for tc in tool_calls[index + 1:index + _DELEGATIONS_AT_ONCE]:
            if _tool_call_name(tc) != DELEGATION_TOOL or _parsed_args(tc) is None:
                break
            batch.append(tc)
    return batch


def _step_summary(step: dict) -> dict:
    """The lightweight projection of a trace step used for SSE tool_result
    events and ChatResponse.tool_results (full results stay in the trace).
    `resources` and `sources` ride along when present: they ARE the lightweight
    form (path + metadata, never content) and the UI renders them live from
    this event."""
    out = {k: step[k] for k in ("tool", "arguments", "result_preview")}
    for key in ("resources", "sources"):
        if step.get(key):
            out[key] = step[key]
    return out


def _tool_call_name(tc: dict) -> str:
    return ((tc.get("function") or {}).get("name") or "")


def _tool_call_key(tc: dict) -> tuple[str, str]:
    """Normalize a tool call into a hashable (name, args) key for dedup."""
    name = tc["function"]["name"]
    raw = tc["function"].get("arguments", "{}")
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
        # For call_agent, dedup by (agent_id, message): the SAME agent may be
        # called again with a DIFFERENT message (multi-step orchestration), but
        # an identical repeat is still skipped (prevents model looping).
        if name == "call_agent" and isinstance(args, dict) and "agent_id" in args:
            return (name, json.dumps(
                {"agent_id": args["agent_id"], "message": args.get("message", "")},
                sort_keys=True,
            ))
        return (name, json.dumps(args, sort_keys=True))
    except (json.JSONDecodeError, TypeError):
        return (name, str(raw))


def _need_met(need: str, agent: dict) -> bool:
    """Whether the setup a tool declares in tool.json ``needs`` is in place.

    Without it the tool can only answer ERROR, so it is no capability to route
    on (measured on a fresh install: "who was Leonardo da Vinci" went to the
    librarian, which spent five calls and 66 s on an empty library). The
    agent's OWN turn still gets the tool: its error says what to set up. An
    unknown need never hides a tool, a typo must not make one vanish."""
    if need == "library":
        # local_search/local_read search the agent's folder before the library.
        folder = agent.get("folder")
        if isinstance(folder, dict) and folder.get("path"):
            return True
        try:
            with os.scandir(config.LIBRARY_DIR) as entries:
                return any(not e.name.startswith(".") for e in entries)
        except OSError:
            return False
    if need == "image_model":
        return bool(imagegen.image_model_id())
    return True


def directory_entry(a: dict, tool_registry: ToolRegistry) -> str | None:
    """One ``- {id}: {desc} [tools: ...]`` line for a raw agent dict — shared
    by the delegation directory (_build_agents_directory) and the auto-route
    classifier (engine.agent_router), so the two never describe the same agent
    differently. Tool resolution goes through ``get_definitions_for_agent()``,
    the same call the agent's own turn uses: disabled or uninstalled tools drop
    out, and MCP wildcards are expanded — a tool the agent cannot actually run
    is not a capability. Nor is one whose ``needs`` is unmet (_need_met), and
    an agent left with none of its tools for that reason is no target at all:
    None, and both callers leave it out."""
    desc = a.get("description") or a.get("name", "")
    declared = a.get("tools") or []
    resolved = tool_registry.get_definitions_for_agent(declared)
    defs = [d for d in resolved if _need_met(d.get("needs", ""), a)]
    if resolved and not defs:
        return None
    if defs:
        # Capped: one MCP wildcard can expand to dozens of tools.
        # The reader only needs enough to choose an agent.
        shown = [d["id"] for d in defs[:_DIRECTORY_TOOLS_PER_AGENT]]
        extra = len(defs) - len(shown)
        can = ", ".join(shown) + (f", +{extra} more" if extra > 0 else "")
    elif declared:
        # Declared but unresolvable: an MCP server that is down, or a
        # deleted tool folder. Say so instead of claiming it has none.
        can = "none reachable right now"
    else:
        can = "no tools — answers from its own model"
    return f"- {a['id']}: {desc} [tools: {can}]"


def lendable(definition: dict) -> bool:
    """Whether the user may lend this tool to a web chat's agent
    (AgentExecutor.chat_tools): any but the gate, which grants nothing, and
    those that change MyAgent ("restore_point": true). Lent, those would come
    without the managing agent's prompt, budget and model, and the restore
    point and the channel barrier read the agent's own grant."""
    return not definition.get("restore_point") and definition["id"] != _ACTIVATE_TOOLS


def changes_myagent(tool_registry: ToolRegistry, tool_id: str) -> bool:
    """Whether a tool rewrites agents, tools or code: ``"restore_point": true``
    in its tool.json."""
    return bool((tool_registry.get_definition(tool_id) or {}).get("restore_point"))


def granted_tools(tool_registry: ToolRegistry, tools: list[str], external: bool) -> set[str]:
    """An agent's tool grants with group wildcards (``<category>/*``)
    expanded: the wildcard-aware form of ``x in agent.tools``. In a turn from
    outside (``external``) without the tools that change MyAgent."""
    granted = set(tool_registry.expand_tool_ids(tools))
    if external:
        granted = {tid for tid in granted if not changes_myagent(tool_registry, tid)}
    return granted


def invocation_refusal(invoked: skills.Invocation, agent: Agent, granted: set[str],
                       external: bool, stores: "Stores", tool_registry: ToolRegistry) -> str:
    """Why a turn of ``agent``, holding ``granted``, cannot run the skills
    the user invoked, as the ERROR they read, or "". Decided before any
    model call: a model handed instructions it cannot follow improvises
    with what it has. A bot's command menu asks it too
    (channel_turn.channel_skills), so it lists only what the turn runs."""
    if invoked.body_bytes > skills.MAX_PINNED_BYTES:
        return (f"ERROR: /{invoked.skills[0].id} is larger than "
                f"{skills.MAX_PINNED_BYTES // 1024} KB.")
    for skill in invoked.skills:
        # An id no agent has here is ignored: a skill written for Claude
        # Code names its sub-agent types.
        other = (stores.agents.get(skill.agent)
                 if skill.agent and skill.agent != agent.id else None)
        if other is not None:
            off = "" if other.get("enabled", True) else ", which is switched off"
            return f"ERROR: /{skill.id} runs on agent '{skill.agent}'{off}."
        missing = sorted(set(skill.tools) - granted)
        if not missing:
            continue
        held = set(tool_registry.expand_tool_ids(agent.tools))
        if external and set(missing) <= held:
            return f"ERROR: /{skill.id} {_FROM_CHANNEL}"
        holders = [a["id"] for a in stores.agents.list_all()
                   if a.get("enabled", True) and set(missing)
                   <= set(tool_registry.expand_tool_ids(a.get("tools", [])))]
        return (f"ERROR: /{skill.id} needs {', '.join(missing)}. Agent "
                f"'{agent.id}' does not have {'it' if len(missing) == 1 else 'them'}."
                + (f" Agents that do: {', '.join(holders)}." if holders else ""))
    return ""


@dataclass
class Stores:
    agents: JsonStore
    models: JsonStore
    # Per-agent long-term memory (None = memory subsystem not wired, e.g. in tests).
    # Carried here so sub-agents inherit the pointer via create_for_agent —
    # access is still gated per-agent by Agent.memory_enabled.
    memory: MemoryStore | None = None


def _refuse_image_model(cfg: ModelConfig, where: str) -> None:
    """A model that is not kind=chat (an image generator, an embedder) can't
    serve a chat turn; say so before the first /v1/chat/completions comes back
    as a 404. The UI hides them from both pickers, but the id also travels in
    the request body and in agent files edited by hand; resolve_default has
    the same guard for the default."""
    if cfg.kind != CHAT_KIND:
        raise ValueError(
            f"'{cfg.name}' ({where}) is registered as a {cfg.kind} model and "
            "cannot answer a chat. Pick a chat model; image generators and "
            "embedders are chosen for their own purpose under Settings -> Models."
        )


async def resolve_model_for_agent(
    agent: Agent, stores: Stores, model_override: str | None = None,
    over_pin: bool = True,
) -> tuple[ModelConfig, str | None]:
    """Which model answers for this agent, and what to warn the user about.

    Its own function because the answer is asked for OUTSIDE a turn too: the
    chat has to know whether the model it is about to talk to can be told not
    to reason, and a second copy of this precedence would be a second set of
    rules to keep in step.
    """
    # Resolve the model. The sentinel "default" (or an unset model_id) means
    # "use the default model configured in Settings". Read config.settings
    # live — it's reassigned when settings are updated.
    #
    # Precedence: the system default, then the agent's own model, then
    # ``model_override`` (the web UI's chat selector), which wins over both
    # for the agent the user is talking to: a pick in the chat is the most
    # specific choice there is. ``over_pin=False`` is for an agent reached by
    # delegation (a sub-agent, a background job's worker): the chat's pick
    # still replaces its DEFAULT, but a specialist pinned to its own model
    # (vision, a bigger cloud model) keeps it, since the user picked a model
    # for the chat, not for every agent behind it. The override is loaded
    # directly, no resolve_default fallback and no notice: it is an explicit
    # pick, and silently swapping an explicit pick is exactly what the
    # notice machinery exists to prevent.
    #
    # An agent on the default otherwise goes through resolve_default, which
    # falls back to a reachable local model when the configured one is down
    # or gone — otherwise a fresh install (default: llama.cpp on :8080)
    # fails on the first message even with Ollama running. It never writes
    # settings, so the user's choice comes back the moment their backend
    # does.
    model_id = agent.model_id
    notice: str | None = None
    if model_override and (over_pin or model_id in ("", "default")):
        model_data = stores.models.get(model_override)
        if model_data is None:
            known = ", ".join(sorted(
                d.get("id", "") for d in stores.models.list_all())) or "none"
            raise ValueError(
                f"Model '{model_override}' (picked for this chat) no longer "
                f"exists. Pick another model, or set the chat back to the "
                f"default (available: {known})."
            )
        model_config = ModelConfig(**model_data)
        _refuse_image_model(model_config, "picked for this chat")
    elif model_id in ("", "default"):
        model_config, notice = await resolve_default(
            stores.models, config.settings.default_model_id)
    else:
        model_data = stores.models.get(model_id)
        if model_data is None:
            known = ", ".join(sorted(
                d.get("id", "") for d in stores.models.list_all())) or "none"
            raise ValueError(
                f"Model '{model_id}' no longer exists. Point this agent at "
                f"an existing model, or set it back to the default "
                f"(available: {known})."
            )
        model_config = ModelConfig(**model_data)
        _refuse_image_model(model_config, f"pinned on agent '{agent.id}'")
    return model_config, notice


class AgentExecutor:
    """Executes an agent: LLM call -> tool calls -> feed results -> repeat.

    run_stream() is the single implementation of the loop (an async generator
    of SSE-ready event dicts); run() drains it and returns the final
    ChatResponse for non-streaming callers (POST /api/chat, call_agent).
    """

    def __init__(
        self,
        agent: Agent,
        model_config: ModelConfig,
        tool_registry: ToolRegistry,
        stores: Stores,
        depth: int = 0,
    ):
        self.agent = agent
        self.model_config = model_config
        self.provider = LLMProvider(model_config)
        self.tool_registry = tool_registry
        self.stores = stores
        self.depth = depth
        # Tools run sandboxed (Agent.sandbox). The registry reads it at every
        # execution; create_for_agent also sets it for an agent called by a
        # sandboxed one.
        self.sandboxed: bool = bool(getattr(agent, "sandbox", False))
        # The device this turn's message came from (engine.device_tools), set
        # by whoever starts the turn and passed on by call_agent. None when
        # nobody is there to call: a wake, a channel, the non-streaming chat.
        self.device = None
        # The device tools THIS turn offers: id -> what the tool returns, and
        # id -> the device that runs it (this turn's, or a satellite).
        self._device_tools: dict[str, str | None] = {}
        self._device_of: dict = {}
        # The tools the user switched on for this chat with the web chat's "+"
        # (ChatRequest.tools), set by the chat router. One the agent holds is
        # shown from the first round, past the gate; one it lacks is LENT
        # (_lent), callable in this turn as if granted. Never passed on by
        # call_agent, nor set by a channel, a wake or a job: lending is the
        # owner's gesture, made where the owner is.
        self.chat_tools: list[str] = []
        self._lent: set[str] = set()
        # The tool calls running now, by call number (see _CALL): one, or
        # the delegations of a round that were started together.
        self._calls: dict[int, asyncio.Task] = {}
        # The restore point of this turn (_restore_point_first): taken once,
        # awaited by every call of the turn. None until the first call.
        self._restore_task: asyncio.Task | None = None
        # Live sub-agent events (agent_event envelopes, see push_sub_event);
        # drained by _follow WHILE the call_agent tool task runs, so the user
        # watches the sub-agent work instead of a frozen spinner.
        self._sub_events: asyncio.Queue[dict] = asyncio.Queue()
        # Full traces of the sub-agents called this turn, by call number.
        # Popped when building the parent's trace steps so the whole flow is
        # captured recursively.
        self._sub_traces: dict[int, dict] = {}
        # Attachments of the CURRENT user turn, kept so call_agent can forward
        # them to a sub-agent by index (see call_agent_handler). The tool-call
        # JSON only carries small indices — never the base64 blobs themselves.
        self._turn_attachments: list[dict] = []
        # Tokens the messages of THIS turn may cost (context_state `fit`),
        # measured once per turn; the memory and history shares are cut from
        # it. 0 = not measured, no cap.
        self._turn_fit = 0
        # Tokens still free after the last payload was fitted: what a tool that
        # sizes its own result (recall_conversation) takes a share of.
        self.free_room = 0
        # What sub-agents reported in the PREVIOUS turns of this chat
        # (storage.sessions.delegation_history), handed in per run by whoever
        # owns the session — the executor stays session-agnostic, exactly like
        # it does for memory_context. Quoted verbatim in the system prompt and
        # readable in full through recall_delegation.
        self._delegations: list[dict] = []
        # What THIS agent's own tools returned in the PREVIOUS turns
        # (storage.sessions.tool_history). Same reason as _delegations one
        # level down: a `tool` message never survives into conversation[], so
        # without this the model answers a follow-up from its own past PROSE.
        self._tool_results: list[dict] = []
        # Every text THIS turn has put in front of the model — system prompt
        # (previous tool results and delegations included), the history's user
        # messages, the user's message, each tool result as it arrives — but
        # never the model's own replies; kept by reference,
        # not copied. Read through saw_text(): notify_user downloads an
        # attachment URL only if it appears here. Observed 2026-11-05: asked
        # for a cave's PDF sheet, the model composed the address from the
        # pattern of other records with the cadastral number in place of the
        # id, and mailed the sheet of a DIFFERENT cave. A text that was never
        # shown cannot be "given", whatever later demotion does to messages.
        self.seen_texts: list[str] = []
        # (chat id, text) -> names of the files that went with it, for every
        # notification THIS turn delivered. Read and written by notify_user
        # (internal._deliver_once), which drops a second send of the same text
        # to the same person; reset with seen_texts at the start of a turn.
        self.notified: dict[tuple[str, str], set[str]] = {}
        # Turn-scoped system-prompt suffix (memory digest + findings +
        # attachments manifest), re-appended when the no-tools fallback
        # rebuilds the prompt.
        self._system_suffix: str = ""
        # Set by create_for_agent when the turn is running on a fallback model
        # instead of the configured default. Emitted once, as an SSE `notice`:
        # a silent substitution is a bug the user discovers months later.
        self.notice: str | None = None
        # The chat's per-request model pick (ChatRequest.model_override),
        # carried so call_agent propagates it to "default" sub-agents.
        self.model_override: str | None = None
        # The turn's reasoning decision (ChatRequest.reasoning). Unlike the
        # model pick this applies to a PINNED agent too: reasoning is a
        # property of whatever model ends up running, not a substitute for it.
        # Carried for the same reason though — a sub-agent that reasons when
        # the user switched reasoning off spends the turn on what was declined.
        self.reasoning = None
        # The turn's EXPLICIT choice only, which is what call_agent passes on.
        # `reasoning` above also holds this agent's own default
        # (Agent.reasoning), and that must not travel: a router that reasons
        # would switch it back on for a sub-agent configured without.
        self.reasoning_choice: bool | None = None
        # The reply will be read aloud (ChatRequest.spoken). Not passed on by
        # call_agent: a sub-agent's reply goes to its caller, not a speaker.
        self.spoken = False
        # True when nothing renders this turn: an autonomous wake, where the
        # reply is only logged and a file produced by a tool reaches the user
        # ONLY through notify_user(attachments=[...]). Set by the caller that
        # knows (AutonomyService._wake) and propagated to sub-agents by
        # call_agent_handler. It changes what the tool results CLAIM, never
        # what runs: "already displayed in the chat" is true of a web chat and
        # of a messaging channel, and is what talked the model out of
        # attaching the file it had just drawn (tools/resources.py:_note).
        self.unattended: bool = False
        # A turn from outside: a messaging channel (channel_turn), a job it
        # launched, an agent it called. The tools that change MyAgent itself
        # ("restore_point": true) are then neither offered nor run: whoever
        # can write to the bot is not necessarily the owner, and a channel has
        # no Keep button. Propagated like `unattended`.
        self.external: bool = False
        # The restore point this turn, or an agent it called, took before its
        # first tool (_restore_point_first): the way back from what it
        # changed, which an unattended turn reports (AutonomyService).
        self.restore_point: dict | None = None
        # The tasks THIS wake was handed, so manage_tasks can stop reporting a
        # recurring task's previous occurrence as its current state (see
        # task_line): that row is the agent's own memory of the job, and read
        # mid-run it says the job is done. Set alongside `unattended`, by the
        # same caller and for the same reason.
        self.due_task_ids: set[str] = set()
        # Where a background job launched in this turn reports, set by whoever
        # starts a turn that HAS a session (app.engine.jobs.reply_address).
        # None = no session to come back to (a sub-agent, a job's own turn):
        # call_agent is then never offered `background`.
        self.reply_to: dict | None = None
        # A report turn (app.engine.jobs): steps already done, which open the
        # trace as if this turn had made them (the job's delegation step), and
        # what the user message becomes in the history handed back — its first
        # line, the body being in that step.
        self.opening_steps: list[dict] = []
        self.history_message: str | None = None
        # A job turn that another turn will continue (B5): cut by the budget, it
        # writes a note for the next turn instead of a final answer.
        self.continues = False
        # Set by run_stream: which limit cut the last turn short, "" if none.
        self.budget_hit: str = ""
        # Tools whose schemas must be in the payload from the FIRST iteration,
        # even under Agent.lazy_tools: the caller's prompt names them, and a
        # prompt that says "use notify_user" while notify_user is not in the
        # list makes the whole turn hinge on the model guessing the right
        # category first. Measured on the Orin over 7 real wakes of `master`:
        # when its opening activate_tools picked 'autonomy' the task was
        # delivered 4/4, when it picked 'web' 0/3 — and in the failures it never
        # called notify_user at all, it researched how to send a Telegram photo
        # until max_tool_calls ran out. Ids, not categories: the caller knows
        # what it named, not where those tools happen to live.
        self.preload_tools: set[str] = set()
        # ---- Agent.lazy_tools turn state (all inert when the flag is off) ----
        # Every definition this agent was granted, whether or not it is being
        # sent right now. The text-protocol parser and the safety net read THIS,
        # never the filtered list: a model that names a tool it holds must be
        # obeyed, or a lazy agent would lose calls a non-lazy one executes.
        self._full_tool_defs: list[dict] = []
        # What can still be switched on, in catalogue order (see
        # ToolRegistry.activation_catalogue). Empty = the flag is off for this
        # turn, which is the single test the rest of the code uses.
        self._lazy_catalogue: list[dict] = []
        # Catalogue keys switched on so far. Grows only, and is cleared at the
        # start of every turn; _lazy_restore then switches back on the ones
        # the chat's last turns used, within Agent.sticky_tools_share.
        self._lazy_active: set[str] = set()
        # Single tools switched on without their category: what a skill
        # declares in its `tools` line (load_skill). Cleared with the above.
        self._lazy_tools: set[str] = set()
        # The skills this turn's gate offers (offered_skills), by id. Set even
        # when lazy_tools is off: an eager agent with skills gets the gate too,
        # listing only them.
        self._turn_skills: dict[str, skills.Skill] = {}
        # An activation happened since the last rebuild, so the loop has to
        # recompute the payload before the next LLM call.
        self._lazy_dirty: bool = False

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------

    def _build_trace(self, reply: str, iterations: int, steps: list[dict]) -> dict:
        """Assemble this agent's full execution trace."""
        # The RESOLVED model, not agent.model_id: every seed agent ships with
        # the "default" sentinel, so recording the agent's field would tell
        # the reader of a trace nothing about what actually served the turn.
        return {
            "agent_id": self.agent.id,
            "model_id": self.model_config.id,
            "iterations": iterations,
            "reply": reply,
            "steps": steps,
        }

    @staticmethod
    def _is_degenerate_reply(text: str) -> bool:
        """A final reply that is empty or just one of the plumbing markers means
        the model looped on tool calls (or echoed a marker) instead of answering.

        One of the two places that must recognize the markers the text-protocol
        path writes; both read them from app.engine.prompts."""
        t = (text or "").strip()
        return (not t) or t.startswith(prompts.ASSISTANT_MARKER_PREFIXES)

    @staticmethod
    def _reasoning_events(pieces: tuple[str, str, bool], answer: str, sep: str):
        """Turn one ReasoningSplitter output into SSE events.

        Returns ``(events, answer, reasoning_added, sep)``. Shared by the two
        streaming loops (a normal round and the forced synthesis) so they can't
        drift apart. ``sep`` separates the thinking of consecutive rounds, and
        is consumed by the first reasoning piece that actually appears."""
        answer_piece, reason_piece, reclassify = pieces
        events: list[dict] = []
        if reclassify and answer:
            # The chat template prefilled `<think>`: what we already streamed as
            # the answer was the model still thinking. Take it back.
            events.append({"type": "clear_tokens"})
            reason_piece = answer + reason_piece
            answer = ""
        added = ""
        if reason_piece:
            added = sep + reason_piece
            sep = ""
            events.append({"type": "reasoning", "data": added})
        if answer_piece:
            answer += answer_piece
            events.append({"type": "token", "data": answer_piece})
        return events, answer, added, sep

    def _synthesis_messages(self, messages: list[dict],
                            trace_steps: list[dict] | None = None) -> list[dict]:
        """Messages for a forced, no-tool answer: drop empty/dangling turns and
        append the instruction to answer from the tool results above.

        Tool results are RESTORED from `trace_steps`, which always holds the full
        text (_make_step), because a turn that looped on tools is both the one
        that triggers _fit_context and the one that needs this pass — writing the
        final answer from our own stubs would trade an expensive correct answer
        for a cheap vague one, in exactly the case this was built for. There is
        room: dropping `tools` frees the whole schema reserve.
        """
        full = {}
        for st in trace_steps or []:
            if isinstance(st.get("result"), str):
                full.setdefault(st.get("tool"), []).append(st["result"])
        pending = {k: list(v) for k, v in full.items()}
        clean = []
        for m in messages:
            if not (m.get("content") or m.get("tool_calls")):
                continue
            if (trace_steps and LLMProvider.is_tool_scaffolding(m)
                    and isinstance(m.get("content"), str)
                    and "… [cut at " in m["content"]):
                # Restore in order: the steps were recorded in the order their
                # results were appended, so the n-th stub of a tool maps to the
                # n-th step of that tool.
                tool = next((t for t in pending if t and t in m["content"]), None)
                if tool and pending[tool]:
                    restored = pending[tool].pop(0)
                    prefix = (prompts.TOOL_RESULTS_PREFIX + "\n"
                              if m.get("role") == "user" else "")
                    m = {**m, "content": prefix + restored}
            clean.append(m)
        # No tools at all, and the turn may well have been CUT rather than
        # finished: without saying so, the forced answer apologises for the
        # wrong thing ("I'll do it next time") instead of naming what is
        # missing. ONE message and not two: a second user turn right after it
        # would dilute the first, and a 4B follows the last instruction it
        # reads. The cut's own words go first — a turn stopped by the round
        # limit cannot be fixed by spending differently, and the model should
        # not be told otherwise — the "answer now" rule last.
        cut = self._cut_prompt(getattr(self, "budget_hit", ""))
        tail = (cut if self.continues else cut + "\n\n" + _FORCE_ANSWER_PROMPT) \
            if cut else _FORCE_ANSWER_PROMPT
        return clean + [{"role": "user", "content": tail}]

    def _cut_prompt(self, budget_hit: str) -> str | None:
        """What the model is told when a limit cut its turn, None if none did.
        A job that another turn continues gets JOB_CUT: told to wrap up for
        the user, it would write a final answer the next turn cannot work from."""
        if not budget_hit:
            return None
        if self.continues:
            return prompts.JOB_CUT
        return {"max_tool_calls": prompts.BUDGET_EXHAUSTED,
                "max_iterations": prompts.TURN_CUT}.get(budget_hit)

    def _synthesis_temp(self):
        return (self.agent.response_temperature
                if self.agent.response_temperature is not None else self.agent.temperature)

    def _make_step(self, tool: str, arguments, result: str,
                   resources: list[dict] | None = None,
                   sources: list[dict] | None = None,
                   call: int | None = None) -> dict:
        """Build one rich trace step (full result + nested sub-agent trace for
        call_agent). Takes the sub-trace recorded for call number ``call``."""
        step = {
            "tool": tool,
            "arguments": arguments,
            "result": result,
            "result_preview": (result or "")[:200],
            "ts": _now_iso(),
        }
        if resources:
            step["resources"] = resources
        if sources:
            step["sources"] = sources
        sub_trace = self._sub_traces.pop(call, None)
        if sub_trace:
            step["sub_trace"] = sub_trace
        return step

    def _debug_log(self, msg: str):
        """Append one line to the trace file, when tracing is on.

        config.debug_enabled() is asked EVERY time rather than cached: the
        switch lives in Settings and must take effect on the next turn, without
        a restart — a debug switch that needs one is useless exactly when you
        reach for it.
        """
        trace.log(msg)

    def _debug_reset(self, user_message: str):
        """Open a new TURN block in the narrative log.

        Appends — it used to truncate, so the file could only answer "what did
        the LAST turn do", while tracing is mostly opened to explain something
        that already happened.
        """
        if self.depth != 0:
            return
        trace.begin_turn(
            f"TURN  agent '{self.agent.id}'"
            f"  model {getattr(self.model_config, 'id', '?')}"
            f" ({getattr(self.model_config, 'model', '?')})",
            f"User: {trace.content(user_message)}")

    @classmethod
    async def create_for_agent(
        cls,
        agent_id: str,
        tool_registry: ToolRegistry,
        stores: Stores,
        depth: int = 0,
        model_override: str | None = None,
        reasoning: bool | None = None,
        spoken: bool = False,
        sandboxed: bool = False,
        delegated: bool = False,
    ) -> AgentExecutor:
        agent_data = stores.agents.get(agent_id)
        if agent_data is None:
            raise ValueError(f"Agent not found: {agent_id}")
        agent = Agent(**agent_data)

        model_config, notice = await resolve_model_for_agent(
            agent, stores, model_override,
            over_pin=depth == 0 and not delegated)
        executor = cls(agent, model_config, tool_registry, stores, depth)
        executor.notice = notice
        # Carried even when the override did not apply here (a delegated,
        # pinned agent): call_agent passes it down, so a "default" sub-agent
        # behind it still follows the chat's model choice.
        executor.model_override = model_override
        executor.reasoning_choice = reasoning
        executor.reasoning = agent.reasoning if reasoning is None else reasoning
        executor.spoken = spoken
        executor.sandboxed = executor.sandboxed or sandboxed
        return executor

    @property
    def reasoning(self) -> bool | None:
        """Reason on this turn? None leaves the model's own policy alone.

        A property, not a field, because the value's whole job is to reach
        ``self.provider`` — an executor whose reasoning flag quietly failed to
        apply is indistinguishable from one where the switch does nothing.
        """
        return self._reasoning

    @reasoning.setter
    def reasoning(self, value: bool | None) -> None:
        self._reasoning = value
        if value is not None:
            self.provider.reasoning = value

    # ------------------------------------------------------------------
    # Prompt building
    # ------------------------------------------------------------------

    @staticmethod
    def _build_tools_prompt(tool_defs: list[dict]) -> str:
        """Build a text description of available tools for models that don't
        support native tool calling. Instructs the model to respond with JSON."""
        if not tool_defs:
            return ""
        lines = [
            prompts.SECTION_TOOLS + prompts.TOOLS_PROTOCOL
        ]
        for td in tool_defs:
            schema = td.get("parameters", {})
            params = schema.get("properties", {})
            required = set(schema.get("required", []))
            parts = []
            for pname, pinfo in params.items():
                opt = "" if pname in required else ", optional"
                desc = pinfo.get("description", "")
                # Enums are constraints the model must see in text mode (the
                # native path carries them in the schema itself).
                if isinstance(pinfo.get("enum"), list) and pinfo["enum"]:
                    values = "|".join(str(v) for v in pinfo["enum"][:20])
                    desc = (desc + " " if desc else "") + f"(one of: {values})"
                items_enum = (pinfo.get("items") or {}).get("enum")
                if isinstance(items_enum, list) and items_enum:
                    values = "|".join(str(v) for v in items_enum[:20])
                    desc = (desc + " " if desc else "") + f"(any of: {values})"
                parts.append(f'{pname} ({pinfo.get("type", "string")}{opt}): {desc}')
            params_desc = ", ".join(parts)
            # Concrete example using this tool's real parameter names so small
            # models don't copy a generic placeholder key like "param".
            example_keys = list(required) or list(params.keys())[:1]
            example_args = {k: "..." for k in example_keys}
            example = json.dumps({"name": td["id"], "arguments": example_args}, ensure_ascii=False)
            lines.append(
                f"- **{td['id']}**: {td.get('description', '')}. "
                f"Parameters: {params_desc}\n  Example: {example}"
            )
        return "\n".join(lines)

    @staticmethod
    def _agent_can_call(caller_agent, target: dict) -> bool:
        """Whether ``caller_agent`` may delegate to ``target`` (a raw agent dict).

        Single source of truth for the delegation gate: the target must be
        enabled, marked ``callable`` (an absolute opt-out — even an explicit
        allowlist entry can't override it), not the caller itself, and either the
        caller allows all (``["*"]``) or lists the target's id explicitly."""
        if not target.get("enabled", True):
            return False
        if not target.get("callable", True):
            return False
        if target.get("id") == caller_agent.id:
            return False
        # Missing attribute ⇒ default ["*"] (back-compat). An *explicit* empty
        # list means "delegate to nobody" — don't coalesce it to ["*"].
        allow = getattr(caller_agent, "callable_agents", None)
        if allow is None:
            allow = ["*"]
        return "*" in allow or target.get("id") in allow

    def _delegation_targets(self) -> list[dict]:
        """Raw agent dicts this agent is allowed to delegate to, and that
        directory_entry lists: the call_agent enum and the directory must
        name the same agents."""
        return [a for a in self.stores.agents.list_all()
                if self._agent_can_call(self.agent, a)
                and directory_entry(a, self.tool_registry) is not None]

    @staticmethod
    def _agent_can_schedule(caller_agent, target: dict) -> bool:
        """Whether ``caller_agent`` may manage ``target``'s tasks.

        Single source of truth for the scheduling gate, the way _agent_can_call is
        for delegation: the caller must hold ``schedule_others``, and the target
        must be enabled, ``callable`` and someone else. ``callable`` is honored
        because scheduling a task IS making that agent run later — the same
        absolute opt-out delegation respects. Deliberately NOT filtered through
        ``callable_agents``: that list is the delegation allowlist, edited in
        another tab next to the switch that grants call_agent, and reusing it
        would make this flag silently inert for every agent that delegates to
        nobody (the default for agents created in the UI)."""
        if not getattr(caller_agent, "schedule_others", False):
            return False
        if not target.get("enabled", True):
            return False
        if not target.get("callable", True):
            return False
        return target.get("id") != caller_agent.id

    def _scheduling_targets(self) -> list[dict]:
        """Raw agent dicts whose schedule this agent may manage."""
        return [a for a in self.stores.agents.list_all()
                if self._agent_can_schedule(self.agent, a)]

    def _granted_tools(self) -> set[str]:
        """The agent's tool grants with group wildcards (``<category>/*``)
        expanded — the wildcard-aware form of ``x in self.agent.tools``.
        Without the tools that change MyAgent in a turn from outside, with
        those the user lent this chat (chat_tools)."""
        return granted_tools(self.tool_registry, self.agent.tools, self.external) | self._lent

    def _device_defs(self, remote: list) -> list[dict]:
        """The device tools this turn offers (Agent.device_tools): those of the
        device the message came from, then those of the always-reachable
        devices in ``remote``.

        A tool of the server wins a name collision, then the first device, and
        a tool that answers with a picture is offered only to a model that can
        see it."""
        self._device_tools, self._device_of = {}, {}
        if not self.agent.device_tools:
            return []
        vision = getattr(self.model_config, "supports_vision", True)
        defs = []
        for device in ([self.device] if self.device else []) + remote:
            for d in device.definitions():
                if (d["id"] in self._device_of
                        or self.tool_registry.get_definition(d["id"]) is not None
                        or (not vision and d["returns"] == "image")):
                    continue
                self._device_of[d["id"]] = device
                self._device_tools[d["id"]] = d["returns"]
                defs.append(d)
        return defs

    @staticmethod
    def _image_parts(resources: list[dict]) -> list[dict]:
        """The pictures among a tool's resources as content parts, read back
        from the workspace where the resource channel left them."""
        parts = []
        for item in resources:
            try:
                raw = (config.workspace_dir() / item["path"]).read_bytes()
            except (KeyError, OSError):
                continue
            url = f"data:{item['mime']};base64,{base64.b64encode(raw).decode()}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        return parts

    def _may_call(self, tool_id: str) -> bool:
        """Whether this agent may RUN ``tool_id``: the permission check.

        The definitions sent to the model are not one. A native provider can
        return a structured call to any name, and ToolRegistry.execute only
        asks whether the tool exists and is enabled, so without this an agent
        could run a tool it was never granted (shell_exec named by a prompt
        injected through a web page). The turn's definitions cover the MCP
        tools a ``mcp:<server>/*`` grant expands to; the grant, expanded again
        after a forced rescan, covers a tool created this turn inside a granted
        category (the scan is debounced). The gate is held by no one: it is
        callable when the turn offers it."""
        if self.external and changes_myagent(self.tool_registry, tool_id):
            return False
        if tool_id == _ACTIVATE_TOOLS and (self._lazy_catalogue or self._turn_skills):
            return True
        if any(d["id"] == tool_id for d in self._full_tool_defs):
            return True
        self.tool_registry.mark_dirty()
        return tool_id in self._granted_tools()

    def tool_env_overrides(self) -> dict[str, str]:
        """Per-agent environment for tool subprocesses.

        ONLY what the AGENT decides, never what the install decides: the
        resolved runtime paths come from config.tool_env() once at startup,
        and MYAGENT_WORKSPACE deliberately stays global — the resource channel
        (tools/resources.py, routers/files.py) has exactly one root, and a
        second one would make every [[resource:...]] marker written outside it
        vanish silently.

        An agent with nothing set returns {}, so its tools see the same
        environment they see today, key for key.

        The registry calls this once per tool execution (it holds executor=self
        already), which is also why the value is always fresh: nothing here is
        cached in the process-wide _tool_env.
        """
        env: dict[str, str] = {}
        folder = getattr(self.agent, "folder", None)
        if folder is not None and folder.path:
            env["MYAGENT_AGENT_DIR"] = folder.path
            if folder.index_ocr:
                env["MYAGENT_INDEX_OCR"] = "1"
        # Local-only, resolved per turn: app.engine.embedding owns that rule,
        # and IndexService reads the SAME one when it builds the index.
        env.update(embedding.resolve_embed_env(self.stores.models))
        # Where generate_image generates. Its sibling module owns the (looser)
        # rule about where that may be, and the api_key rides here rather than
        # in the tool's parameters — those are written by the model and handed
        # straight back to it in the turn's trace.
        env.update(imagegen.resolve_image_env(self.stores.models))
        # Same statement as the resource note, for the tools that phrase their
        # own delivery line in prose (the three image tools). A tool that does
        # not read it keeps printing what it prints today.
        if self.unattended:
            env["MYAGENT_UNATTENDED"] = "1"
        # Settings → AI-generated marking: file_write adds the marker line to
        # the HTML it writes. Here and not in config.tool_env(), which is fixed
        # at startup: the switch must take effect without a restart.
        if config.ai_marking_enabled():
            env["MYAGENT_AI_MARKING"] = config.AI_MARKING
        return env


    # ------------------------------------------------------------------
    # Public surface for internal tool handlers (app.tools.internal).
    # Handlers receive executor=self on dispatch; these methods are their
    # contract — they must never reach into _private state directly.
    # ------------------------------------------------------------------

    @property
    def turn_attachments(self) -> list[dict]:
        """The current user turn's attachments (what call_agent may forward)."""
        return self._turn_attachments

    def interrupted_turn(self, message: str, attachments: list[dict] | None,
                         partial: str) -> list[dict]:
        """The conversation entries for a turn stopped mid-answer: the request,
        built as a completed turn stores it, and what was already written.
        Without them the next message (often a correction of this one) reaches
        a model that never saw the question nor its own half answer. The
        attachments are this turn's materialized ones once the run got that
        far, so a file keeps the workspace path the answer may have cited."""
        asked = self._build_user_content(message, self._turn_attachments or attachments)
        return [{"role": "user", "content": self._flatten_content(asked) or ""},
                {"role": "assistant", "content": partial}]

    @property
    def delegations(self) -> list[dict]:
        """Past turns' sub-agent replies (what recall_delegation serves)."""
        return self._delegations

    def can_call(self, target: dict) -> bool:
        """Whether THIS agent may delegate to ``target`` (a raw agent dict)."""
        return self._agent_can_call(self.agent, target)

    def scheduling_target_ids(self) -> list[str]:
        """Ids of the agents whose tasks this agent may manage:
        exactly the enum the schema advertises, so manage_tasks and
        autonomy_control enforce what the model was offered."""
        return sorted(a["id"] for a in self._scheduling_targets())

    def record_sub_trace(self, trace: dict) -> None:
        """Keep a called agent's full trace for the step of the call that ran
        it, so the whole multi-agent flow is persisted recursively."""
        self._sub_traces[_CALL.get()] = trace

    def push_sub_event(self, agent_id: str, event: dict) -> None:
        """Queue one event of the sub-agent a call_agent is running, wrapped
        as agent_event, for live forwarding (drained by _follow).

        ``path`` names the agents from this level down and ``calls`` the call
        each was started by, so two delegations running at once — to the same
        agent, even — stay apart downstream. An event that is already an
        agent_event (a deeper delegation) is re-rooted, never double-wrapped:
        consumers see one envelope shape at any depth."""
        et = event.get("type")
        if et == "agent_event":
            inner = event.get("data") or {}
        elif et in _FORWARDED_SUB_EVENTS:
            inner = {"event": event}
        else:
            return
        self._sub_events.put_nowait({"type": "agent_event", "data": {
            "path": [agent_id] + list(inner.get("path") or []),
            "calls": [_CALL.get()] + list(inner.get("calls") or []),
            "event": inner.get("event"),
        }})

    def _launch(self, call: int, func_name: str, func_args: dict) -> None:
        """Start one tool call as a task, numbered ``call``; _follow waits for
        it. tool_registry.execute() never raises (its outer guard returns an
        ERROR string), so the task's result is always a string."""
        async def run() -> str:
            _CALL.set(call)
            if not self._may_call(func_name):
                log.warning("Agent '%s' called '%s', which it does not hold — refused",
                            self.agent.id, func_name)
                # Held, but not from here: said, so the model can tell the user.
                if self.external and changes_myagent(self.tool_registry, func_name):
                    return f"ERROR: '{func_name}' {_FROM_CHANNEL}"
                # Same text as a name the registry does not know: whether the
                # tool exists elsewhere is none of this agent's business.
                return f"ERROR: Unknown tool '{func_name}'"
            # The lazy-tools safety net, on the single funnel every execution
            # passes through. A model that names a tool its agent HOLDS gets it
            # run whether or not it remembered to switch the category on first
            # — the registry never gated execution on the definitions, and this
            # keeps a missed activation a round trip instead of a refusal.
            # Loading it here also means the schema is in the next payload, so
            # the model can correct a bad argument.
            self._lazy_autoload(func_name)
            failed = await self._restore_point_first(func_name)
            if failed:
                return failed
            if func_name in self._device_of:
                return await self._device_of[func_name].call(func_name, func_args)
            return await self.tool_registry.execute(func_name, func_args, executor=self)
        self._calls[call] = asyncio.create_task(run())

    def _changes_myagent(self) -> bool:
        """Whether this agent holds a tool marked ``"restore_point": true``
        in its tool.json: one that rewrites agents, tools or code. The whole
        grant, also from outside: the point covers its shell too."""
        return any(changes_myagent(self.tool_registry, tid)
                   for tid in self.tool_registry.expand_tool_ids(self.agent.tools))

    async def _restore_point_first(self, func_name: str) -> str:
        """Before the first tool of a turn of an agent that can change MyAgent,
        a restore point (app/restore_points.py). Every call of the turn waits
        for it, and what the agent then does with shell_exec or the file tools
        in the same turn is covered too. "" to go on; an ERROR when no point
        could be taken: nothing runs without the way back."""
        if func_name == _ACTIVATE_TOOLS:
            return ""
        if self._restore_task is None:
            if not self._changes_myagent():
                return ""
            self._restore_task = asyncio.create_task(asyncio.to_thread(
                restore_points.create, f"turn:{self.agent.id}"))
        try:
            point, _ = await asyncio.shield(self._restore_task)
        except Exception as e:
            log.exception("Agent '%s': no restore point taken", self.agent.id)
            return f"ERROR: no restore point could be taken ({e}); nothing was run."
        self.restore_point = self.restore_point or point
        return ""

    async def _follow(self, call: int):
        """Wait for a launched call, yielding ("event", ev) for every
        sub-agent event pushed meanwhile; the final item is ("result", str).

        The queue is one for the whole executor: while delegations run
        together, following the first also streams what the others send, each
        event naming its call. Cancellation (Stop button → CancelledError at
        our await) is answered in run_stream, which cancels every call still
        running — a delegated sub-agent must not keep generating headless
        after the user stopped the turn."""
        task = self._calls[call]
        while True:
            getter = asyncio.create_task(self._sub_events.get())
            done, _ = await asyncio.wait(
                {task, getter}, return_when=asyncio.FIRST_COMPLETED)
            if getter in done:
                # If task finished in the same wait, the next iteration's
                # wait returns immediately — no event is ever lost.
                yield ("event", getter.result())
                continue
            getter.cancel()
            try:
                await getter
            except asyncio.CancelledError:
                pass
            break
        # Flush events queued between the last wait wake-up and now.
        while not self._sub_events.empty():
            yield ("event", self._sub_events.get_nowait())
        del self._calls[call]
        yield ("result", task.result())

    def _build_agents_directory(self) -> str:
        """Compact directory of the agents this one may call: one line per
        agent — description + tool ids, nothing else. An agent can only act
        through the tools it holds, so that list is the part of "what it can
        do" the caller can rely on (a description is hand-written and may be
        vague, stale or empty). Line formatting (including tool resolution)
        lives in the module-level ``directory_entry``, shared with the
        auto-route classifier. This block lands in the router's prompt on
        every turn, so it stays as small as it can be."""
        entries = [directory_entry(a, self.tool_registry)
                   for a in self._delegation_targets()]  # never None here
        if not entries:
            return ""
        return "\n".join([
            prompts.SECTION_AGENTS.rstrip("\n"),
            prompts.AGENTS_PREAMBLE,
            *entries,
        ])

    def _with_delegation_targets(self, tool_defs: list[dict]) -> list[dict]:
        """Pin call_agent's ``agent_id`` to the ids this agent may reach.

        The prompt directory is advisory; constraining the schema is what keeps a
        model from inventing an id and burning an iteration on "agent not found".
        Definitions are cached by the registry, so the entry is deep-copied."""
        ids = sorted(a["id"] for a in self._delegation_targets())
        if not ids:
            return tool_defs
        out = []
        for td in tool_defs:
            if td.get("id") != "call_agent":
                out.append(td)
                continue
            td = copy.deepcopy(td)
            props = td.get("parameters", {}).get("properties", {})
            prop = props.get("agent_id")
            if isinstance(prop, dict):
                prop["enum"] = ids
                # The ids live in the enum and in the Available Agents block —
                # repeating them here would be a third copy on every turn.
                prop["description"] = "Agent to call (see Available Agents)"
            if self.may_background():
                props["background"] = {
                    "type": "boolean",
                    "description": "true for a long task: returns at once, the result arrives later"}
            out.append(td)
        return out

    def may_background(self) -> bool:
        """Is call_agent's ``background`` offered, and honoured, in this turn?
        Only to an agent granted it, and only in a turn whose session the
        result can come back to (see ``reply_to``)."""
        return bool(self.agent.background_jobs and self.reply_to and self.depth == 0)

    def _with_scheduling_targets(self, tool_defs: list[dict]) -> list[dict]:
        """Add the optional ``agent_id`` to manage_tasks / autonomy_control when
        this agent may act on others, pinned to the ids it may reach.

        The parameter is INJECTED rather than declared in tool.json: without the
        grant the schema must not even mention it, or every agent would be told
        about a capability its handler refuses — and a small model reads a
        parameter as an invitation. With the grant, the enum is what keeps it from
        inventing an id, exactly as for call_agent. Definitions are cached by the
        registry, so each entry is deep-copied before it is touched."""
        ids = self.scheduling_target_ids()
        if not ids:
            return tool_defs
        out = []
        for td in tool_defs:
            if td.get("id") not in _SCHEDULING_TOOLS:
                out.append(td)
                continue
            td = copy.deepcopy(td)
            props = td.setdefault("parameters", {}).setdefault("properties", {})
            props["agent_id"] = {
                "type": "string",
                "enum": ids,
                # What it is FOR, first, and the trigger phrase second. Measured
                # with a local model: a description opening with "Omit to act on
                # yourself" got exactly that — asked to "schedule X for agent
                # worker" it dropped the parameter and created the task on itself,
                # then reported success. A small model acts on the head of a
                # sentence, so the condition has to come before the exception.
                "description": "Which agent this call is about. Required whenever "
                               "the request names another agent ('schedule … for "
                               "agent X'); leave it out only when the request is "
                               "about yourself.",
            }
            # The tool.json prose says "your own"; left alone it contradicts the
            # parameter that was just added.
            td["description"] = (td.get("description", "").rstrip()
                                 + " If the request names another agent, pass its "
                                   "id as agent_id — without it this acts on you.")
            out.append(td)
        return out

    def _with_notify_targets(self, tool_defs: list[dict]) -> list[dict]:
        """Pin notify_user's ``to`` to the names in the address book.

        Same trade as ``_with_delegation_targets``: a handful of names in the schema
        costs ~15 tokens and lands the message in one call, where the alternatives
        cost more. A separate "list the contacts" tool would carry its own
        definition in every payload — more tokens than the enum it replaces — plus
        an iteration a small model tends to skip; a prompt section costs more than
        the enum for the same names and constrains nothing.

        The names come from a plugin, through the registry, and may be absent: no
        contacts (or too many) leaves the schema exactly as it is, and the tool's
        error still lists candidates. Definitions are cached by the registry, so the
        entry is deep-copied before it is touched.
        """
        provider = getattr(self.tool_registry, "notify_targets", None)
        if provider is None:
            return tool_defs
        targets = provider() or {}
        names = [n for n in (targets.get("contacts") or []) if n]
        channels = [c for c in (targets.get("channels") or []) if c]
        if not names or len(names) > _NOTIFY_TARGETS_MAX:
            names = []
        if not names and not channels:
            return tool_defs
        # Broadcast last: given a list, a small model reaches for the first value,
        # and "tell everyone" is the one choice that must be asked for.
        broadcast = targets.get("broadcast") or ""
        if names and broadcast and len(names) > 1:
            names = [*names, broadcast]
        out = []
        for td in tool_defs:
            if td.get("id") != "notify_user":
                out.append(td)
                continue
            td = copy.deepcopy(td)
            props = td.get("parameters", {}).get("properties", {})
            to = props.get("to")
            if names and isinstance(to, dict):
                # On the elements when 'to' is a list; on 'to' itself when an
                # older user-layer tool.json still declares a string.
                items = to.get("items") if to.get("type") == "array" else None
                (items if isinstance(items, dict) else to)["enum"] = names
            if channels and isinstance(props.get("channel"), dict):
                props["channel"]["enum"] = channels
            out.append(td)
        return out

    # ------------------------------------------------------------------
    # Lazy tool activation (Agent.lazy_tools)
    # ------------------------------------------------------------------
    #
    # The schemas are the fixed cost of a turn: every iteration resends the
    # whole array, and LLMProvider.context_state charges it twice, to `used`
    # AND to `reserve`. Measured over the 29 bundled tools the full schemas are
    # 7.9k tokens, 63% of which is `parameters` — the half that only matters at
    # the instant a tool is called. So the flag splits the catalogue (what I can
    # do) from the schema (how I call it), sends the first always and the second
    # on request.
    #
    # It is a VISIBILITY filter and nothing else. ToolRegistry.execute is not
    # gated by the definitions, _granted_tools() keeps returning the full
    # expanded grant, and a call to a tool that is held but not yet loaded is
    # honoured (see _launch). A mistake here costs a round trip,
    # never a capability.

    def _lazy_begin_turn(self, full_defs: list[dict]) -> None:
        """Reset the per-turn activation state and build the catalogue.

        Called once per turn, before the first payload. Leaves the catalogue
        empty — which every other method reads as "the flag is off" — when the
        agent did not ask for it, when it holds no tools, or when the gate tool
        itself is missing from the registry."""
        self._full_tool_defs = list(full_defs)
        self._lazy_active = set()
        self._lazy_tools = set()
        self._lazy_catalogue = []
        self._lazy_dirty = False
        self._turn_skills = self.offered_skills()
        if not getattr(self.agent, "lazy_tools", False) or not full_defs:
            return
        if self.tool_registry.get_definition(_ACTIVATE_TOOLS) is None:
            log.warning(
                "Agent '%s' asks for lazy tools but '%s' is not installed — "
                "sending every schema instead", self.agent.id, _ACTIVATE_TOOLS)
            return
        known = {d["id"] for d in full_defs}
        catalogue = []
        for entry in self.tool_registry.activation_catalogue(self.agent.tools):
            # A skill named like a category would make one gate key mean two
            # things: the category wins, and the skill is not offered.
            self._turn_skills.pop(entry["key"], None)
            # A catalogue entry that promises a tool this turn cannot serve (an
            # MCP server that failed to connect, a disabled tool) would be a
            # dead switch, so it is dropped rather than advertised.
            ids = [t for t in entry["tool_ids"] if t in known]
            if ids:
                catalogue.append({**entry, "tool_ids": ids})
        self._lazy_catalogue = catalogue
        # Switch on whatever holds a preloaded tool, before the first payload.
        # Whole categories, because that is the only unit the filter has: asking
        # for notify_user brings its two neighbours, which is the price of the
        # guarantee and still a fraction of the full set.
        for entry in catalogue:
            if any(t in self.preload_tools for t in entry["tool_ids"]):
                self._lazy_active.add(entry["key"])

    async def _lazy_restore(self, full_defs: list[dict],
                            recent_tools: list[str] | None) -> None:
        """Switch back on the categories this chat was just using, within
        ``Agent.sticky_tools_share`` of the room the model has for messages.

        ``recent_tools`` are the tool ids of the last few turns, most recent
        first (storage.sessions.recent_tools) — handed in by whoever owns the
        session, like the two histories. Measured on the Orin, 2026-12-03: a
        Telegram chat about one subject switched `web` on at every turn, and
        each time that was a whole round with the prompt re-processed from the
        top, because the schemas sit before everything else in it.

        The budget is a SHARE, so the rule scales by itself: on a 20k window
        10 % holds `web` and `autonomy` but not the ten file tools, on 8k it
        holds one light category, on a large window all of them. Most recent
        first; a category that does not fit is skipped and an older, lighter
        one may still enter. Whatever is left out is one ``activate_tools``
        away, exactly as before — this only ever saves a round."""
        share = getattr(self.agent, "sticky_tools_share", 0)
        if not self._lazy_catalogue or not recent_tools or not share:
            return
        sent = self._lazy_filter(full_defs)
        fit = (await self.provider.context_state(
            [], ToolRegistry.to_openai_format(sent) if sent else None))["fit"]
        budget = fit * share // 100
        by_id = {d["id"]: d for d in full_defs}
        restored = []
        for tool_id in recent_tools:
            entry = next((e for e in self._lazy_catalogue
                          if e["key"] not in self._lazy_active
                          and tool_id in e["tool_ids"]), None)
            if entry is None:
                continue
            cost = self._estimate_text_tokens(json.dumps(ToolRegistry.to_openai_format(
                [by_id[t] for t in entry["tool_ids"]])))
            if cost > budget:
                continue
            budget -= cost
            self._lazy_active.add(entry["key"])
            restored.append(f"{entry['key']} ({cost})")
        if restored:
            self._debug_log(f"  LAZY restored from recent turns: {', '.join(restored)}"
                            f" — {budget} tokens of the share left")

    def _lazy_gate_def(self) -> dict | None:
        """The ``activate_tools`` definition for right now, or None when there
        is nothing left to switch on (at which point the payload is simply the
        full set, exactly as without the flag).

        The catalogue rides in the ``category`` parameter: the keys as an
        ``enum`` so the model cannot invent one, the descriptions in the
        parameter's own description. That placement is what makes the text
        protocol work for free — _build_tools_prompt already renders an enum as
        ``(one of: …)``. Deep-copied, like every other schema rewrite here: the
        definitions live in the registry's cache, and an enum written in place
        would follow another agent into its turn."""
        remaining = [e for e in self._lazy_catalogue
                     if e["key"] not in self._lazy_active]
        offered = list(self._turn_skills.values())
        if not remaining and not offered:
            return None
        base = self.tool_registry.get_definition(_ACTIVATE_TOOLS)
        if base is None:
            return None
        td = copy.deepcopy(base)
        props = td.setdefault("parameters", {}).setdefault("properties", {})
        prop = props.get("category")
        if not isinstance(prop, dict):
            prop = {"type": "string"}
            props["category"] = prop
        prop["enum"] = [e["key"] for e in remaining] + [sk.id for sk in offered]
        # Each line leads with the tools it would switch on, and the group's
        # prose follows labelled as PURPOSE — not as a second member list. A
        # group's own description ("read, write, edit… files") tells a small
        # model nothing about WHERE write_pdf lives, and guessing a category
        # wrong costs a whole round — reported on the Orin, 2026-11-27. Ids
        # first, because the prose reads like a second, slightly different
        # enumeration; "for:" says which one is the list. The cost is about
        # fifty tokens across the whole catalogue.
        lines = [
            f"{e['key']} — tools: {', '.join(e['tool_ids'])}"
            + (f". For: {e['description']}" if e["description"] else "")
            for e in remaining
        ]
        parts = []
        if lines:
            parts.append("A category of tools, picked by what you need to DO:\n"
                         + "\n".join(lines))
        # Skills sit in the same enum, so there is ONE tool to learn. Their
        # wording asks for a match, not for a first call: the dedicated
        # use_skill tool said "call this FIRST" and Qwen3.5-4B loaded the
        # web-page skill for a Python script in 4 runs out of 4 (2026-12-03).
        if offered:
            parts.append("Or a skill: the instructions for one kind of job, "
                         "with its tools ready. Only when the request IS that "
                         "job:\n" + "\n".join(f"{sk.id} — {sk.description}"
                                               for sk in offered))
        prop["description"] = "\n".join(parts)
        return td

    def _lazy_filter(self, full_defs: list[dict]) -> list[dict]:
        """What to actually SEND: the gate plus the schemas already switched on.

        With the flag off it only adds the gate when the agent has skills. The
        gate goes first because on the first
        iteration it is the only thing the model can do."""
        if not self._lazy_catalogue:
            gate = self._lazy_gate_def()  # skills only, for an eager agent
            return [gate] + full_defs if gate is not None else full_defs
        visible: set[str] = set(self._lazy_tools)
        for entry in self._lazy_catalogue:
            if entry["key"] in self._lazy_active:
                visible.update(entry["tool_ids"])
        out = [d for d in full_defs if d["id"] in visible]
        gate = self._lazy_gate_def()
        return [gate] + out if gate is not None else out

    def _lazy_callable_defs(self, tool_defs: list[dict]) -> list[dict]:
        """Everything the model may INVOKE right now — wider than what is sent.

        The text-protocol parser and _looks_like_tool_call must work off this:
        scoped to the sent list, a local model that names a tool its agent holds
        but has not loaded would have its call silently read as prose, and the
        turn would end with an apology instead of the work."""
        if not self._lazy_catalogue:
            return tool_defs
        out = list(self._full_tool_defs)
        known = {d["id"] for d in out}
        out += [d for d in tool_defs if d["id"] not in known]
        return out

    def _is_gate_call(self, tool_call: dict) -> bool:
        """True for a call to the activation gate — the one tool that is free.

        It buys the model nothing on its own, so charging it against
        max_tool_calls (5 by default) would let the flag halve an agent's real
        work."""
        if not self._lazy_catalogue and not self._turn_skills:
            return False
        return (tool_call.get("function") or {}).get("name") == _ACTIVATE_TOOLS

    def _delivery_tool(self, tool_defs: list[dict],
                       preferred: tuple[str, ...] = ()) -> str | None:
        """The one tool the reserved round offers, if this agent holds it.

        Which tool is a property of the TOOL, not of the executor: anything
        whose tool.json says ``"delivery": true`` can be offered. ``preferred``
        is the strongest signal there is and comes first — the calls the budget
        just refused. A turn that was reaching for ``file_write`` gets
        ``file_write``, not whichever writer happens to head ``_DELIVERY_ORDER``.
        ``_DELIVERY_ORDER`` only breaks the remaining ties.

        An unattended turn is the one case still named here, because what it
        needs is not an artifact but a RECIPIENT — a wake's reply is only
        logged, and only notify_user leaves the machine.

        notify_user is excluded from the attended candidates on purpose: the
        reply already reaches the user, so an attended turn that can no longer
        work should say so in the reply, not open a second channel."""
        if self.continues:
            # Nothing is delivered halfway: the next turn goes on with the work.
            return None
        held = {d["id"]: d for d in tool_defs}
        if self.unattended:
            meta = held.get(NOTIFY_USER)
            if meta is None:
                return None
            if not meta.get("delivery"):
                # A wake's reply is only logged, so notify_user is the agent's
                # one way out. Losing it must not happen in silence just
                # because a tool.json lost a flag.
                log.warning("Agent '%s' holds %s but its tool.json has no "
                            "\"delivery\": true — unattended turns have nothing "
                            "to deliver with", self.agent.id, NOTIFY_USER)
                return None
            return NOTIFY_USER
        declared = [tid for tid, d in held.items()
                    if d.get("delivery") and tid != NOTIFY_USER]
        for tid in preferred:
            if tid in declared:
                return tid
        for tid in _DELIVERY_ORDER:
            if tid in declared:
                return tid
        # Sorted, not dict order: which tool wins here must be a rule a reader
        # can predict, not an artifact of how the agent's grant was written.
        return sorted(declared)[0] if declared else None

    @staticmethod
    def _delivery_prompt(tool_id: str) -> str:
        """The words the reserved round uses for THIS tool.

        Three texts and not one template: what a model must be told differs by
        what it is delivering (one message per recipient, a Markdown document,
        a file on disk), and a 4B follows a concrete instruction far better
        than a generic one."""
        if tool_id == NOTIFY_USER:
            return prompts.DELIVERY_ROUND
        if tool_id == _WRITE_PDF:
            return prompts.DOCUMENT_ROUND
        return prompts.SAVE_ROUND.format(tool=tool_id)

    def _append_refused(self, messages: list[dict], refused_calls: list[dict],
                        full_content: str, *, pair_with: str | None) -> None:
        """Put the model's refused calls back into the conversation, paired with
        the result they never got.

        Dropping them (what this code did until 2026-11-27) loses the arguments
        the model composed one iteration ago: measured on Qwen3-VL-4B, with the
        reserved round offered but the arguments gone, it answers in prose
        instead of writing the file it had written two seconds earlier.

        Only the calls to ``pair_with`` are kept — the tool the round actually
        offers. An assistant turn citing a tool that is absent from the request
        is history-plus-request disagreement some OpenAI-compatible runtimes
        handle badly, and the reserved round sends ONE schema on purpose: the
        two rules would fight. ``pair_with`` is None in the round that sends no
        schema at all (there is nothing left to re-send) and in the text
        protocol, whose parsed calls carry no id — there the assistant content
        already holds the call's JSON, so appending it alone loses nothing."""
        calls = [tc for tc in refused_calls
                 if pair_with and _tool_call_name(tc) == pair_with]
        ids = [tc.get("id") for tc in calls]
        if calls and all(ids) and len(set(ids)) == len(ids):
            messages.append({"role": "assistant", "content": full_content or None,
                             "tool_calls": calls})
            for tc in calls:
                messages.append({"role": "tool", "tool_call_id": tc["id"],
                                 "content": prompts.NOT_EXECUTED})
        elif full_content.strip():
            if calls:
                # Falling back is correct (an endpoint that returns calls
                # without ids must not get synthetic ones we invented) but
                # silent falling back is not: this is the exact point where a
                # small model loses the arguments it composed, and the only
                # trace it leaves is the turn answering in prose.
                self._debug_log("  NO REPLAY: refused call has no unique id")
            messages.append({"role": "assistant", "content": full_content})

    @staticmethod
    def _delivery_defs(tool_defs: list[dict], tool_id: str | None) -> list[dict]:
        """The payload of the reserved round: the delivery tool and nothing else.

        The model is told that one tool is left; sending it the others as well
        would contradict the prompt with the schema, and the schema wins."""
        return [d for d in tool_defs if d["id"] == tool_id]

    def activate_tool_categories(self, keys: list[str]) -> tuple[list[str], list[str]]:
        """Switch categories on for the rest of this turn.

        Returns (newly activated keys, unknown keys). Public because the
        ``activate_tools`` handler is the caller — internal handlers receive
        ``executor=self`` and this is the state they mutate."""
        activated: list[str] = []
        unknown: list[str] = []
        by_key = {e["key"]: e for e in self._lazy_catalogue}
        for key in keys:
            key = (key or "").strip()
            if not key:
                continue
            if key not in by_key:
                unknown.append(key)
                continue
            if key in self._lazy_active:
                continue
            self._lazy_active.add(key)
            activated.append(key)
        if activated:
            self._lazy_dirty = True
        return activated, unknown

    def _lazy_activate_tools(self, tool_ids) -> list[str]:
        """Switch single tools on for the rest of this turn, without the rest
        of their category: a skill names the three file tools it needs, and
        the other seven (2k tokens with make_chart and write_pdf) would only
        weigh on every following request. Returns the ids that were not
        visible yet; a tool in no category (or already on) is skipped."""
        visible = {d["id"] for d in self._lazy_filter(self._full_tool_defs)}
        held = {t for e in self._lazy_catalogue for t in e["tool_ids"]}
        added = [t for t in dict.fromkeys(tool_ids) if t in held and t not in visible]
        if added:
            self._lazy_tools.update(added)
            self._lazy_dirty = True
        return added

    def lazy_tool_names(self, keys: list[str]) -> list[str]:
        """The tool ids the given catalogue keys make callable."""
        by_key = {e["key"]: e for e in self._lazy_catalogue}
        out: list[str] = []
        for key in keys:
            for tid in (by_key.get(key) or {}).get("tool_ids", []):
                if tid not in out:
                    out.append(tid)
        return out

    def lazy_catalogue_keys(self) -> list[str]:
        """Every key the gate accepts, activated or not (for an error
        message): the categories, then the skills."""
        return [e["key"] for e in self._lazy_catalogue] + list(self._turn_skills)

    def delegation_target(self, key: str) -> str | None:
        """``key`` when it is the id of an agent this one may delegate to and
        call_agent is one gate key away, else None. A model told to send
        code to 'coder' asked the gate for 'coder' in 4 runs out of 4 on
        Qwen3.5-4B (2026-12-03), then answered without delegating."""
        if key not in self.lazy_catalogue_keys() and any(
                e["key"] == "call_agent" for e in self._lazy_catalogue) and any(
                a.get("id") == key for a in self._delegation_targets()):
            return key
        return None

    def turn_skill(self, key: str) -> skills.Skill | None:
        """The skill a gate key names, or None when it is a category."""
        return self._turn_skills.get(key)

    def _lazy_autoload(self, tool_id: str) -> list[str]:
        """Safety net: switch on whatever a tool needs to be visible.

        Called on the way into every execution. A model that names a tool it
        holds gets it run, activated or not — this is what keeps a missed
        activation a round trip rather than a failure, and it is REQUIRED in
        text mode, where _parse_text_tool_calls works off the full grant.
        Returns the keys it had to turn on (empty when nothing was needed)."""
        if not self._lazy_catalogue or tool_id in self._lazy_tools:
            return []
        needed = [e["key"] for e in self._lazy_catalogue
                  if e["key"] not in self._lazy_active and tool_id in e["tool_ids"]]
        if needed:
            self.activate_tool_categories(needed)
            self._debug_log(f"  LAZY autoload for {tool_id}: {', '.join(needed)}")
        return needed

    def saw_text(self, needle: str) -> bool:
        """Whether ``needle`` appeared verbatim in something this turn showed
        the model (see ``seen_texts``). An ``&`` in a URL is also matched in its
        HTML-escaped form, as an address copied out of markup carries it."""
        if not needle:
            return False
        variants = {needle, needle.replace("&", "&amp;")}
        return any(v in t for t in self.seen_texts for v in variants)

    @staticmethod
    def _flatten_content(content):
        """Collapse a multimodal content list to a plain string. Text parts are
        kept; images become a '[image]' marker so base64 blobs are never carried
        into conversation history (avoids resending them every turn)."""
        if not isinstance(content, list):
            return content
        parts = []
        for p in content:
            if not isinstance(p, dict):
                continue
            if p.get("type") == "text":
                parts.append(p.get("text", ""))
            elif p.get("type") == "image_url":
                parts.append("[image]")
        return "\n".join(x for x in parts if x)

    # --------------------------------------------------------- attachment files
    @staticmethod
    def _decode_attachment_data(data: str) -> bytes | None:
        """Decode an attachment's ``data`` (a ``data:...;base64,`` URI or bare
        base64) to raw bytes. Returns None if it can't be decoded as binary."""
        if not data:
            return None
        b64 = data
        if b64.startswith("data:") and "," in b64:
            b64 = b64.split(",", 1)[1]
        try:
            return base64.b64decode(b64, validate=False)
        except Exception:
            return None

    @staticmethod
    def _prune_attachment_files(workdir, max_age: int = 86400) -> None:
        """Best-effort cleanup: drop materialized files older than max_age (24h)
        so the workspace doesn't grow without bound."""
        try:
            now = time.time()
            for f in workdir.iterdir():
                try:
                    if f.is_file() and now - f.stat().st_mtime > max_age:
                        f.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def _materialize_attachments(self, attachments: list[dict] | None):
        """Write each binary attachment (image/audio/other) to a file under the
        workspace and stamp its workspace-relative ``path`` on the dict, so the
        model can hand that path to a tool (e.g. document_extract) regardless of
        whether it can read the content inline. Text attachments stay inline-only
        (no path needed). Files are content-addressed (md5) so the same upload
        reused across turns keeps a stable path and isn't rewritten."""
        if not attachments:
            return attachments
        workdir = config.workspace_dir() / "_attachments"
        try:
            workdir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning("cannot create attachments dir: %s", e)
            return attachments
        self._prune_attachment_files(workdir)

        out: list[dict] = []
        for att in attachments:
            att = dict(att or {})
            kind = att.get("kind")
            data = att.get("data") or ""
            # Already materialized (e.g. forwarded to a sub-agent) or plain text.
            if kind == "text" or not data or (att.get("path") and (config.workspace_dir() / att["path"]).exists()):
                out.append(att)
                continue
            raw = self._decode_attachment_data(data)
            if raw is None:
                out.append(att)
                continue
            name = att.get("name") or (kind or "file")
            path = store_attachment(raw, name, kind or "file")
            if path:
                att["path"] = path  # relative to the tool workspace cwd
            out.append(att)
        return out

    def _build_user_content(self, message: str, attachments: list[dict] | None):
        """Build the OpenAI 'content' for a user turn from message + attachments.

        Content is inlined only for modalities THIS model can read natively
        (images if supports_vision, audio if supports_audio); otherwise the file
        is left out of the content and reached via its workspace path (listed in
        the attachment manifest) using a tool. Text attachments are always folded
        in as labeled blocks, and every stored file is named with its path.
        Returns a plain string when nothing is inlined, or
        a multimodal parts list otherwise."""
        if not attachments:
            return message

        vision = getattr(self.model_config, "supports_vision", True)
        audio_ok = getattr(self.model_config, "supports_audio", False)

        text_blocks: list[str] = []
        media_parts: list[dict] = []
        for att in attachments:
            kind = att.get("kind")
            name = att.get("name") or "file"
            data = att.get("data") or ""
            if not data:
                continue
            if kind == "image":
                if vision:
                    media_parts.append({"type": "image_url", "image_url": {"url": data}})
                # else: not inlined — model reads it via path (manifest)
            elif kind == "audio":
                if audio_ok:
                    b64, fmt = self._audio_inline(data, att.get("mime"))
                    if b64:
                        media_parts.append(
                            {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}}
                        )
                # else: not inlined — model transcribes it via path (manifest)
            elif kind == "text":
                text_blocks.append(f"[File: {name}]\n{data}")
            # other/binary kinds (e.g. pdf): never inlined — path-only
            # The path goes in the MESSAGE, not only in the turn's manifest:
            # the message is what the stored conversation keeps, so a follow-up
            # question about the file still knows where it is.
            if att.get("path"):
                text_blocks.append(f"[Attached file: {name}, saved at {att['path']}]")

        combined = message or ""
        if text_blocks:
            combined = (combined + "\n\n" if combined else "") + "\n\n".join(text_blocks)

        if not media_parts:
            return combined

        parts: list[dict] = []
        if combined:
            parts.append({"type": "text", "text": combined})
        parts.extend(media_parts)
        return parts

    async def _audio_for_model(self, attachments: list[dict] | None):
        """input_audio takes wav or mp3 only (OpenAI, llama.cpp): a recording
        in another container, the browser's webm/opus or Telegram's ogg, is
        converted to 16 kHz mono wav before it is inlined. Without ffmpeg, or
        when it fails, the original goes and the backend's error says why."""
        out = []
        for att in attachments or []:
            att = att or {}
            if att.get("kind") == "audio" and att.get("data"):
                _, fmt = self._audio_inline(att["data"], att.get("mime"))
                raw = (self._decode_attachment_data(att["data"])
                       if fmt not in ("wav", "mp3") else None)
                wav = await _to_wav(raw) if raw else None
                if wav:
                    att = {**att, "mime": "audio/wav",
                           "name": Path(att.get("name") or "audio").stem + ".wav",
                           "data": "data:audio/wav;base64,"
                                   + base64.b64encode(wav).decode("ascii")}
            out.append(att)
        return out or None

    @staticmethod
    def _audio_inline(data: str, mime: str | None) -> tuple[str | None, str]:
        """Return (base64_without_prefix, format) for an OpenAI input_audio part.
        ``format`` is derived from the mime/data URI (wav, mp3, ogg, ...)."""
        b64 = data
        fmt = ""
        if b64.startswith("data:") and "," in b64:
            head, b64 = b64.split(",", 1)
            m = re.search(r"audio/([A-Za-z0-9.+-]+)", head)
            if m:
                fmt = m.group(1).lower()
        if not fmt and mime:
            m = re.search(r"audio/([A-Za-z0-9.+-]+)", mime)
            if m:
                fmt = m.group(1).lower()
        fmt = {"oga": "ogg", "x-wav": "wav", "vnd.wave": "wav", "mpeg": "mp3"}.get(fmt, fmt or "wav")
        return (b64 or None), fmt

    @classmethod
    def is_scaffolding_message(cls, role: str, content, tool_calls=None) -> bool:
        """True when a conversation entry is tool-call plumbing rather than a
        turn of the dialogue: the tool results we hand back as a user turn, the
        '(used tool: ...)' assistant marker, native tool_calls/tool messages.

        Two callers must agree on this: history injection (below, which drops
        them so the model doesn't mimic the format in later turns) and the
        session rewind endpoint (which counts real user turns to cut the stored
        history at the right place).

        Every literal comes from app.engine.prompts, the same module the writer
        side uses — a marker reworded here but not there (or vice versa) fails
        silently: the plumbing leaks into the next turn's history and rewind cuts
        in the wrong place, with nothing raised anywhere."""
        text = cls._flatten_content(content) or ""
        if role == "user":
            return (
                text.startswith((prompts.TOOL_RESULTS_PREFIX, prompts.MALFORMED_PREFIX))
                or any(s in text for s in prompts.LEGACY_USER_SUBSTRINGS)
            )
        if role == "assistant":
            return (bool(tool_calls)
                    or text.startswith(prompts.ASSISTANT_MARKER_PREFIXES
                                       + prompts.LEGACY_ASSISTANT_PREFIXES))
        return role == "tool"

    @staticmethod
    def _split_history(history: list[dict]) -> tuple[list[dict], str | None]:
        """Divide the cleaned history into (messages to send, foreign transcript).

        Entries flagged ``foreign`` (ChatMessage.foreign, set by the chat
        router in Auto mode on turns another agent answered) leave the
        message list and come back as a ``role: content`` transcript for
        prompts.SECTION_FOREIGN_HISTORY. The flag is POPPED from every entry
        here — it must reach neither the LLM payload nor the stored
        conversation. Transcript capped at _FOREIGN_CONTEXT_MAX chars, tail
        kept (a follow-up refers to the latest thing said), cut declared."""
        own: list[dict] = []
        quoted: list[str] = []
        for m in history:
            if m.pop("foreign", None):
                quoted.append(f"{m.get('role')}: {m.get('content') or ''}")
            else:
                own.append(m)
        if not quoted:
            return own, None
        transcript = "\n".join(quoted)
        if len(transcript) > _FOREIGN_CONTEXT_MAX:
            transcript = "[oldest turns omitted]\n" + transcript[-_FOREIGN_CONTEXT_MAX:]
        return own, transcript

    def memory_room(self) -> int:
        """Tokens the memory block may take this turn (0 = not measured)."""
        return self._turn_fit * self.agent.memory_share // 100

    def compaction_threshold(self) -> int:
        """Above how many (ratio-corrected) tokens of conversation the memory
        compactor archives: ``memory_threshold`` is the ceiling, the history
        share of the room the last turn measured is the effective value. Past
        the share the oldest turns already stay out of the prompt
        (newest_turns), so compacting there is what brings them back as a
        summary instead of leaving a hole."""
        threshold = self.agent.memory_threshold
        if self._turn_fit:
            threshold = min(threshold, self._turn_fit * self.agent.history_share // 100)
        return max(threshold, 1)

    def _estimate_text_tokens(self, text: str) -> int:
        """Ratio-corrected token estimate of one text."""
        return self.provider.estimate_payload_tokens([{"content": text}])

    @classmethod
    def _clean_conversation(cls, conversation: list[ChatMessage], max_messages: int = 10) -> list[dict]:
        """Remove internal tool-call artifacts from conversation history.
        Keeps only clean user/assistant exchanges so the LLM doesn't
        mimic the '[Called tool ...]' format in follow-up turns.
        Also limits to last max_messages to avoid context overflow."""
        cleaned = []
        for msg in conversation:
            content = cls._flatten_content(msg.content) or ""
            if cls.is_scaffolding_message(msg.role, content, msg.tool_calls):
                continue
            data = msg.model_dump(exclude_none=True)
            data["content"] = content  # store flattened (string) content
            cleaned.append(data)
        # Sliding window: keep only the last N messages
        if len(cleaned) > max_messages:
            cleaned = cleaned[-max_messages:]
        return cleaned

    def _system_prompt_with_tools(self, tool_defs: list[dict]) -> str:
        """Return the system prompt, appending the text-protocol tool
        instructions ONLY when this run uses the text protocol
        (supports_tools is False). In native/auto mode the `tools` payload is
        the tool documentation — injecting the JSON instructions on top made
        models emit JSON as prose (double protocol) and cost ~650 tokens per
        turn. A server that accepts `tools` but never calls one is handled by
        the per-model override (ModelConfig.supports_tools = False)."""
        prompt = self.agent.system_prompt
        # Inject agent directory if agent can call other agents
        if "call_agent" in self._granted_tools():
            prompt += self._build_agents_directory()
        if tool_defs and self.provider.supports_tools is False:
            prompt += self._build_tools_prompt(tool_defs)
        return prompt

    def _build_attachments_manifest(self, attachments: list[dict]) -> str:
        """List this turn's attachments with index, kind, name and workspace
        PATH, plus how to reach each: read inline (if it was sent inline), read
        the file via a tool (document_extract on its path), or forward to a
        sub-agent by index (call_agent's attachment_indices)."""
        vision = getattr(self.model_config, "supports_vision", True)
        audio_ok = getattr(self.model_config, "supports_audio", False)
        granted = self._granted_tools()
        has_extract = "document_extract" in granted
        has_call = "call_agent" in granted

        hints = ["Items marked 'inline' are already included in the message — "
                 "read them directly."]
        if has_extract:
            hints.append("For an item marked 'file only' (audio, PDF, a binary "
                         "document, or an image you can't see), call `document_extract` "
                         "with its `path` to get the text or transcription.")
        if has_call:
            hints.append("You may forward one or more items to a sub-agent via "
                         "call_agent's `attachment_indices` (0-based), e.g. attachment_indices=[0].")

        lines = [prompts.SECTION_ATTACHMENTS,
                 "The user attached the item(s) below. " + " ".join(hints)]
        for i, a in enumerate(attachments or []):
            a = a or {}
            kind = a.get("kind") or "file"
            name = a.get("name") or "unnamed"
            path = a.get("path")
            inlined = (
                (kind == "image" and vision)
                or (kind == "audio" and audio_ok)
                or kind == "text"
            )
            tag = "inline" if inlined else "file only"
            extra = f" — path: {path}" if path else ""
            lines.append(f"- [{i}] {kind}: {name} ({tag}){extra}")
        return "\n".join(lines)

    def offered_skills(self) -> dict[str, skills.Skill]:
        """The skills this agent may load through the activate_tools gate:
        those whose tools it holds (the full grant, so lazy tools change
        nothing), minus the pinned ones, which are already in its prompt, and
        those only the user starts. A skill's ``agent`` does not count here:
        it says where the USER's invocation runs, and an agent the owner gave
        the same tools finds the same instructions."""
        pinned = set(getattr(self.agent, "skills", None) or [])
        return {s.id: s for s in skills.skills_for(self._granted_tools())
                if s.id not in pinned and s.model_invocable}

    def load_skill(self, skill: skills.Skill) -> str | None:
        """What the gate returns for ``skill``: its instructions and the tools
        now ready, or None when its file cannot be read. With lazy tools it
        switches those tools on one by one, not their whole categories, so the
        next payload carries just those schemas."""
        body = skills.body(skill)
        if body is None:
            return None
        added = self._lazy_activate_tools(skill.tools)
        if added:
            self._debug_log(f"  LAZY skill '{skill.id}' switched on: {', '.join(added)}")
        ready = prompts.SKILL_TOOLS_NOTE.format(tools=", ".join(skill.tools)) \
            if skill.tools else ""
        return body + self._skill_files_note(skill) + ready

    @staticmethod
    def _skill_files_note(skill: skills.Skill) -> str:
        files = skills.extra_files(skill)
        if not files:
            return ""
        return prompts.SKILL_FILES_NOTE.format(dir=skill.dir, files=", ".join(files))

    def _build_skills_section(self) -> str:
        """The body of every skill pinned to the agent (app/skills.py). Empty
        when there is none, so the prompt stays byte for byte what it was.
        The skills that are not pinned are not here: they are offered by the
        activate_tools gate (_lazy_gate_def).

        Pinned skills are injected even when the agent lacks a tool they rely
        on (the agent list warns about it); one that is missing or over the
        size cap is skipped and logged, never cut."""
        found = skills.load_skills()
        out = ""
        for sid in dict.fromkeys(getattr(self.agent, "skills", None) or []):
            skill = found.get(sid)
            if skill and not skill.model_invocable:
                log.warning("Agent '%s': pinned skill '%s' is started only by the "
                            "user, not injected", self.agent.id, sid)
                continue
            body = skills.pinned_body(skill) if skill else None
            if body is None:
                log.warning("Agent '%s': pinned skill '%s' %s, not injected",
                            self.agent.id, sid,
                            "is too large" if skill else "does not exist")
                continue
            out += (prompts.SECTION_PINNED_SKILL.format(id=sid)
                    + prompts.PINNED_SKILL_NOTE + body
                    + self._skill_files_note(skill))
        return out

    def _build_now_section(self) -> str:
        """The '## Today is <date>' line. Empty unless the agent opted in.

        Resolved HERE and not once at startup because a long-lived server
        crosses midnight: a date computed at import time is wrong for every
        turn after the first day, and wrong in the one way nobody checks.

        The clock line is a separate opt-in on purpose. It is not extra prose
        under the same switch: the date is identical for a whole day, so the
        cached prefix survives, while the time differs every turn and costs a
        full re-process of the prompt. Agents that only need to say which day
        it is must not pay that.

        The zone is the agent's own, falling back to the install's and then to
        the machine's (config.now_in_timezone). A server's host zone is an
        accident of the image it was built from: injecting the host date on a
        UTC box would hand an Italian team yesterday's date every evening after
        22:00 — the exact failure this block exists to prevent, moved three
        hours instead of removed.
        """
        if not getattr(self.agent, "date_in_prompt", False):
            return ""
        now = config.now_in_timezone(getattr(self.agent, "timezone", ""))
        lines = [prompts.NOW_DATE.format(
            date=now.strftime("%Y-%m-%d"), weekday=now.strftime("%A"))]
        if getattr(self.agent, "time_in_prompt", False):
            lines.append(prompts.NOW_TIME.format(
                time=now.strftime("%H:%M"), tz=now.strftime("%Z") or now.strftime("%z")))
        return prompts.SECTION_NOW + "\n".join(lines)

    def _build_memory_section(self, memory_context: list | None) -> str:
        """The '## Memory' block injected into the system prompt: the agent's
        memory.md (profile prose + Notes/Recent indexes) plus the summaries of
        this session's archived turns (session["memory"].context, filled by
        the memory compactor). Kept OUT of conversation[] so the scaffolding
        predicate and the rewind endpoint never see it. Empty unless the agent
        opted into memory."""
        if not self.agent.memory_enabled or self.stores.memory is None:
            return ""
        parts = []
        try:
            md = self.stores.memory.get_memory_md(self.agent.id)
        except Exception:
            md = ""
        # memory_share of the turn's room: memory.md first (its order already
        # puts Profile and Notes before Recent, so a cut drops Recent), then
        # this chat's summaries, newest first. What does not fit stays
        # reachable through memory_search.
        budget = self.memory_room() if self._turn_fit else None
        if md and budget is not None:
            cost = self._estimate_text_tokens(md)
            if cost > budget:
                md = _cut(md, budget / cost) if budget > 0 else ""
            budget -= self._estimate_text_tokens(md)
        if md:
            parts.append(md)
        # This chat's archived turns as an INDEX, not as prose: the summary is
        # already in memory.md's topic store when it matters, and two prose
        # renderings of one fact drift apart. A one-line subject per archived
        # turn says "we talked about this", and memory_search brings the text.
        lines = []
        for c in reversed(memory_context or []):
            if not c.get("summary"):
                continue
            # The topic the compactor filed it under; entries archived before
            # it recorded one fall back to the derived label.
            subject = c.get("topic") or topic_slug(c["summary"])
            line = f"- [{(c.get('ts') or '')[:10]}] {subject}"
            if budget is not None:
                budget -= self._estimate_text_tokens(line)
                if budget < 0:
                    break
            lines.insert(0, line)
        if lines:
            parts.append("## Memory of this conversation (memory_search for "
                         "the text)\n" + "\n".join(lines))
        if not parts:
            return ""
        # No wrapper heading: each part opens with its own "## Memory ...".
        return "\n\n" + "\n\n".join(parts)

    # How many of the past turns' delegations are quoted in the prompt, and
    # how much of each. VERBATIM and not summarized on purpose: a sub-agent
    # reply is ALREADY a summary written for this agent, and
    # summaries-of-summaries lose the facts (the reason the memory tree was
    # removed in 2026-07). Deterministic, so the model never has to decide to
    # go looking for what it was just told — that decision is where the bug
    # lived: a router that had the data answered "I have no data" the turn
    # after, because a `tool` message never survives into conversation[].
    _FINDINGS_WINDOW = 3
    # Recency-weighted budget (~1200 chars ≈ 300 tokens, whatever the window
    # holds): the question is almost always about the LAST thing an agent
    # reported, so that one gets room to arrive whole — a real sub-agent reply
    # measured 1080-1250 chars. Cut to 300 the model answered with the visible
    # half and called the rest "not detailed" instead of fetching it, twice on
    # Qwen3-VL-4B. The older ones stay one-liners: they are reminders that the
    # fact EXISTS, and recall_delegation serves them in full.
    _FINDINGS_CHARS = 800
    _FINDINGS_CHARS_OLDER = 200

    def _build_findings_section(self) -> str:
        """The '## Agent findings' block: what sub-agents reported in the
        PREVIOUS turns of this chat, quoted verbatim with any truncation
        declared (a silent cut reads as "that is all there was").

        NOT gated on memory_enabled: this is session state, not long-term
        memory — an agent that delegates needs it whether or not it keeps a
        memory. Like ## Memory it rides on the SYSTEM prompt and never enters
        conversation[], so is_scaffolding_message and the rewind endpoint are
        untouched.
        """
        window = self._delegations[-self._FINDINGS_WINDOW:]
        can_recall = "recall_delegation" in self._granted_tools()
        lines = []
        for pos, d in enumerate(reversed(window)):  # newest first, as ## Recent
            reply = " ".join((d.get("reply") or "").split())
            if not reply:
                continue
            budget = self._FINDINGS_CHARS if pos == 0 else self._FINDINGS_CHARS_OLDER
            if len(reply) > budget:
                # The way out goes AT the cut, not only in the note below: cut
                # short, the model reported the rest as "not detailed" instead
                # of fetching it (measured on Qwen3-VL-4B).
                more = (f" — recall_delegation id={d.get('id')} for the rest"
                        if can_recall else "")
                reply = (reply[:budget].rstrip()
                         + f"… [cut at {budget} of {len(reply)} chars{more}]")
            lines.append(f"- [{d.get('id')}] {d.get('agent_id') or 'agent'}: {reply}")
        if not lines:
            return ""
        hidden = len(self._delegations) - len(window)
        if hidden > 0:
            lines.append(
                f"({hidden} earlier delegation(s) not shown"
                + (" — recall_delegation lists them all)" if can_recall else ")")
            )
        notes = [prompts.FINDINGS_NOTE]
        if can_recall:
            notes.append(prompts.FINDINGS_RECALL_NOTE)
        return prompts.SECTION_FINDINGS + "\n".join(lines) + "\n" + " ".join(notes)

    # The same shape as the findings window, one level down. Smaller budget on
    # purpose: a tool result is RAW output (a search listing, a page of a PDF,
    # a command's stdout), not a reply written for this agent, so the useful
    # part is usually its head — and unlike a delegation it can be had again
    # for the price of one call.
    _TOOL_RESULTS_WINDOW = 4
    _TOOL_RESULTS_CHARS = 600
    _TOOL_RESULTS_CHARS_OLDER = 180

    # ------------------------------------------------------------------
    # In-turn demotion of tool results (occupancy-triggered)
    #
    # A turn's tool results are appended to `messages` and re-sent on EVERY
    # iteration, so the cost is quadratic: measured on one real turn, 12 tool
    # calls (2 searches plus 10 local_read pages of one PDF) cost 22 model calls
    # and ~221k input tokens, and iterations 9-13 each overflowed a 16384-token
    # window, paid an HTTP 400, and were rescued by a trim that _build_payload
    # then threw away.
    #
    # Why HERE and not in LLMProvider._trim_tool_results, which already trims at
    # the wire: the provider sees only {role, tool_call_id, content}. It does not
    # know WHICH tool produced a result or with what arguments, so all it can do
    # is head-slice a blob. The executor knows both, so its stub can say "call
    # local_read(id=…) again for the rest" — actionable instead of merely
    # shorter. The wire trim stays as the last-resort guard.
    # ------------------------------------------------------------------

    #: Newest tool results never demoted. Measured: keeping 1 gives 3.0x fewer
    #: tokens and keeping 2 gives 2.2x, but a `search -> read -> read(offset)`
    #: chain routinely needs the previous page, so 2 is the honest default.
    _CTX_KEEP_VERBATIM = 2
    #: Head left in a stub. Deliberately _TOOL_RESULTS_CHARS_OLDER, reused: the
    #: across-turn and within-turn recency policies must not drift apart.
    _CTX_DEMOTE_CHARS = _TOOL_RESULTS_CHARS_OLDER
    #: Below this saving, leave it alone — same rule as
    #: llm_provider._MIN_TRIM_CHARS: a cut that frees nothing still DECLARES
    #: itself, marking a complete result as partial. That is a lie for free.
    _CTX_MIN_DEMOTE = 400
    #: How far below the trigger one pass takes us. Hysteresis, not politeness:
    #: without a gap the very next tool result crosses the line again and we
    #: demote one message per iteration forever.
    _CTX_DEMOTE_MARGIN = 0.20
    #: Never demoted. The asymmetry is already recorded for the across-turn
    #: window: re-running a search costs one call, re-running a DELEGATION costs
    #: a whole sub-agent turn — and within this turn that reply exists nowhere
    #: else in the payload (recall_delegation serves PREVIOUS turns).
    #: DELEGATION_TOOL, not the literal "call_agent": storage.sessions owns that
    #: name and the across-turn recall keys on it too.
    _CTX_NEVER_DEMOTE = (DELEGATION_TOOL,)

    def _tool_result_index(self, messages: list[dict],
                           start: int) -> list[dict]:
        """``[{i, tool, arguments, key}]`` for each tool result of THIS turn,
        oldest first.

        A `role: tool` message carries only a `tool_call_id`, so the tool name
        and arguments are recovered from the nearest preceding assistant message
        that requested it. In the text protocol one `role: user` message carries
        the whole round, so it resolves to that round's calls as a group.
        """
        pending: dict[str, dict] = {}
        round_calls: list[dict] = []
        out: list[dict] = []
        for i in range(start, len(messages)):
            m = messages[i]
            if m.get("role") == "assistant" and m.get("tool_calls"):
                round_calls = list(m["tool_calls"])
                for tc in m["tool_calls"]:
                    pending[tc.get("id") or ""] = tc
                continue
            if not LLMProvider.is_tool_scaffolding(m):
                continue
            if m.get("role") == "tool":
                tc = pending.get(m.get("tool_call_id") or "") or {}
                calls = [tc] if tc else []
            else:
                calls = round_calls          # text protocol: one batched message
            names, args, keys = [], {}, []
            for tc in calls:
                fn = tc.get("function") or {}
                if fn.get("name"):
                    names.append(fn["name"])
                    keys.append(_tool_call_key(tc))
                    if not args:
                        args = _tool_call_args(tc) or {}
            out.append({"i": i, "tool": ", ".join(names) or "?",
                        "names": names, "arguments": args, "keys": keys})
        return out

    def _demote_stub(self, content: str, tool: str, arguments: dict) -> str:
        """One demoted tool result, in the marker style of
        _build_tool_results_section — so the model meets ONE wording for "there
        was more of this, ask again"."""
        flat = " ".join((content or "").split())
        head = flat[:self._CTX_DEMOTE_CHARS].rstrip()
        hint = ""
        if isinstance(arguments, dict):
            raw = (arguments.get("query") or arguments.get("id")
                   or arguments.get("path") or "")
            hint = " ".join(str(raw).split())[:80]
        label = f"{tool}({hint})" if hint else str(tool)
        return (f"{head}… [cut at {len(head)} of {len(flat)} chars — call "
                f"{label} again for the rest]")

    async def _fit_context(self, messages: list[dict], openai_tools,
                           history_end: int, recallable: dict,
                           pinned: set) -> dict:
        """Demote the OLDEST tool results in place until the payload fits, and
        return the context snapshot either way (the UI gauge wants it always).

        Below the threshold NOTHING is touched — that is the point: a short turn
        pays nothing for this.
        """
        state = await self.provider.context_state(messages, openai_tools)
        fit = state["fit"]
        try:
            trigger = float(getattr(config.settings, "context_compact_at", 0.90))
        except (TypeError, ValueError):
            trigger = 0.90
        trigger = min(0.95, max(0.5, trigger))
        state["threshold"] = trigger
        if state["used"] <= fit * trigger:
            return state

        target = fit * max(0.1, trigger - self._CTX_DEMOTE_MARGIN)
        entries = self._tool_result_index(messages, history_end)
        # The newest few are what the model is reasoning FROM, and a pinned one
        # was just re-fetched on our own advice — demoting it again would make
        # the pair oscillate.
        candidates = entries[:max(0, len(entries) - self._CTX_KEEP_VERBATIM)]
        used, demoted = state["used"], 0
        ratio = self.provider.token_ratio()
        for e in candidates:
            if used <= target:
                break
            if any(n in self._CTX_NEVER_DEMOTE for n in e["names"]):
                continue
            if any(k in pinned for k in e["keys"]):
                continue
            m = messages[e["i"]]
            content = m.get("content")
            if not isinstance(content, str) or "… [cut at " in content:
                continue
            stub = self._demote_stub(content, e["tool"], e["arguments"])
            # The text protocol's batched result is recognised BY ITS PREFIX
            # (is_scaffolding_message): lose it and the stub becomes a real user
            # turn — it leaks into the next turn's history AND the rewind
            # endpoint miscounts user turns. Two silent failures.
            if m.get("role") == "user":
                stub = prompts.TOOL_RESULTS_PREFIX + "\n" + stub
            if len(content) - len(stub) < self._CTX_MIN_DEMOTE:
                continue
            # Rewrite `content` ONLY. Never delete a role:tool message: the
            # assistant turn above it carries `tool_calls`, and every
            # OpenAI-compatible endpoint 400s on a call with no paired result.
            messages[e["i"]] = {**m, "content": stub}
            used -= int((self.provider._estimate_tokens(content)
                         - self.provider._estimate_tokens(stub)) * ratio)
            demoted += 1
            # The stub says "call it again". The dedup would swallow exactly
            # that call (key already in executed_calls) and, if it was the only
            # one, end the turn mute. Grant ONE re-run per demotion: dedup
            # exists to stop loops, and a re-fetch is only a loop if the model
            # still HAS the answer in context — it no longer does.
            for k in e["keys"]:
                recallable[k] = recallable.get(k, 0) + 1
        if demoted:
            state["used"] = max(0, used)
            state["demoted"] = demoted
            self._debug_log(
                f"  CONTEXT: demoted {demoted} tool result(s) to fit "
                f"{state['used']}/{fit} tokens (window {state['window']})")
            log.info("Agent '%s': demoted %d tool result(s) to fit the context",
                     self.agent.id, demoted)
        return state

    def _build_tool_results_section(self) -> str:
        """The '## What your tools returned earlier in this chat' block.

        The twin of _build_findings_section, and it exists for the same bug:
        is_scaffolding_message drops `tool` messages from conversation[], so
        from the second turn on the model can see only its own prose. Observed
        on a real chat over a folder of medical records — the agent found the
        report, then said "yes it exists", then "I cannot find it", never
        searching again in either turn.

        Deliberately NO recall_* companion, unlike delegations: re-running a
        search costs one call, re-running a delegation costs a whole sub-agent
        turn. So a cut points at the tool itself (R3: the truncated branch
        carries the retry instruction), and the payload stays one section
        lighter.

        Not gated on memory_enabled — this is session state, not long-term
        memory — and it rides on the SYSTEM prompt like ## Memory, so
        is_scaffolding_message and the rewind endpoint are untouched.
        """
        # The gate is a step, not a fact: carried over, "OK, you can now call:
        # memory_note, memory_read…" told the next turn which tools it had a
        # second time, and asked to look in a folder the 4B read memory topics
        # instead (Orin, 2026-12-04). What is switched on is in the schemas.
        facts = [t for t in self._tool_results if t.get("tool") != _ACTIVATE_TOOLS]
        window = facts[-self._TOOL_RESULTS_WINDOW:]
        lines = []
        for pos, t in enumerate(reversed(window)):      # newest first
            result = " ".join((t.get("result") or "").split())
            if not result:
                continue
            args = t.get("arguments") or {}
            # The QUERY is what makes an entry recognisable ("did I already
            # look for the report?"), and it is short. The rest of the
            # arguments is not worth its tokens here.
            hint = args.get("query") or args.get("id") or args.get("path") or ""
            hint = " ".join(str(hint).split())[:80]
            label = f"{t.get('tool')}({hint})" if hint else str(t.get("tool"))
            # A result the model can RE-FETCH cheaply is kept as a handle and
            # not as an excerpt: "what the tools returned earlier" is the text
            # that ages worst, and a path or an id is all it takes to get the
            # current one. A search has no handle — re-running it can return
            # something else — so its head stays.
            handle = args.get("path") or args.get("id")
            if handle and pos > 0:
                lines.append(f"- [{t.get('id')}] {label} — content not repeated; "
                             f"call it again for the current one")
                continue
            budget = (self._TOOL_RESULTS_CHARS if pos == 0
                      else self._TOOL_RESULTS_CHARS_OLDER)
            if len(result) > budget:
                # "summary", not "cut": an agent read the old wording as its own
                # output having arrived truncated, and built line references on
                # half a result. This one says what it is — a shortened copy of
                # something an earlier turn produced.
                result = (result[:budget].rstrip()
                          + f"… [summary: first {budget} of {len(result)} chars "
                            f"from an earlier turn — call {t.get('tool')} again "
                            f"for the full output]")
            lines.append(f"- [{t.get('id')}] {label}: {result}")
        if not lines:
            return ""
        hidden = len(facts) - len(window)
        if hidden > 0:
            lines.append(f"({hidden} earlier tool call(s) not shown — run the "
                         f"tool again if you need them)")
        return (prompts.SECTION_TOOL_RESULTS + "\n".join(lines) + "\n"
                + prompts.TOOL_RESULTS_NOTE)

    def _prepare_turn(self, tool_defs: list[dict], attachments: list[dict] | None,
                      memory_context: list | None = None,
                      transcribed: bool = False,
                      foreign_context: str | None = None):
        """Return (system_content, tool_defs, openai_tools) for this turn.

        When the user attaches files, append a manifest so the model knows what
        it received, which items are inline vs available only as a workspace file
        (with its `path`, to hand to document_extract), and — for router agents —
        how to forward them to a sub-agent by index."""
        if tool_defs and any(d["id"] == "call_agent" for d in tool_defs):
            tool_defs = self._with_delegation_targets(tool_defs)
        if tool_defs and any(d["id"] == "notify_user" for d in tool_defs):
            tool_defs = self._with_notify_targets(tool_defs)
        if tool_defs and getattr(self.agent, "schedule_others", False) \
                and any(d["id"] in _SCHEDULING_TOOLS for d in tool_defs):
            tool_defs = self._with_scheduling_targets(tool_defs)
        openai_tools = ToolRegistry.to_openai_format(tool_defs) if tool_defs else None
        # Turn-scoped additions (memory digest, attachments manifest) are kept
        # as a suffix on self too: the no-tools fallback rebuilds the system
        # prompt mid-loop from _system_prompt_with_tools alone and would
        # otherwise silently drop them (llama.cpp starts in that mode).
        # Date first: it is the most STABLE thing in the suffix (one string for
        # a whole day), and the prompt cache only keeps what precedes the first
        # change. Behind the memory digest it would be re-processed every turn
        # for nothing.
        # Pinned skills before the date: they change only when a SKILL.md
        # does, the date once a day, so this order keeps more of it cached.
        suffix = self._build_skills_section()
        suffix += self._build_now_section()
        suffix += self._build_memory_section(memory_context)
        suffix += self._build_findings_section()
        suffix += self._build_tool_results_section()
        has_attachment = bool(attachments) and any(
            (a or {}).get("data") or (a or {}).get("path") for a in attachments
        )
        if has_attachment:
            suffix += self._build_attachments_manifest(attachments)
        if transcribed:
            suffix += prompts.SECTION_VOICE
            # Only reachable with supports_audio: otherwise _run_stream_inner
            # took the recording out of the turn.
            if any((a or {}).get("kind") == "audio" for a in attachments or []):
                suffix += prompts.VOICE_RECORDING_NOTE
        if self.spoken:
            suffix += prompts.SECTION_SPOKEN
        if foreign_context:
            suffix += prompts.SECTION_FOREIGN_HISTORY.format(
                transcript=foreign_context)
        self._system_suffix = suffix
        system_content = self._system_prompt_with_tools(tool_defs) + suffix
        return system_content, tool_defs, openai_tools

    # A reply that carries the shape of a tool call: a JSON-ish object mentioning
    # the call keys or a fenced json block. Deliberately narrow — it only gates
    # the "resend that call" retry, and prose must never match.
    _CALL_SHAPE = re.compile(r'"name"\s*:|"arguments"\s*:|"parameters"\s*:|```json', re.I)

    def _looks_like_tool_call(self, content: str, tool_defs: list[dict]) -> bool:
        """True when the model clearly ATTEMPTED a tool call that failed to parse:
        the text has the call shape and names one of this agent's tools."""
        text = (content or "").strip()
        if "{" not in text or not self._CALL_SHAPE.search(text):
            return False
        return any(d["id"] in text for d in tool_defs)

    def _parse_text_tool_calls(self, content: str, tool_defs: list[dict]) -> list[dict] | None:
        """Fallback parsing of tool calls from plain text (delegates to
        toolcall_parser with this executor's context).

        Scoped to THIS agent's definitions: that is the only way a text-mode
        model can reach an MCP tool (they are not in get_all_definitions), and it
        stops such a model from invoking tools its agent was never given."""
        definitions = {d["id"]: d for d in tool_defs}
        agent_ids_provider = None
        if "call_agent" in definitions:
            agent_ids_provider = lambda: {
                a["id"] for a in self.stores.agents.list_all()
                if self._agent_can_call(self.agent, a)
            }
        return parse_tool_calls_from_text(content, definitions, agent_ids_provider)

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def run(
        self,
        user_message: str,
        conversation: list[ChatMessage] | None = None,
        attachments: list[dict] | None = None,
        memory_context: list | None = None,
        event_sink=None,
        transcribed: bool = False,
        delegations: list[dict] | None = None,
        tool_results: list[dict] | None = None,
        recent_tools: list[str] | None = None,
        invoked: skills.Invocation | None = None,
    ) -> ChatResponse:
        """Non-streaming entry point: drain run_stream() and return the final
        ChatResponse (single implementation of the loop lives there).

        ``event_sink`` (optional callable) receives every non-``done`` event
        as it happens — how call_agent forwards a sub-agent's live activity
        to the parent's stream. ``error`` is both sinked (shown live) and
        captured (drives the degenerate-reply repair below)."""
        response: ChatResponse | None = None
        error: str | None = None
        async for event in self.run_stream(user_message, conversation, attachments,
                                           memory_context, transcribed=transcribed,
                                           delegations=delegations,
                                           tool_results=tool_results,
                                           recent_tools=recent_tools,
                                           invoked=invoked):
            et = event.get("type")
            if et == "done":
                response = ChatResponse(**event.get("data", {}))
                continue
            if et == "error":
                error = str(event.get("data") or "unknown error")
            if event_sink:
                event_sink(event)

        if response is None:
            # Defensive: run_stream always ends with 'done', but never return None
            reply = f"ERROR: LLM call failed: {error}" if error else "ERROR: no response"
            return ChatResponse(reply=reply, trace=self._build_trace(reply, 0, []))

        if error and self._is_degenerate_reply(response.reply):
            response.reply = f"ERROR: LLM call failed: {error}"
            if response.trace is not None:
                response.trace["reply"] = response.reply
        return response

    async def run_stream(
        self,
        user_message: str,
        conversation: list[ChatMessage] | None = None,
        attachments: list[dict] | None = None,
        memory_context: list | None = None,
        transcribed: bool = False,
        delegations: list[dict] | None = None,
        tool_results: list[dict] | None = None,
        recent_tools: list[str] | None = None,
        invoked: skills.Invocation | None = None,
    ):
        """The agent loop, as an async generator of SSE-compatible event dicts.

        ``invoked``: the skills the user invoked with this message
        (skills.invocation), recognized by the caller, the only one that knows
        a person wrote the text. ``user_message`` already holds their text in
        place of the command; here the turn is refused when this agent cannot
        run them, and their tools are switched on.

        ``transcribed`` marks a message that arrived as speech and was
        machine-transcribed (voice satellite, Telegram voice note): the system
        prompt gains a turn-scoped note (prompts.SECTION_VOICE) telling the
        model to ask briefly for a repeat instead of guessing at a garbled
        transcript.

        History entries marked ``ChatMessage.foreign`` (turns answered by
        OTHER agents — the chat's Auto selector routes per message) are kept
        out of the message list and quoted in the system prompt instead
        (prompts.SECTION_FOREIGN_HISTORY): as assistant-role messages they
        read as direct answers (the history strips tool scaffolding) and a
        small model imitates them instead of using its tools — measured 0/3
        tool calls with them inline vs 3/3 without, and a warning note alone
        changed nothing. They ARE still returned in ``conversation`` (in
        place, flag stripped), so the caller's stored history stays whole.

        Event types: token, clear_tokens, tool_start, tool_result, notice,
        error, done, plus agent_event — a delegated sub-agent's live activity,
        wrapped as {"path": [agent ids from the top level down], "calls": [the
        number of the call that started each], "event": {inner event}}. The
        path is flattened (never nested envelopes): each delegation level
        prepends its sub-agent's id. tool_start and tool_result carry the same
        number as ``call``: delegations of one round run together, so their
        events interleave.
        """
        try:
            # Depth 0 only: every sub-agent resolves the same fallback from the
            # same memo, so a delegating turn would otherwise emit one identical
            # notice per sub-agent.
            if self.notice and self.depth == 0:
                yield {"type": "notice", "data": self.notice}
            async for event in self._run_stream_inner(user_message, conversation,
                                                      attachments, memory_context,
                                                      transcribed=transcribed,
                                                      delegations=delegations,
                                                      tool_results=tool_results,
                                                      recent_tools=recent_tools,
                                                      invoked=invoked):
                yield event
        finally:
            # Runs on normal completion AND on generator abort (Stop button /
            # client gone -> GeneratorExit), so the httpx client never leaks —
            # and no tool call outlives the turn that made it.
            for task in self._calls.values():
                task.cancel()
            self._calls.clear()
            await self.provider.close()

    async def _run_stream_inner(
        self,
        user_message: str,
        conversation: list[ChatMessage] | None,
        attachments: list[dict] | None,
        memory_context: list | None = None,
        transcribed: bool = False,
        delegations: list[dict] | None = None,
        tool_results: list[dict] | None = None,
        recent_tools: list[str] | None = None,
        invoked: skills.Invocation | None = None,
    ):
        self._debug_reset(user_message)
        # Never from outside: whoever writes to a bot is not necessarily the
        # owner. First, because the refusal below counts what is lent.
        chat_tools = [] if self.external else self.chat_tools
        await self.tool_registry.ensure_mcp(chat_tools)
        chosen = self.tool_registry.get_definitions_for_agent(chat_tools)
        held = set(self.tool_registry.expand_tool_ids(self.agent.tools))
        lent_defs = [d for d in chosen if d["id"] not in held and lendable(d)]
        self._lent = {d["id"] for d in lent_defs}
        if self._lent:
            self._debug_log(f"  LENT by the user: {', '.join(sorted(self._lent))}")
        refused = (invocation_refusal(invoked, self.agent, self._granted_tools(), self.external,
                                      self.stores, self.tool_registry) if invoked else "")
        if refused:
            # The conversation goes back as it came: the model never saw this
            # message, so there is nothing for a later turn to remember.
            self._debug_log(f"  {refused}")
            yield {"type": "error", "data": refused}
            yield {"type": "done", "data": ChatResponse(
                reply=refused, trace=self._build_trace(refused, 0, []),
                conversation=[m.model_copy(update={"foreign": None})
                              for m in conversation or []]).model_dump()}
            return
        # What sub-agents reported in the PREVIOUS turns (this turn's own
        # delegations are still in `messages` below, so they need no recall).
        # Sub-agents get nothing: call_agent_handler runs them without this
        # argument — between agents only message/reply travel.
        self._delegations = list(delegations or [])
        # Same contract: handed in per run by whoever owns the session, so the
        # executor stays session-agnostic. Sub-agents get nothing here either.
        self._tool_results = list(tool_results or [])
        if transcribed and not getattr(self.model_config, "supports_audio", False):
            # In a dictated message an audio attachment is its own recording,
            # already here as the transcript. A model that cannot hear it would
            # find it in the manifest as a "file only" item and spend a tool
            # round transcribing what it has already read.
            attachments = [a for a in attachments or []
                           if (a or {}).get("kind") != "audio"] or None
        elif getattr(self.model_config, "supports_audio", False):
            attachments = await self._audio_for_model(attachments)
        # Write attachments to workspace files (stamping a `path` on each) so the
        # model can reach any file via a tool, independently of what it can read
        # inline. Done once here; forwarded sub-agent attachments carry the path.
        attachments = self._materialize_attachments(attachments)
        # Expose this turn's attachments so call_agent can forward them by index.
        self._turn_attachments = attachments or []

        messages: list[dict] = []

        # Build OpenAI-format tool definitions (dropped if answering an attachment directly).
        # ensure_mcp() lazily connects the MCP servers this agent's tools live on:
        # discovery is async while the definition lookup below is sync. This is the
        # single funnel for every caller (streaming, non-streaming and sub-agents,
        # which run their own _run_stream_inner), and it never raises.
        await self.tool_registry.ensure_mcp(self.agent.tools)
        tool_defs = self.tool_registry.get_definitions_for_agent(self.agent.tools)
        if self.external:
            tool_defs = [d for d in tool_defs if not d.get("restore_point")]
        remote = self.tool_registry.remote_devices
        tool_defs += self._device_defs(
            await remote() if remote and self.agent.device_tools else [])
        # In the turn's definitions, so _may_call lets them run. Once: an MCP
        # tool can be held through a wildcard that `held` does not expand.
        known = {d["id"] for d in tool_defs}
        tool_defs += [d for d in lent_defs if d["id"] not in known]
        # Agent.lazy_tools: the CONNECTION stays eager (ensure_mcp above runs on
        # the whole grant — a server that is down must be known now, not
        # halfway through the turn), only the VISIBILITY is deferred. Inert
        # unless the agent asked for it.
        self._lazy_begin_turn(tool_defs)
        # Never behind the gate: the user has just switched them on, and they
        # are few. A chosen tool neither held nor lent is not in the turn.
        self._lazy_tools.update(self._device_tools, (d["id"] for d in chosen))
        for skill in (invoked.skills if invoked else ()):
            # Its text is this turn's message: offered again, a small model
            # would spend a round loading it.
            self._turn_skills.pop(skill.id, None)
            added = self._lazy_activate_tools(skill.tools)
            if added:
                self._debug_log(f"  LAZY /{skill.id} switched on: {', '.join(added)}")
        await self._lazy_restore(tool_defs, recent_tools)
        tool_defs = self._lazy_filter(tool_defs)

        # Prior conversation (cleaned of tool-call artifacts). Memory-enabled
        # agents get a wide safety net: their real limit is the token-based
        # compactor (and _truncate_messages remains the last defense).
        # `history` is the whole window and is what goes back to the caller;
        # only the turns this agent may see as messages are sent (see
        # _split_history for the foreign ones, quoted in the system prompt).
        history: list[dict] = []
        if conversation:
            history = self._clean_conversation(
                conversation,
                # A wake's history is already bounded by autonomy.task_history
                # (runs the task asked for, within a share of the context).
                max_messages=200 if self.agent.memory_enabled or self.unattended else 10,
            )
        own_history, foreign_context = self._split_history(history)
        # The shares are cut from what the MESSAGES may cost, i.e. after the
        # tool schemas and the answer's reserve (see context_state).
        self._turn_fit = (await self.provider.context_state(
            [], ToolRegistry.to_openai_format(tool_defs) if tool_defs else None))["fit"]
        own_history = newest_turns(
            own_history, self._turn_fit * self.agent.history_share // 100,
            self._estimate_text_tokens)

        system_content, tool_defs, openai_tools = self._prepare_turn(
            tool_defs, attachments, memory_context, transcribed=transcribed,
            foreign_context=foreign_context)

        # System prompt (tool descriptions injected if model doesn't support native tools)
        messages.append({"role": "system", "content": system_content})
        messages.extend(own_history)
        # Where the injected history ends: everything from here on is THIS
        # turn (user message included) — the slice the caller gets back.
        history_end = len(messages)

        # New user message (with attachments folded in / images as content parts)
        messages.append({"role": "user", "content": self._build_user_content(user_message, attachments)})
        # The model's own earlier prose is not a source: an address it once
        # composed would otherwise count as given in every later turn.
        self.seen_texts = [str(self._flatten_content(m.get("content")) or "")
                           for m in messages if m.get("role") != "assistant"]
        self.notified = {}
        # Boundary between injected history and messages produced THIS turn. The
        # final-reply search must not reach back into a prior turn's answer, or
        # an LLM failure would silently echo the previous reply.
        turn_start = len(messages)

        iterations = 0
        total_tool_calls = 0
        max_tool_calls = self.agent.max_tool_calls  # hard limit per run
        trace_steps: list[dict] = []  # rich recursive trace (full results + sub-agents)
        executed_calls: set[tuple] = set()  # (name, args) keys already run
        # Keys the demotion pass has granted ONE re-execution to, because their
        # result is no longer in the payload (see _fit_context), plus the keys
        # that already used their grant and must not be demoted again.
        recallable: dict[tuple, int] = {}
        pinned: set[tuple] = set()
        ctx_state: dict = {}      # last context snapshot, for ChatResponse.context
        ctx_peak = 0              # the turn's high-water mark, which is what we report
        ctx_demoted = 0
        tool_repeats: dict[str, int] = {}  # calls per tool name, this turn
        repeat_nudged: set[str] = set()   # tools we already warned about repeating
        dedup_nudges = 0          # bounded "you already ran those" retries
        malformed_retries = 0  # text-mode tool calls we asked the model to resend
        full_reasoning = ""  # chain-of-thought of every round, kept out of the answer
        tools_downgrade_retried = False  # one free redo when the endpoint rejects `tools` mid-run
        use_response_temp = False  # switch to response_temperature after tool results
        stream_error: str | None = None  # last LLM failure, surfaced if no reply
        # The reserved delivery round (see the budget check). Offered once;
        # while it lasts, delivery_tool alone is let past max_tool_calls, at
        # most _DELIVERY_CALLS_MAX times.
        delivery_tool: str | None = None
        delivery_round = False
        # A report turn starts from the job's delegation step: shown first,
        # numbered first, recorded first.
        for step in self.opening_steps:
            yield {"type": "tool_start", "data": {"tool": step["tool"],
                                                  "arguments": step.get("arguments") or {},
                                                  "call": len(trace_steps)}}
            yield {"type": "tool_result", "data": {**_step_summary(step),
                                                   "call": len(trace_steps)}}
            trace_steps.append(step)
        delivery_offered = False
        delivery_calls = 0
        # Which countdown notes already rode a tool result this turn (see the
        # per-call block). The count is emitted at two counts only — the quarter
        # mark and 1 — so this set can hold two entries, never one per count.
        budget_warned: set[int] = set()
        # The extra no-tool round of a turn that ran out of budget with no
        # delivery tool to reserve (see the budget check). Kept apart from
        # `delivery_offered` so the two rounds cannot be confused for one
        # another.
        honest_round_used = False
        # Synthetic user turns this loop injects to steer ITSELF: the malformed
        # retry, the dedup nudge, the reserved round's prompt and the exhaustion
        # notice. They must reach the model in this turn and must never be
        # stored as dialogue. Measured on the Orin, 2026-11-27: "THIS TURN IS
        # OVER ... with ONE exception: file_write" came back in the NEXT turn's
        # history as if the user had written it, and the agent quoted it as
        # something it had been told.
        control_indices: set[int] = set()

        def add_control(text: str | list) -> None:
            messages.append({"role": "user", "content": text})
            control_indices.add(len(messages) - 1)

        # Messages holding a picture a tool returned in the last round (see
        # the end of the tool loop). The model sees them once.
        shown_images: list[int] = []

        # One extra pass the limits themselves do not count: a reserved round is
        # opened AFTER the last allowed iteration has been spent, and without
        # this the opening would be refused by the loop guard — which is exactly
        # what happened on the Orin, 2026-11-27: 20 tool calls and 10 iterations
        # reached together, a turn holding file_write, and no delivery round,
        # because `iterations < max_iterations` was false at the only moment it
        # mattered. The turn ended with the work done and the file unwritten.
        extra_round = False
        # Which limit cut this turn short, "" when none did. Public: the
        # scheduler records it with the run, because a wake that ran out of
        # budget looks finished — it answered — while part of the task was
        # never done (observed: a daily report cut at call 21 of 22).
        self.budget_hit = ""
        self._restore_task = None

        # `or extra_round`: the reserved rounds are the ONE thing allowed past
        # max_iterations, because they are the difference between a turn that
        # produced an answer and a turn that produced a promise. Reset at the
        # top of every pass, so it can never buy more than the single round the
        # latching flags already bound.
        while iterations < self.agent.max_iterations or extra_round:
            extra_round = False
            iterations += 1

            # Choose temperature: tool-calling vs final response
            current_temp = self.agent.temperature
            if use_response_temp and self.agent.response_temperature is not None:
                current_temp = self.agent.response_temperature
                self._debug_log(f"  Using response_temperature: {current_temp}")

            # Update system prompt if provider fell back to no-tools mode
            # (keeping the turn-scoped suffix: memory + attachments manifest)
            if self.provider.supports_tools is False and tool_defs:
                new_prompt = self._system_prompt_with_tools(tool_defs) + self._system_suffix
                if messages[0]["content"] != new_prompt:
                    messages[0]["content"] = new_prompt

            # Debug log: dump the COMPLETE payload sent to the LLM (system
            # prompt included — this is where "Available Agents" shows up).
            # Everything needed to replay the call by hand: who, on what, with
            # which sampling, which tool schemas, and the exact messages.
            self._debug_log(
                f"\n--- iteration {iterations}  agent '{self.agent.id}'"
                f"  depth {self.depth}"
                f"  {_now_iso()} ---")
            self._debug_log(
                f"Request: model={getattr(self.model_config, 'model', '?')} "
                f"temperature={current_temp} "
                f"protocol={'native' if self.provider.supports_tools is not False else 'text'} "
                f"tools_sent={len(openai_tools or [])} "
                f"messages={len(messages)}  (full payload in api.log.md)")
            # The payload itself is NOT dumped here: LLMProvider writes every
            # call to api.log.md, so repeating it would double the biggest thing
            # in the trace and let the two copies disagree. This file stays the
            # narrative — which iteration, which decision, which tool result.
            self.provider.trace_label = (
                f"agent '{self.agent.id}' iteration {iterations} depth {self.depth}")

            # Fit the payload BEFORE sending it. Doing this here rather than only
            # at the wire is the whole point: _build_payload's trim works on a
            # COPY, so the next iteration rebuilt from the full results and
            # overflowed again — five wasted 400s in one measured turn.
            ctx_state = await self._fit_context(
                messages, openai_tools, turn_start, recallable, pinned)
            ctx_peak = max(ctx_peak, ctx_state.get("used", 0))
            self.free_room = max(0, ctx_state.get("window", 0)
                                 - ctx_state.get("used", 0) - ctx_state.get("reserve", 0))
            just_demoted = ctx_state.get("demoted", 0)
            ctx_demoted += just_demoted
            # Declare it, ONCE per turn and only at depth 0 — same rule as the
            # default-model fallback notice: a sub-agent would emit its own
            # identical line, and every cap in this codebase says so out loud.
            # A compressed context is exactly what explains a thinner answer.
            if just_demoted and ctx_demoted == just_demoted and self.depth == 0:
                yield {"type": "notice",
                       "data": prompts.CONTEXT_COMPACTED_NOTICE.format(
                           window=ctx_state.get("window", 0))}

            # Stream LLM response token by token
            pre_tools = self.provider.supports_tools  # to detect a mid-call downgrade
            try:
                full_content = ""
                tool_calls_accum: dict[int, dict] = {}
                # Chain-of-thought is a SEPARATE channel: it never enters
                # full_content, so it reaches neither conversation[] (and thus
                # the next round's prompt) nor the reply the channels deliver
                # and a satellite speaks. One splitter per LLM call.
                splitter = ReasoningSplitter()
                # Rounds are concatenated into one block; separate them.
                pending_sep = "\n\n" if full_reasoning else ""

                async for chunk in self.provider.chat_completion_stream(
                    messages=messages,
                    tools=openai_tools,
                    temperature=current_temp,
                ):
                    # `or [{}]`, not a .get default: some endpoints (NVIDIA
                    # among them) close the stream with a usage-only chunk
                    # whose "choices" is PRESENT but empty, and [0] on it
                    # raised IndexError after the tool call had already
                    # arrived — the whole turn died as "list index out of
                    # range". Same guard as _accumulate in llm_provider.
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    events, full_content, added, pending_sep = self._reasoning_events(
                        splitter.feed(delta), full_content, pending_sep)
                    full_reasoning += added
                    for ev in events:
                        yield ev

                    if delta.get("tool_calls"):
                        for tc_delta in delta["tool_calls"]:
                            idx = tc_delta.get("index", 0)
                            if idx not in tool_calls_accum:
                                tool_calls_accum[idx] = {
                                    "id": tc_delta.get("id", f"call_{uuid.uuid4().hex[:8]}"),
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                }
                            if tc_delta.get("id"):
                                tool_calls_accum[idx]["id"] = tc_delta["id"]
                            func = tc_delta.get("function", {})
                            if func.get("name"):
                                tool_calls_accum[idx]["function"]["name"] += func["name"]
                            if func.get("arguments"):
                                tool_calls_accum[idx]["function"]["arguments"] += func["arguments"]

                # Release whatever was held back as a possibly-cut-off tag.
                events, full_content, added, pending_sep = self._reasoning_events(
                    (*splitter.finish(), False), full_content, pending_sep)
                full_reasoning += added
                for ev in events:
                    yield ev

            except Exception as e:
                # Ask the provider to explain it: only it knows which backend it
                # was talking to and at which URL (see LLMProvider.explain_error).
                err_msg = self.provider.explain_error(e)
                log.error("LLM stream failed: %s", err_msg)
                self._debug_log(f"LLM stream FAILED: {err_msg}")
                stream_error = err_msg
                # Break out of the loop; the post-loop code decides whether to
                # salvage a partial answer (tool results this turn) or surface
                # the error. Either way the error is reported if no reply exists.
                break

            tool_calls = [tool_calls_accum[i] for i in sorted(tool_calls_accum)] if tool_calls_accum else None

            # Debug log LLM response (complete)
            if full_reasoning:
                self._debug_log(f"LLM reasoning: {len(full_reasoning)} chars (see api.log.md)")
            self._debug_log(f"LLM response content: {full_content or ''}")
            if tool_calls:
                self._debug_log(f"  Structured tool_calls: {json.dumps(tool_calls, ensure_ascii=False)}")

            # Fallback: parse tool calls from text content. In NATIVE mode a
            # structured call is how the model calls tools, so prose is only
            # scavenged when it carries an explicit JSON call shape
            # (_looks_like_tool_call) — a final answer that merely MENTIONS
            # tool names (e.g. «retrieve it with memory_read(s-000014)») must
            # survive as the answer, not get eaten and replayed as junk calls.
            # In text mode the reply is the only call channel, so parse always.
            # Scoped to everything the agent HOLDS, not to what was sent: with
            # lazy tools the two differ, and a call to a held-but-unloaded tool
            # has to be recognised here or it would be read as prose.
            callable_defs = self._lazy_callable_defs(tool_defs)
            if not tool_calls and tool_defs and full_content and (
                    self.provider.supports_tools is False
                    or self._looks_like_tool_call(full_content, callable_defs)):
                parsed = self._parse_text_tool_calls(full_content, callable_defs)
                if parsed:
                    log.info("Stream fallback: parsed %d tool call(s) from text", len(parsed))
                    self._debug_log(f"  Parsed from text: {json.dumps(parsed, ensure_ascii=False)}")
                    tool_calls = parsed
                    full_content = ""
                    # Tell frontend to clear the streamed JSON text
                    yield {"type": "clear_tokens"}
                elif (self.provider.supports_tools is False
                        and malformed_retries < _MAX_MALFORMED_RETRIES
                        and self._looks_like_tool_call(full_content, callable_defs)):
                    # The model decided on a tool but its JSON doesn't parse — one
                    # stray quote inside a message is enough. Treating that as the
                    # final answer silently drops the step it had decided on (and
                    # ends a multi-step chain), so show it the problem and ask for
                    # the call again. Bounded, and only in text mode: a native
                    # tool_call is structured by construction.
                    malformed_retries += 1
                    log.info("Malformed text tool call, asking the model to resend")
                    self._debug_log("  MALFORMED tool call -> asking for a resend")
                    yield {"type": "clear_tokens"}
                    messages.append({"role": "assistant",
                                     "content": f"{prompts.UNPARSED_CALL_PREFIX} unparsed)\n{full_content}"})
                    add_control(_MALFORMED_CALL_PROMPT)
                    continue
            # A reply that is only a call to a tool this agent does not hold:
            # run it through the dispatch, whose permission check answers
            # "ERROR: Unknown tool", so the model learns it and answers in
            # words instead of the raw JSON reaching the user as the reply.
            if not tool_calls and tool_defs and full_content:
                stray = stray_tool_call(full_content)
                if stray:
                    self._debug_log(f"  Call to an unheld tool: {json.dumps(stray, ensure_ascii=False)}")
                    tool_calls = [stray]
                    full_content = ""
                    yield {"type": "clear_tokens"}

            # The endpoint rejected `tools` mid-call (auto probe -> text
            # protocol downgrade): this reply was produced WITHOUT the
            # text-protocol instructions in the prompt, so its lack of a tool
            # call means nothing. Redo the round once — the loop head rebuilds
            # the system prompt now that supports_tools is False.
            if (not tool_calls and tool_defs and not tools_downgrade_retried
                    and pre_tools is None and self.provider.supports_tools is False):
                tools_downgrade_retried = True
                iterations -= 1  # the model was flying blind; don't charge the round
                yield {"type": "clear_tokens"}
                self._debug_log("  Endpoint rejected tools -> redoing round with text-protocol prompt")
                continue

            # Deduplicate within same response + skip cross-iteration repeats
            if tool_calls:
                seen = set()
                unique = []
                for tc in tool_calls:
                    key = _tool_call_key(tc)
                    repeat = key in executed_calls
                    if repeat and recallable.get(key):
                        # Its result was demoted to a stub that said "call it
                        # again": honour that once. Without this the model obeys
                        # our own instruction and the call vanishes.
                        recallable.pop(key, None)
                        pinned.add(key)
                        repeat = False
                        self._debug_log(f"  RECALL allowed: {key[0]}({key[1][:80]})")
                    if key in seen or repeat:
                        self._debug_log(f"  DEDUP skipped: {key[0]}({key[1][:80]})")
                        continue
                    seen.add(key)
                    unique.append(tc)
                if len(unique) < len(tool_calls):
                    log.info("Filtered tool calls: %d -> %d", len(tool_calls), len(unique))
                if not unique and not full_content.strip():
                    # EVERY call was a repeat and the model said nothing else.
                    # Falling through leaves an assistant turn with content None
                    # and breaks out mute, which then trips the forced synthesis
                    # — a turn that ends in an apology because we swallowed its
                    # calls without a word. Say so instead, once, in the shape
                    # the malformed-call retry already uses.
                    if dedup_nudges < _MAX_MALFORMED_RETRIES:
                        dedup_nudges += 1
                        self._debug_log("  ALL CALLS DEDUPED -> nudging for an answer")
                        add_control(_REPEATED_CALLS_PROMPT)
                        continue
                tool_calls = unique or None

            # Check hard limit on total tool calls. The activation gate is
            # exempt: it executes nothing, and counting it would let the flag
            # spend an agent's whole budget on switching tools on. With the
            # flag off _is_gate_call is always False, so this drops to the
            # historical "forget every call".
            #
            # The last allowed iteration is checked here too, and for the same
            # reason: it is the point where the turn stops being able to work,
            # so it is the point where it must stop being able to work SILENTLY.
            # The Orin, 2026-11-27, second run: 15 calls of 20 and 10 iterations
            # of 10, a turn holding file_write, and a report file never written
            # because the two limits were checked in different places.
            budget_out = total_tool_calls >= max_tool_calls
            iterations_out = iterations >= self.agent.max_iterations
            if tool_calls and (budget_out or iterations_out):
                # Indices, not dicts: two identical calls (same name, same
                # arguments, no id — exactly what a looping small model emits)
                # are EQUAL, so `tc not in free` would hide the refused twin and
                # leave the replay below with nothing to hand back.
                free_idx: set[int] = set()
                for idx, tc in enumerate(tool_calls):
                    if self._is_gate_call(tc):
                        free_idx.add(idx)
                    elif (delivery_round and _tool_call_name(tc) == delivery_tool
                            and delivery_calls < _DELIVERY_CALLS_MAX):
                        delivery_calls += 1
                        self._debug_log(f"  DELIVERY: {delivery_tool} let past the budget "
                                        f"({delivery_calls}/{_DELIVERY_CALLS_MAX})")
                        free_idx.add(idx)
                free = [tc for i, tc in enumerate(tool_calls) if i in free_idx]
                if len(free_idx) < len(tool_calls):
                    self.budget_hit = ("max_tool_calls" if budget_out
                                       else "max_iterations")
                    refused_calls = [tc for i, tc in enumerate(tool_calls)
                                     if i not in free_idx]
                    refused = ", ".join(_tool_call_name(tc) for tc in refused_calls)
                    # The agent holds a tool that PRODUCES the turn's artifact
                    # (notify_user unattended, where nobody would read a forced
                    # answer; a declared writer attended, where the answer
                    # cannot be the file that was asked for): do not force the
                    # answer yet. Drop the refused calls, tell the model the
                    # budget is gone and that ONE tool is left, and send it
                    # that schema alone. Once per turn, and only while a round
                    # is still available. The refused names go first in the
                    # choice: a turn reaching for file_write must not be offered
                    # write_pdf because a list says so.
                    if not delivery_offered:
                        delivery_tool = self._delivery_tool(
                            callable_defs,
                            preferred=tuple(_tool_call_name(tc) for tc in refused_calls))
                    if delivery_tool and not delivery_offered:
                        delivery_offered = delivery_round = True
                        self._debug_log(
                            f"  {self.budget_hit} reached: refused {refused}; "
                            f"reserving a {delivery_tool} round")
                        log.warning("Agent '%s' hit %s; offering a %s round",
                                    self.agent.id, self.budget_hit, delivery_tool)
                        # Keep the refused calls in the conversation, paired
                        # with the result they never got (see _append_refused):
                        # that is what stops a small model from answering in
                        # prose about the file it had already composed.
                        self._append_refused(
                            messages, refused_calls, full_content,
                            pair_with=(delivery_tool
                                       if self.provider.supports_tools is not False
                                       else None))
                        add_control(self._delivery_prompt(delivery_tool))
                        system_content, tool_defs, openai_tools = self._prepare_turn(
                            self._delivery_defs(callable_defs, delivery_tool), attachments,
                            memory_context, transcribed=transcribed,
                            foreign_context=foreign_context)
                        messages[0] = {"role": "system", "content": system_content}
                        extra_round = True
                        continue
                    if not honest_round_used and not delivery_offered:
                        # No writer to reserve: the turn cannot produce the
                        # artifact, but it can still be HONEST about it. The
                        # refused calls used to vanish in silence here and the
                        # model answered without ever learning why — which is
                        # how a forced reply ends up promising, for "next time",
                        # the work that will never happen. One extra no-tool
                        # round, cheapest of the reserved rounds: no schemas.
                        #
                        # `not delivery_offered` is load-bearing: inside a
                        # delivery round the calls the cap still lets through
                        # must RUN (not be discarded for an honest answer), and
                        # the model already knows what is left.
                        # Its own latch and not `delivery_offered`: this is not
                        # a delivery round, and nothing downstream may read it
                        # as one.
                        honest_round_used = True
                        self._debug_log(f"  {self.budget_hit} reached: refused "
                                        f"{refused}; no delivery tool, forcing an "
                                        f"honest no-tool answer")
                        log.warning("Agent '%s' hit %s; no delivery tool held, "
                                    "forcing the answer", self.agent.id, self.budget_hit)
                        self._append_refused(
                            messages, refused_calls, full_content, pair_with=None)
                        add_control(self._cut_prompt(self.budget_hit))
                        system_content, tool_defs, openai_tools = self._prepare_turn(
                            [], attachments, memory_context,
                            transcribed=transcribed, foreign_context=foreign_context)
                        messages[0] = {"role": "system", "content": system_content}
                        use_response_temp = True
                        extra_round = True
                        continue
                    self._debug_log(f"  MAX TOOL CALLS reached ({max_tool_calls}), forcing answer")
                    log.warning("Agent '%s' hit max_tool_calls limit (%d)", self.agent.id, max_tool_calls)
                tool_calls = free or None

            # The model has answered with last round's pictures in front of it:
            # they leave the payload, or every later round would carry them.
            for index in shown_images:
                messages[index]["content"] = self._flatten_content(messages[index]["content"])
            shown_images.clear()

            assistant_msg = {"role": "assistant", "content": full_content or None}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
                assistant_msg["content"] = None
            messages.append(assistant_msg)

            if not tool_calls:
                break

            # Execute tool calls and stream results
            call_result_parts = []
            round_images: list[dict] = []
            for call_idx, tc in enumerate(tool_calls):
                func_name = tc["function"]["name"]
                call_id = tc.get("id", "")

                # Malformed arguments: report the error instead of silently
                # running the tool with empty args (which can do the wrong thing,
                # e.g. file_write with no path).
                func_args = _parsed_args(tc)
                if func_args is None:
                    raw_args = tc["function"].get("arguments", "{}")
                    result = f"ERROR: Could not parse tool arguments: {raw_args}"
                    if not self._is_gate_call(tc):
                        total_tool_calls += 1
                    executed_calls.add(_tool_call_key(tc))
                    step = self._make_step(func_name, {}, result)
                    trace_steps.append(step)
                    yield {"type": "tool_start", "data": {"tool": func_name, "arguments": {}}}
                    yield {"type": "tool_result", "data": _step_summary(step)}
                    if self.provider.supports_tools is False:
                        call_result_parts.append(f"- {func_name}: {result}")
                    else:
                        messages.append({"role": "tool", "tool_call_id": call_id, "content": result})
                    continue

                # The step this call becomes numbers it. Delegations that
                # follow one another start together: each announces itself
                # here, in order, and is waited for at its own turn in this
                # loop, so results and steps keep the order of the calls.
                call = len(trace_steps)
                if call not in self._calls:
                    batch = _started_together(tool_calls, call_idx)
                    if len(batch) > 1:
                        self._debug_log(f"  PARALLEL: {len(batch)} delegations started together")
                    for number, started in enumerate(batch, call):
                        yield {"type": "tool_start", "data": {
                            "tool": _tool_call_name(started),
                            "arguments": _tool_call_args(started), "call": number}}
                        self._launch(number, _tool_call_name(started),
                                     _tool_call_args(started))

                # Concurrent execution: agent_event envelopes pushed by a
                # delegated sub-agent stream out HERE, between its step's
                # tool_start and tool_result — exactly where the UI nests them.
                result = ""
                async for kind, item in self._follow(call):
                    if kind == "event":
                        yield item
                    else:
                        result = item
                if not self._is_gate_call(tc):
                    total_tool_calls += 1

                # Resource markers come out HERE, before the result flows
                # anywhere: the model (and the text protocol's replay) sees the
                # short note, the UI gets {path, mime, title, size} on the step.
                # Source markers too, leaving no note at all.
                result, step_resources, step_sources = resource_channel.extract(
                    result, config.workspace_dir(), unattended=self.unattended
                )
                if self._device_tools.get(func_name) == "image":
                    round_images += step_resources

                # A call that FAILED has not been answered, so it must stay
                # retryable: keying the dedup on (name, args) alone turned the
                # archive's own "the database is busy, retry in about 10
                # seconds" into a final answer — observed 2026-11-11, when a
                # mail report was forced out of half the data it had asked
                # for. The turn's max_tool_calls is what bounds the retries.
                #
                # A device tool reads the world as it is now (the screen, the
                # position): the same call a minute later is a new question.
                if (not result.lstrip().startswith("ERROR")
                        and func_name not in self._device_tools):
                    executed_calls.add(_tool_call_key(tc))
                # The model cannot count its own calls, and ten sequential
                # local_read(offset=…) reads of one manual is the loop this
                # exists for. The note rides the RESULT and not the tool schema,
                # so it costs nothing until it is needed — and it goes on BEFORE
                # _make_step, so the trace and the debug log show the model
                # exactly what the model saw.
                #
                # Never on a tool that DELIVERS (`"delivery": true`: sends,
                # writes). There a third call is the work itself — one message
                # per recipient, one file per document — and the note's "change
                # approach" read as a verdict on a send that had succeeded:
                # Orin, 2026-12-02, the model went on to try another bot and
                # Sylvia got the evening message twice.
                #
                # Nor on call_agent: three delegations are an orchestrator
                # fanning out, and "different search terms or a different
                # document" says nothing true about them. Its own guards are
                # the dedup on (agent, message) and the turn's budget.
                tool_repeats[func_name] = tool_repeats.get(func_name, 0) + 1
                if (tool_repeats[func_name] >= _REPEAT_TOOL_NUDGE_AT
                        and func_name not in repeat_nudged
                        and func_name != DELEGATION_TOOL
                        and not (self.tool_registry.get_definition(func_name)
                                 or {}).get("delivery")):
                    repeat_nudged.add(func_name)
                    result += prompts.REPEATED_TOOL_NOTE.format(
                        tool=func_name, n=tool_repeats[func_name])
                # The countdown a turn cannot see. Rides the LAST result of the
                # round — same shape as the repeat note, and for the same
                # reason: native tool calling has no "decide" nudge to carry it.
                # Finding out at zero is how a turn spends its whole budget
                # exploring and reaches the delivery with nothing left (Orin,
                # 2026-11-27: 20 calls of reading, not one line written).
                # Two notes, not one per count: at the quarter mark, where the
                # model can still choose what to drop, and at the last call.
                left = max_tool_calls - total_tool_calls
                if (left not in budget_warned
                        and left in (_budget_warn_at(max_tool_calls), 1)
                        and not delivery_round and call_idx == len(tool_calls) - 1):
                    budget_warned.add(left)
                    deliver_with = self._delivery_tool(callable_defs)
                    result += prompts.BUDGET_WARNING.format(
                        left=left, total=max_tool_calls) + (
                        prompts.BUDGET_WARNING_RESERVE.format(tool=deliver_with)
                        if deliver_with
                        else prompts.BUDGET_WARNING_NO_RESERVE)
                    self._debug_log(f"  BUDGET WARNING: {left} of {max_tool_calls} left")
                # Rich trace step (full result + the sub-agent trace
                # call_agent_handler recorded for this call). The SSE/
                # tool_results summary is a projection of the same step —
                # single source of truth.
                self.seen_texts.append(result)
                step = self._make_step(func_name, func_args, result,
                                       resources=step_resources,
                                       sources=step_sources, call=call)
                trace_steps.append(step)
                yield {"type": "tool_result", "data": {**_step_summary(step), "call": call}}
                self._debug_log(f"  Tool result: {func_name} -> {trace.content(result)}")

                if self.provider.supports_tools is False:
                    call_result_parts.append(f"- {func_name}: {result}")
                else:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": result,
                    })

            # For models without tool support: the text protocol has no
            # role:tool message, so the results come back as a labeled user turn
            # and the assistant turn replays the call the model just made.
            #
            # That replay matters. The turn used to be a bare "(used tool: X)"
            # marker, and models COPIED it as their next reply — a dead end: a
            # marker carries no call, so the turn ended there and a second agent
            # could never be reached. Echoing the canonical JSON teaches the
            # protocol instead, and the worst case (an identical repeat) is
            # caught by the dedup above rather than losing the turn. The marker
            # stays as the first line: is_scaffolding_message() keys on it to
            # keep this plumbing out of the next turn's history.
            if self.provider.supports_tools is False and call_result_parts:
                names = ", ".join(tc["function"]["name"] for tc in tool_calls)
                messages[-1] = {
                    "role": "assistant",
                    "content": f"{prompts.USED_TOOL_PREFIX} {names})\n" + "\n".join(
                        json.dumps({"name": tc["function"]["name"],
                                    "arguments": _tool_call_args(tc)}, ensure_ascii=False)
                        for tc in tool_calls),
                }
                messages.append({
                    "role": "user",
                    "content": (prompts.TOOL_RESULTS_PREFIX + "\n"
                                + "\n\n".join(call_result_parts)
                                + prompts.TOOL_RESULTS_NUDGE),
                })
                # The answering temperature belongs to the answer. While the
                # budget still allows a tool call, the next turn is a DECISION,
                # so keep the tool-calling temperature for it.
                if ((total_tool_calls >= max_tool_calls and not delivery_round)
                        or iterations + 1 >= self.agent.max_iterations):
                    use_response_temp = True
                self._debug_log("  Added 'decide: next tool or answer' nudge")

            # A picture a tool returned reaches the model in a user turn:
            # `tool` messages are text only on OpenAI-compatible endpoints.
            # The text protocol has just written one, so the picture rides it
            # (two user turns in a row break the templates that alternate).
            image_parts = self._image_parts(round_images)
            if image_parts:
                if self.provider.supports_tools is False:
                    messages[-1]["content"] = [
                        {"type": "text", "text": messages[-1]["content"]}] + image_parts
                else:
                    add_control([{"type": "text", "text": prompts.TOOL_IMAGES}] + image_parts)
                shown_images.append(len(messages) - 1)

            # Something was switched on this round: rebuild the payload so the
            # next call carries the schemas that just became visible.
            # _prepare_turn is called whole rather than reproduced — it is the
            # single place where the enum rewrites, the system suffix and
            # to_openai_format compose, and a second copy of that order would
            # drift. Its other arguments are turn constants, so the rebuilt
            # prompt differs from the first one only in its tool list.
            if self._lazy_dirty:
                self._lazy_dirty = False
                rebuilt = self._lazy_filter(self._full_tool_defs)
                if delivery_round:
                    rebuilt = self._delivery_defs(rebuilt, delivery_tool)
                system_content, tool_defs, openai_tools = self._prepare_turn(
                    rebuilt, attachments,
                    memory_context, transcribed=transcribed,
                    foreign_context=foreign_context)
                messages[0] = {"role": "system", "content": system_content}
                self._debug_log(
                    f"  LAZY activated: {', '.join(sorted(self._lazy_active | self._lazy_tools))}"
                    f" -> {len(tool_defs)} schema(s) now visible")
                # A round spent only on switching tools on did no work, so it is
                # not charged. Bounded by construction: the active set only
                # grows, so this can happen at most once per catalogue entry.
                if all(self._is_gate_call(tc) for tc in tool_calls):
                    iterations -= 1

        # Final response: last assistant content produced THIS turn only (never
        # reach into injected prior-turn history — see turn_start).
        final_text = ""
        for m in reversed(messages[turn_start:]):
            if m.get("role") == "assistant" and m.get("content"):
                final_text = m["content"]
                break

        # If the model looped on tool calls and never wrote an answer, force one
        # last no-tool synthesis from the tool results, streaming it to the user
        # (avoids ending the turn with the bare "(used tool: ...)" marker).
        if self._is_degenerate_reply(final_text) and trace_steps:
            yield {"type": "clear_tokens"}
            forced = ""
            splitter = ReasoningSplitter()
            pending_sep = "\n\n" if full_reasoning else ""
            try:
                async for chunk in self.provider.chat_completion_stream(
                    messages=self._synthesis_messages(messages, trace_steps),
                    tools=None,
                    temperature=self._synthesis_temp(),
                ):
                    # See the main loop above: usage-only chunks have choices=[].
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    events, forced, added, pending_sep = self._reasoning_events(
                        splitter.feed(delta), forced, pending_sep)
                    full_reasoning += added
                    for ev in events:
                        yield ev
                events, forced, added, pending_sep = self._reasoning_events(
                    (*splitter.finish(), False), forced, pending_sep)
                full_reasoning += added
                for ev in events:
                    yield ev
            except Exception as e:
                log.warning("Forced answer stream failed: %s", e)
            if forced.strip():
                final_text = forced.strip()
                # Into `messages` too: the conversation handed back is built
                # from it, and without this the turn's only real answer never
                # reached the stored history — the next turn saw the question
                # and no reply.
                messages.append({"role": "assistant", "content": final_text})
                self._debug_log("  Forced final answer synthesized")

        # No usable reply produced this turn: surface the LLM error (rather than
        # ending on an empty reply or, worse, echoing a prior turn's answer).
        if self._is_degenerate_reply(final_text) and stream_error:
            yield {"type": "error", "data": stream_error}
            final_text = f"ERROR: LLM call failed: {stream_error}"
        elif not final_text and iterations >= self.agent.max_iterations:
            final_text = prompts.NO_FINAL_RESPONSE
        if iterations >= self.agent.max_iterations and not self.budget_hit:
            self.budget_hit = "max_iterations"

        # Whole window back to the caller: system, EVERY history entry (the
        # foreign ones too — they were only kept out of the prompt), then what
        # this turn produced. Persisting `messages` alone would drop the
        # foreign turns from the stored conversation for good.
        # The turn-control prompts above are NOT stored: `conversation` is what
        # the caller persists and what the next turn reads back as dialogue.
        tail = [m for i, m in enumerate(messages[history_end:], history_end)
                if i not in control_indices]
        if self.history_message is not None and tail and tail[0].get("role") == "user":
            tail[0] = {**tail[0], "content": self.history_message}
        clean_messages = []
        for m in messages[:1] + history + tail:
            clean_messages.append(ChatMessage(
                role=m.get("role", "assistant"),
                content=self._flatten_content(m.get("content")),
                tool_calls=m.get("tool_calls"),
                tool_call_id=m.get("tool_call_id"),
                name=m.get("name"),
            ))

        response = ChatResponse(
            reply=final_text,
            reasoning=full_reasoning.strip(),
            conversation=clean_messages,
            iterations=iterations,
            tool_results=[_step_summary(s) for s in trace_steps],
            trace=self._build_trace(final_text, iterations, trace_steps),
            context=({**ctx_state, "peak_used": ctx_peak, "demoted": ctx_demoted}
                     if ctx_state else None),
        )
        yield {"type": "done", "data": response.model_dump()}
