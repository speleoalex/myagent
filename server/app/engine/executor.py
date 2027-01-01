from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from app import config, skills
from app.engine import trace
from app.models import Agent, ChatMessage, ChatResponse, ModelConfig
from app.engine.default_model import resolve_model_for_agent
from app.engine.llm_provider import LLMProvider
from app.engine.turn.attachments import Attachments
from app.engine.turn.context_fit import ContextFit
from app.engine.turn.earlier_turns import EarlierTurns
from app.engine.turn.history import flatten_content
from app.engine.turn.limits import Limits
from app.engine.turn.loop import Loop
from app.engine.turn.offered_tools import OfferedTools
from app.engine.turn.permissions import Permissions
from app.engine.turn.system_prompt import SystemPrompt
from app.engine.turn.text_calls import TextCalls
from app.engine.turn.tool_round import ToolRound
from app.tools import resources as resource_channel
from app.tools.registry import ToolRegistry
from app.storage.memory import MemoryStore
from app.storage.store import JsonStore

log = logging.getLogger(__name__)


@dataclass
class Stores:
    agents: JsonStore
    models: JsonStore
    # Per-agent long-term memory (None = memory subsystem not wired, e.g. in tests).
    # Carried here so sub-agents inherit the pointer via create_for_agent —
    # access is still gated per-agent by Agent.memory_enabled.
    memory: MemoryStore | None = None


class AgentExecutor(EarlierTurns, ContextFit, SystemPrompt, OfferedTools, Permissions, Limits,
                    ToolRound, TextCalls, Attachments, Loop):
    """Executes an agent: LLM call -> tool calls -> feed results -> repeat.

    run_stream() is the single implementation of the loop (an async generator
    of SSE-ready event dicts); run() drains it and returns the final
    ChatResponse for non-streaming callers (POST /api/chat, call_agent).
    This class holds the state and the entry points; each part of a turn is
    a mixin in app.engine.turn, whose __init__ lists them.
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
        # The devices this turn can call (engine.device_tools): the one its
        # message came from, then the pages that lend it theirs. Set by whoever
        # starts the turn and passed on by call_agent. Empty when nobody is
        # there to call: a wake, a channel, the non-streaming chat.
        self.devices: list = []
        # The device tools THIS turn offers: id -> what the tool returns, and
        # id -> the device that runs it (this turn's, or a remote one).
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
        # sizes its own result (recall_conversation, file_read) takes a share of,
        # through room_chars().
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
        # (notify_tools._deliver_once), which drops a second send of the same text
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
        # call_agent_handler and to the jobs. It changes what the tool results
        # CLAIM: "already displayed in the chat" is true of a web chat and of
        # a messaging channel, and is what talked the model out of attaching
        # the file it had just drawn (tools/resources.py:_note). And it takes
        # away the device tools declared `attended` (_device_defs): a tool
        # that acts on a screen does it only while somebody watches.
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
        # A view (a screen's frame) is one picture per slot: the turn keeps the
        # newest and drops the film behind it, in place — so the `done` event,
        # the session file and a caller's note of the files produced all see
        # one frame. Here and not in the UI: every reader of the trace gets it.
        resource_channel.collapse_views(steps, config.workspace_dir(), config.debug_enabled())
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
    # Public surface for internal tool handlers (app.tools.*_tools).
    # Handlers receive executor=self on dispatch; the public methods, here and
    # in the turn mixins, are their contract — they must never reach into
    # _private state directly.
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
        return [{"role": "user", "content": flatten_content(asked) or ""},
                {"role": "assistant", "content": partial}]

    def room_chars(self, share: int) -> int:
        """Characters one tool result may take: ``share`` % of the room the
        context had left after the last fit, at ~4 characters a token
        corrected by this model's tokenizer, a digit counting as a token by
        itself (LLMProvider._estimate_tokens). 0 when nothing was measured
        (no turn yet): the caller picks its own default."""
        if not self.free_room:
            return 0
        return int(self.free_room * share // 100 * 4 / max(self.provider.token_ratio(), 1.0))

    @property
    def delegations(self) -> list[dict]:
        """Past turns' sub-agent replies (what recall_delegation serves)."""
        return self._delegations

    def saw_text(self, needle: str) -> bool:
        """Whether ``needle`` appeared verbatim in something this turn showed
        the model (see ``seen_texts``). An ``&`` in a URL is also matched in its
        HTML-escaped form, as an address copied out of markup carries it."""
        if not needle:
            return False
        variants = {needle, needle.replace("&", "&amp;")}
        return any(v in t for t in self.seen_texts for v in variants)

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
