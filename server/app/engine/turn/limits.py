"""The limits of a turn and what happens at them: the budget of tool calls
and iterations, the reserved delivery round, the countdown, the answer the
model is forced into when nothing is left.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.engine import prompts, trace
from app.engine.llm_provider import LLMProvider
from app.engine.turn.state import ModelReply, TurnState
from app.engine.turn.tool_calls import tool_call_name

if TYPE_CHECKING:
    from app.models import Agent

log = logging.getLogger(__name__)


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

# The agent's max_tool_calls is a first allotment: a turn that is still moving
# forward gets the same amount again, up to this many times the agent's number.
# A fixed cap cut turns whose calls were all different and all useful as if
# they were looping; the ceiling stays because every call resends the context.
_BUDGET_CEILING = 3
# Moving forward = this share of the calls since the last allotment brought
# something new (at least two calls: one answer proves nothing, and a budget of
# 1 means 1). Measured on recorded turns of a 4B, 2026-12-28: 42 long turns
# that were working sat at 1.0, 16 that kept looking for a missing file between
# 0.46 and 0.67. The last few calls alone do not tell them apart: a wandering
# turn has runs of new answers too.
_PROGRESS_SHARE = 0.75

_FORCE_ANSWER_PROMPT = prompts.FORCE_ANSWER


def budget_warn_at(max_tool_calls: int) -> int:
    """The count at which the countdown first appears for this budget."""
    return max(_BUDGET_WARN_MIN,
               min(_BUDGET_WARN_MAX, int(max_tool_calls * _BUDGET_WARN_FRACTION)))


class Limits:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    provider: LLMProvider
    unattended: bool
    continues: bool
    budget_hit: str

    def _renew_budget(self, turn: TurnState, near: int) -> None:
        """Give the turn its budget again when `near` calls or rounds are left
        and it is still moving forward. Not to a background job, which already
        goes on in another turn, and not once the delivery round is open."""
        left = min(turn.max_tool_calls - turn.total_tool_calls,
                   turn.max_iterations - turn.iterations)
        if (left > near or turn.budget_renewals >= _BUDGET_CEILING - 1
                or self.continues or turn.delivery_offered
                or len(turn.progress) < 2
                or sum(turn.progress) < _PROGRESS_SHARE * len(turn.progress)):
            return
        turn.budget_renewals += 1
        turn.max_tool_calls += self.agent.max_tool_calls
        # A round usually carries one call, and the last round can only answer:
        # with fewer rounds than calls plus one, some could never be spent.
        turn.max_iterations = max(
            turn.max_iterations,
            turn.iterations + turn.max_tool_calls - turn.total_tool_calls + 1)
        turn.budget_warned.clear()
        turn.progress.clear()
        trace.log(f"  BUDGET RENEWED ({turn.budget_renewals}): {turn.max_tool_calls} "
                  f"tool calls, {turn.max_iterations} iterations")

    def _budget_gate(self, turn: TurnState, tool_calls: list[dict] | None, content: str,
                     callable_defs: list[dict]) -> tuple[list[dict] | None, bool]:
        """The calls the turn's limits still let through; and whether a
        reserved round was opened instead, for the loop to go round again."""
        # Check hard limit on total tool calls. The activation gate is
        # exempt: it executes nothing, and counting it would let the flag
        # spend an agent's whole budget on switching tools on. With the
        # flag off _is_gate_call is always False, so this drops to the
        # historical "forget every call".
        #
        # The last allowed iteration is checked here too: past it the turn can
        # no longer work, and it must not stop SILENTLY. With the two limits
        # checked in different places, a turn holding file_write reached both
        # and never wrote its report.
        budget_out = turn.total_tool_calls >= turn.max_tool_calls
        iterations_out = turn.iterations >= turn.max_iterations
        if not (tool_calls and (budget_out or iterations_out)):
            return tool_calls, False
        # Indices, not dicts: two identical calls (same name, same
        # arguments, no id — exactly what a looping small model emits)
        # are EQUAL, so `tc not in free` would hide the refused twin and
        # leave the replay below with nothing to hand back.
        free_idx: set[int] = set()
        for idx, tc in enumerate(tool_calls):
            if self._is_gate_call(tc):
                free_idx.add(idx)
            elif (turn.delivery_round and tool_call_name(tc) == turn.delivery_tool
                    and turn.delivery_calls < _DELIVERY_CALLS_MAX):
                turn.delivery_calls += 1
                trace.log(f"  DELIVERY: {turn.delivery_tool} let past the budget "
                          f"({turn.delivery_calls}/{_DELIVERY_CALLS_MAX})")
                free_idx.add(idx)
        free = [tc for i, tc in enumerate(tool_calls) if i in free_idx]
        if len(free_idx) < len(tool_calls):
            self.budget_hit = ("max_tool_calls" if budget_out
                               else "max_iterations")
            refused_calls = [tc for i, tc in enumerate(tool_calls)
                             if i not in free_idx]
            refused = ", ".join(tool_call_name(tc) for tc in refused_calls)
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
            if not turn.delivery_offered:
                turn.delivery_tool = self._delivery_tool(
                    callable_defs,
                    preferred=tuple(tool_call_name(tc) for tc in refused_calls))
            if turn.delivery_tool and not turn.delivery_offered:
                turn.delivery_offered = turn.delivery_round = True
                trace.log(
                    f"  {self.budget_hit} reached: refused {refused}; "
                    f"reserving a {turn.delivery_tool} round")
                log.warning("Agent '%s' hit %s; offering a %s round",
                            self.agent.id, self.budget_hit, turn.delivery_tool)
                # Keep the refused calls in the conversation, paired
                # with the result they never got (see _append_refused):
                # that is what stops a small model from answering in
                # prose about the file it had already composed.
                self._append_refused(
                    turn.messages, refused_calls, content,
                    pair_with=(turn.delivery_tool
                               if self.provider.supports_tools is not False
                               else None))
                turn.add_control(self._delivery_prompt(turn.delivery_tool))
                self._retool(turn, self._delivery_defs(callable_defs, turn.delivery_tool))
                turn.extra_round = True
                return None, True
            if not turn.honest_round_used and not turn.delivery_offered:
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
                turn.honest_round_used = True
                trace.log(f"  {self.budget_hit} reached: refused "
                          f"{refused}; no delivery tool, forcing an "
                          f"honest no-tool answer")
                log.warning("Agent '%s' hit %s; no delivery tool held, "
                            "forcing the answer", self.agent.id, self.budget_hit)
                self._append_refused(
                    turn.messages, refused_calls, content, pair_with=None)
                turn.add_control(self._cut_prompt(self.budget_hit))
                self._retool(turn, [])
                turn.use_response_temp = True
                turn.extra_round = True
                return None, True
            trace.log(f"  MAX TOOL CALLS reached ({turn.max_tool_calls}), forcing answer")
            log.warning("Agent '%s' hit max_tool_calls limit (%d)", self.agent.id, turn.max_tool_calls)
        return free or None, False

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

    @staticmethod
    def _delivery_defs(tool_defs: list[dict], tool_id: str | None) -> list[dict]:
        """The payload of the reserved round: the delivery tool and nothing else.

        The model is told that one tool is left; sending it the others as well
        would contradict the prompt with the schema, and the schema wins."""
        return [d for d in tool_defs if d["id"] == tool_id]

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
                 if pair_with and tool_call_name(tc) == pair_with]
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
                trace.log("  NO REPLAY: refused call has no unique id")
            messages.append({"role": "assistant", "content": full_content})

    async def _forced_answer(self, turn: TurnState, reply: ModelReply):
        """A last answer without tools, from the turn's tool results, streamed
        to the user like any reply and added to ``turn.messages``."""
        yield {"type": "clear_tokens"}
        try:
            async for event in self._stream_reply(
                    turn, reply, self._synthesis_messages(turn.messages, turn.trace_steps),
                    None, self._synthesis_temp()):
                yield event
        except Exception as e:
            log.warning("Forced answer stream failed: %s", e)
        if reply.content.strip():
            # Into `messages` too: the conversation handed back is built
            # from it, and without this the turn's only real answer never
            # reached the stored history — the next turn saw the question
            # and no reply.
            turn.messages.append({"role": "assistant", "content": reply.content.strip()})
            trace.log("  Forced final answer synthesized")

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

    def _synthesis_temp(self):
        return (self.agent.response_temperature
                if self.agent.response_temperature is not None else self.agent.temperature)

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
