"""The state of one turn of the agent loop.

AgentExecutor._run_stream_inner opens it, every phase of the loop reads and
writes it, and nothing here outlives the turn. One object, so that a phase can
be a method taking the turn instead of a stretch of one long function sharing
forty local variables.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TurnState:
    # What the turn was given. Constant once the turn is open.
    attachments: list[dict] | None
    memory_context: list | None
    transcribed: bool
    # The limits in force: the agent's own values, raised while the turn moves
    # forward (see Limits._renew_budget).
    max_tool_calls: int
    max_iterations: int
    # Turns answered by other agents, quoted in the system prompt.
    foreign_context: str | None = None
    # The whole history window, foreign turns included: what goes back to the
    # caller. Only part of it is sent as messages.
    history: list[dict] = field(default_factory=list)

    # The payload of the next model call.
    messages: list[dict] = field(default_factory=list)
    tool_defs: list[dict] = field(default_factory=list)
    openai_tools: list[dict] | None = None
    history_end: int = 0  # index in `messages` where the injected history ends
    turn_start: int = 0   # index in `messages` after this turn's user message

    iterations: int = 0
    total_tool_calls: int = 0
    budget_renewals: int = 0
    # One entry per counted call since the last allotment: did it bring
    # something the turn had not seen?
    progress: list[bool] = field(default_factory=list)
    # The answers behind it, each without the words of its own call.
    seen_answers: set[str] = field(default_factory=set)
    # Rich recursive trace (full results + sub-agents).
    trace_steps: list[dict] = field(default_factory=list)
    # (name, args) keys already run: a repeat is dropped before it runs.
    executed_calls: set[tuple] = field(default_factory=set)
    # The last answer of each key whose answer may change (a failure, a
    # device tool, a volatile call): the same answer twice puts the key in
    # executed_calls.
    last_answers: dict[tuple, str] = field(default_factory=dict)
    # Keys the demotion pass has granted ONE re-execution to, because their
    # result is no longer in the payload (see _fit_context), plus the keys
    # that already used their grant and must not be demoted again.
    recallable: dict[tuple, int] = field(default_factory=dict)
    pinned: set[tuple] = field(default_factory=set)
    # Last context snapshot, for ChatResponse.context.
    ctx_state: dict = field(default_factory=dict)
    ctx_peak: int = 0  # the turn's high-water mark, which is what we report
    ctx_demoted: int = 0
    # Calls per tool name, this turn.
    tool_repeats: dict[str, int] = field(default_factory=dict)
    # Tools we already warned about repeating.
    repeat_nudged: set[str] = field(default_factory=set)
    # Ids listed this turn by a tool that declares `read_with`, in order, each
    # with the tool that listed it (see ToolRound._result_notes).
    listed_ids: dict[str, str] = field(default_factory=dict)
    dedup_nudges: int = 0       # bounded "you already ran those" retries
    malformed_retries: int = 0  # text-mode tool calls we asked the model to resend
    # Chain-of-thought of every round, kept out of the answer.
    reasoning: str = ""
    # One free redo when the endpoint rejects `tools` mid-run.
    tools_downgrade_retried: bool = False
    # Switch to response_temperature after tool results.
    use_response_temp: bool = False
    # Last LLM failure, surfaced if no reply.
    stream_error: str | None = None

    # The reserved delivery round (see the budget check). Offered once; while
    # it lasts, delivery_tool alone is let past max_tool_calls, at most
    # _DELIVERY_CALLS_MAX times.
    delivery_tool: str | None = None
    delivery_round: bool = False
    delivery_offered: bool = False
    delivery_calls: int = 0
    # Which countdown notes already rode a tool result this turn. The count is
    # emitted at two counts only, the quarter mark and 1, so this set can hold
    # two entries, never one per count.
    budget_warned: set[int] = field(default_factory=set)
    # The extra no-tool round of a turn that ran out of budget with no
    # delivery tool to reserve (see the budget check). Kept apart from
    # `delivery_offered` so the two rounds cannot be confused for one another.
    honest_round_used: bool = False
    # One extra pass the limits themselves do not count: a reserved round is
    # opened AFTER the last allowed iteration has been spent, and without this
    # the loop guard would refuse it. The turn would end with the work done
    # and the file unwritten.
    extra_round: bool = False

    # Synthetic user turns the loop injects to steer ITSELF: the malformed
    # retry, the dedup nudge, the reserved round's prompt and the exhaustion
    # notice. They reach the model in this turn and are never stored as
    # dialogue: stored, the next turn reads them as the user's words and the
    # agent quotes them back.
    control_indices: set[int] = field(default_factory=set)
    # Messages holding a picture a tool returned in the last round. The model
    # sees them once.
    shown_images: list[int] = field(default_factory=list)
    # The current round, filled by _run_calls: its results as lines of the
    # text protocol's reply, and the pictures its tools returned.
    round_results: list[str] = field(default_factory=list)
    round_images: list[dict] = field(default_factory=list)

    def add_control(self, content: str | list) -> None:
        """Append a message of the loop's own, kept out of the stored history."""
        self.messages.append({"role": "user", "content": content})
        self.control_indices.add(len(self.messages) - 1)


@dataclass
class ModelReply:
    """One model call's reply as it streams in. The caller owns it, so what
    arrived before a failure is still there when the stream raises."""
    content: str = ""
    # Native tool calls, by the index the stream gives each one.
    calls: dict[int, dict] = field(default_factory=dict)

    def tool_calls(self) -> list[dict] | None:
        return [self.calls[i] for i in sorted(self.calls)] if self.calls else None
