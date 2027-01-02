"""The agent loop of one turn. _run_stream_inner keeps only the control flow;
each phase is a method. The phases here open the turn, stream a reply and
close the turn; the others live with their feature: _open_attachments
(attachments), _lend_chat_tools, _turn_tool_defs and _load_activated_tools
(offered_tools), _calls_in_text (text_calls), drop_repeats (tool_calls),
_budget_gate (limits), _run_calls and _hand_back_results (tool_round).
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import TYPE_CHECKING

from app import skills
from app.engine import prompts, trace
from app.engine.reasoning import ReasoningSplitter
from app.engine.turn.history import (clean_conversation, flatten_content, newest_turns,
                                     split_history)
from app.engine.turn.permissions import invocation_refusal
from app.engine.turn.claimed_files import traced_missing_reads, traced_unbacked_files
from app.engine.turn.state import ModelReply, TurnState
from app.engine.turn.tool_calls import drop_repeats
from app.engine.turn.tool_round import step_summary
from app.models import ChatMessage, ChatResponse
from app.storage.sessions import now_iso as _now_iso
from app.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from app.engine.executor import Stores
    from app.engine.llm_provider import LLMProvider
    from app.models import Agent, ModelConfig

log = logging.getLogger(__name__)

# Every injected string lives in app.engine.prompts — see its docstring for why
# the scaffolding markers in particular must have exactly one definition.
_MALFORMED_CALL_PROMPT = prompts.MALFORMED_CALL
_REPEATED_CALLS_PROMPT = prompts.REPEATED_CALLS


class Loop:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    model_config: ModelConfig
    provider: LLMProvider
    stores: Stores
    tool_registry: ToolRegistry
    depth: int
    external: bool
    unattended: bool
    opening_steps: list[dict]
    history_message: str | None
    seen_texts: list[str]
    notified: dict[tuple[str, str], set[str]]
    budget_hit: str
    free_room: int
    _turn_fit: int
    _system_suffix: str
    _delegations: list[dict]
    _tool_results: list[dict]
    _restore_task: asyncio.Task | None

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
        # First, because the refusal below counts what is lent.
        chosen, lent_defs = await self._lend_chat_tools()
        refused = (invocation_refusal(invoked, self.agent, self._granted_tools(), self.external,
                                      self.stores, self.tool_registry) if invoked else "")
        if refused:
            # The conversation goes back as it came: the model never saw this
            # message, so there is nothing for a later turn to remember.
            trace.log(f"  {refused}")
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
        attachments = await self._open_attachments(attachments, transcribed)

        turn = TurnState(attachments=attachments, memory_context=memory_context,
                         transcribed=transcribed,
                         max_tool_calls=self.agent.max_tool_calls,
                         max_iterations=self.agent.max_iterations)

        turn.tool_defs = await self._turn_tool_defs(chosen, lent_defs, invoked, recent_tools)

        own_history = await self._turn_history(turn, conversation)

        self._open_messages(turn, own_history, user_message)

        # A report turn starts from the job's delegation step: shown first,
        # numbered first, recorded first.
        for step in self.opening_steps:
            yield {"type": "tool_start", "data": {"tool": step["tool"],
                                                  "arguments": step.get("arguments") or {},
                                                  "call": len(turn.trace_steps)}}
            yield {"type": "tool_result", "data": {**step_summary(step),
                                                   "call": len(turn.trace_steps)}}
            turn.trace_steps.append(step)
        # Which limit cut this turn short, "" when none did. Public: the
        # scheduler records it with the run, because a wake cut by its budget
        # still answers and looks finished while part of the task is not done.
        self.budget_hit = ""
        self._restore_task = None

        # `or extra_round`: the reserved rounds are the ONE thing allowed past
        # max_iterations, because they are the difference between a turn that
        # produced an answer and a turn that produced a promise. Reset at the
        # top of every pass, so it can never buy more than the single round the
        # latching flags already bound.
        while turn.iterations < turn.max_iterations or turn.extra_round:
            turn.extra_round = False
            turn.iterations += 1

            current_temp, notice = await self._open_round(turn)
            if notice:
                yield notice

            # Stream LLM response token by token
            pre_tools = self.provider.supports_tools  # to detect a mid-call downgrade
            reply = ModelReply()
            try:
                async for event in self._stream_reply(turn, reply, turn.messages,
                                                      turn.openai_tools, current_temp):
                    yield event
            except Exception as e:
                # Ask the provider to explain it: only it knows which backend it
                # was talking to and at which URL (see LLMProvider.explain_error).
                err_msg = self.provider.explain_error(e)
                log.error("LLM stream failed: %s", err_msg)
                trace.log(f"LLM stream FAILED: {err_msg}")
                turn.stream_error = err_msg
                # Break out of the loop; the post-loop code decides whether to
                # salvage a partial answer (tool results this turn) or surface
                # the error. Either way the error is reported if no reply exists.
                break
            full_content = reply.content
            tool_calls = reply.tool_calls()

            # Debug log LLM response (complete)
            if turn.reasoning:
                trace.log(f"LLM reasoning: {len(turn.reasoning)} chars (see api.log.md)")
            trace.log(f"LLM response content: {full_content or ''}")
            if tool_calls:
                trace.log(f"  Structured tool_calls: {json.dumps(tool_calls, ensure_ascii=False)}")

            # Scoped to everything the agent HOLDS, not to what was sent: with
            # lazy tools the two differ, and a call to a held-but-unloaded tool
            # has to be recognised here or it would be read as prose.
            callable_defs = self._lazy_callable_defs(turn.tool_defs)
            if not tool_calls and turn.tool_defs and full_content:
                tool_calls, resend = self._calls_in_text(turn, full_content, callable_defs)
                if resend:
                    yield {"type": "clear_tokens"}
                    turn.messages.append({"role": "assistant",
                                          "content": f"{prompts.UNPARSED_CALL_PREFIX} unparsed)\n{full_content}"})
                    turn.add_control(_MALFORMED_CALL_PROMPT)
                    continue
                if tool_calls:
                    full_content = ""
                    # Tell frontend to clear the streamed JSON text
                    yield {"type": "clear_tokens"}

            # The endpoint rejected `tools` mid-call (auto probe -> text
            # protocol downgrade): this reply was produced WITHOUT the
            # text-protocol instructions in the prompt, so its lack of a tool
            # call means nothing. Redo the round once — the loop head rebuilds
            # the system prompt now that supports_tools is False.
            if (not tool_calls and turn.tool_defs and not turn.tools_downgrade_retried
                    and pre_tools is None and self.provider.supports_tools is False):
                turn.tools_downgrade_retried = True
                turn.iterations -= 1  # the model was flying blind; don't charge the round
                yield {"type": "clear_tokens"}
                trace.log("  Endpoint rejected tools -> redoing round with text-protocol prompt")
                continue

            if tool_calls:
                tool_calls, nudge = drop_repeats(turn, tool_calls, full_content)
                if nudge:
                    turn.add_control(_REPEATED_CALLS_PROMPT)
                    continue

            tool_calls, redo = self._budget_gate(turn, tool_calls, full_content, callable_defs)
            if redo:
                continue

            # The model has answered with last round's pictures in front of it:
            # they leave the payload, or every later round would carry them.
            for index in turn.shown_images:
                turn.messages[index]["content"] = flatten_content(turn.messages[index]["content"])
            turn.shown_images.clear()

            assistant_msg = {"role": "assistant", "content": full_content or None}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
                assistant_msg["content"] = None
            turn.messages.append(assistant_msg)

            if not tool_calls:
                break

            # Execute tool calls and stream results
            async for event in self._run_calls(turn, tool_calls, callable_defs):
                yield event
            self._hand_back_results(turn, tool_calls)

            self._load_activated_tools(turn, tool_calls)

        async for event in self._close_turn(turn):
            yield event

    async def _turn_history(self, turn: TurnState,
                            conversation: list[ChatMessage] | None) -> list[dict]:
        """The prior conversation this turn sends as messages, newest first
        within its share of the context. Fills ``turn.history`` (the whole
        window) and ``turn.foreign_context``."""
        # Prior conversation (cleaned of tool-call artifacts). Memory-enabled
        # agents get a wide safety net: their real limit is the token-based
        # compactor (and _truncate_messages remains the last defense).
        # `history` is the whole window and is what goes back to the caller;
        # only the turns this agent may see as messages are sent (see
        # split_history for the foreign ones, quoted in the system prompt).
        if conversation:
            turn.history = clean_conversation(
                conversation,
                # A wake's history is already bounded by autonomy.task_history
                # (runs the task asked for, within a share of the context).
                max_messages=200 if self.agent.memory_enabled or self.unattended else 10,
            )
        own_history, turn.foreign_context = split_history(turn.history)
        # The shares are cut from what the MESSAGES may cost, i.e. after the
        # tool schemas and the answer's reserve (see context_state).
        self._turn_fit = (await self.provider.context_state(
            [], ToolRegistry.to_openai_format(turn.tool_defs) if turn.tool_defs else None))["fit"]
        return newest_turns(
            own_history, self._turn_fit * self.agent.history_share // 100,
            self._estimate_text_tokens)

    def _retool(self, turn: TurnState, tool_defs: list[dict]) -> None:
        """Build the system prompt and the schemas the next model call carries,
        for these tools. The first call of the turn opens ``turn.messages``."""
        system_content, turn.tool_defs, turn.openai_tools = self._prepare_turn(
            tool_defs, turn.attachments, turn.memory_context,
            transcribed=turn.transcribed, foreign_context=turn.foreign_context)
        system = {"role": "system", "content": system_content}
        if turn.messages:
            turn.messages[0] = system
        else:
            turn.messages.append(system)

    def _open_messages(self, turn: TurnState, own_history: list[dict],
                       user_message: str) -> None:
        """The turn's first payload: system prompt, history, the user's message."""
        # System prompt (tool descriptions injected if model doesn't support native tools)
        self._retool(turn, turn.tool_defs)
        turn.messages.extend(own_history)
        # Where the injected history ends: everything from here on is THIS
        # turn (user message included) — the slice the caller gets back.
        turn.history_end = len(turn.messages)

        # New user message (with attachments folded in / images as content parts)
        turn.messages.append({"role": "user", "content": self._build_user_content(user_message, turn.attachments)})
        # The model's own earlier prose is not a source: an address it once
        # composed would otherwise count as given in every later turn.
        self.seen_texts = [str(flatten_content(m.get("content")) or "")
                           for m in turn.messages if m.get("role") != "assistant"]
        self.notified = {}
        # Boundary between injected history and messages produced THIS turn. The
        # final-reply search must not reach back into a prior turn's answer, or
        # an LLM failure would silently echo the previous reply.
        turn.turn_start = len(turn.messages)

    async def _open_round(self, turn: TurnState):
        """Ready the payload of the next model call: the temperature it gets,
        the system prompt of the protocol in use, the context fitted to the
        window. Returns the temperature and a notice to emit, or None."""
        # Choose temperature: tool-calling vs final response
        current_temp = self.agent.temperature
        if turn.use_response_temp and self.agent.response_temperature is not None:
            current_temp = self.agent.response_temperature
            trace.log(f"  Using response_temperature: {current_temp}")

        # Update system prompt if provider fell back to no-tools mode
        # (keeping the turn-scoped suffix: memory + attachments manifest)
        if self.provider.supports_tools is False and turn.tool_defs:
            new_prompt = self._system_prompt_with_tools(turn.tool_defs) + self._system_suffix
            if turn.messages[0]["content"] != new_prompt:
                turn.messages[0]["content"] = new_prompt

        # Debug log: dump the COMPLETE payload sent to the LLM (system
        # prompt included — this is where "Available Agents" shows up).
        # Everything needed to replay the call by hand: who, on what, with
        # which sampling, which tool schemas, and the exact messages.
        trace.log(
            f"\n--- iteration {turn.iterations}  agent '{self.agent.id}'"
            f"  depth {self.depth}"
            f"  {_now_iso()} ---")
        trace.log(
            f"Request: model={getattr(self.model_config, 'model', '?')} "
            f"temperature={current_temp} "
            f"protocol={'native' if self.provider.supports_tools is not False else 'text'} "
            f"tools_sent={len(turn.openai_tools or [])} "
            f"messages={len(turn.messages)}  (full payload in api.log.md)")
        # The payload itself is NOT dumped here: LLMProvider writes every
        # call to api.log.md, so repeating it would double the biggest thing
        # in the trace and let the two copies disagree. This file stays the
        # narrative — which iteration, which decision, which tool result.
        self.provider.trace_label = (
            f"agent '{self.agent.id}' iteration {turn.iterations} depth {self.depth}")

        # Fit the payload here, before sending it: _build_payload's trim at the
        # wire works on a COPY, so every round would rebuild the full payload
        # and overflow again.
        turn.ctx_state = await self._fit_context(
            turn.messages, turn.openai_tools, turn.turn_start, turn.recallable, turn.pinned)
        turn.ctx_peak = max(turn.ctx_peak, turn.ctx_state.get("used", 0))
        self.free_room = max(0, turn.ctx_state.get("window", 0)
                             - turn.ctx_state.get("used", 0) - turn.ctx_state.get("reserve", 0))
        just_demoted = turn.ctx_state.get("demoted", 0)
        turn.ctx_demoted += just_demoted
        # Declare it, ONCE per turn and only at depth 0 — same rule as the
        # default-model fallback notice: a sub-agent would emit its own
        # identical line, and every cap in this codebase says so out loud.
        # A compressed context is exactly what explains a thinner answer.
        notice = None
        if just_demoted and turn.ctx_demoted == just_demoted and self.depth == 0:
            notice = {"type": "notice",
                      "data": prompts.CONTEXT_COMPACTED_NOTICE.format(
                          window=turn.ctx_state.get("window", 0))}
        return current_temp, notice

    async def _stream_reply(self, turn: TurnState, reply: ModelReply, messages: list[dict],
                            tools: list[dict] | None, temperature):
        """One model call: its answer and reasoning stream out as events, its
        content and tool calls collect in ``reply``. A failure of the call is
        raised to the caller, with what arrived until then left in ``reply``."""
        # Chain-of-thought is a SEPARATE channel: it never enters
        # reply.content, so it reaches neither conversation[] (and thus
        # the next round's prompt) nor the reply the channels deliver
        # and a satellite speaks. One splitter per LLM call.
        splitter = ReasoningSplitter()
        # Rounds are concatenated into one block; separate them.
        pending_sep = "\n\n" if turn.reasoning else ""

        async for chunk in self.provider.chat_completion_stream(
            messages=messages,
            tools=tools,
            temperature=temperature,
        ):
            # `or [{}]`, not a .get default: some endpoints (NVIDIA
            # among them) close the stream with a usage-only chunk
            # whose "choices" is PRESENT but empty, and [0] on it
            # raised IndexError after the tool call had already
            # arrived — the whole turn died as "list index out of
            # range". Same guard as _accumulate in llm_provider.
            delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
            events, reply.content, added, pending_sep = self._reasoning_events(
                splitter.feed(delta), reply.content, pending_sep)
            turn.reasoning += added
            for ev in events:
                yield ev

            if delta.get("tool_calls"):
                for tc_delta in delta["tool_calls"]:
                    idx = tc_delta.get("index", 0)
                    if idx not in reply.calls:
                        reply.calls[idx] = {
                            "id": tc_delta.get("id", f"call_{uuid.uuid4().hex[:8]}"),
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        }
                    if tc_delta.get("id"):
                        reply.calls[idx]["id"] = tc_delta["id"]
                    func = tc_delta.get("function", {})
                    if func.get("name"):
                        reply.calls[idx]["function"]["name"] += func["name"]
                    if func.get("arguments"):
                        reply.calls[idx]["function"]["arguments"] += func["arguments"]

        # Release whatever was held back as a possibly-cut-off tag.
        events, reply.content, added, pending_sep = self._reasoning_events(
            (*splitter.finish(), False), reply.content, pending_sep)
        turn.reasoning += added
        for ev in events:
            yield ev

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

    async def _close_turn(self, turn: TurnState):
        """The turn's reply: the last answer of this turn, a forced one when
        there is none, or the error. Ends with the ``done`` event."""
        # Final response: last assistant content produced THIS turn only (never
        # reach into injected prior-turn history — see turn_start).
        final_text = ""
        for m in reversed(turn.messages[turn.turn_start:]):
            if m.get("role") == "assistant" and m.get("content"):
                final_text = m["content"]
                break

        # If the model looped on tool calls and never wrote an answer, force one
        # last no-tool synthesis from the tool results, streaming it to the user
        # (avoids ending the turn with the bare "(used tool: ...)" marker).
        if self._is_degenerate_reply(final_text) and turn.trace_steps:
            forced = ModelReply()
            async for event in self._forced_answer(turn, forced):
                yield event
            final_text = forced.content.strip() or final_text

        # No usable reply produced this turn: surface the LLM error (rather than
        # ending on an empty reply or, worse, echoing a prior turn's answer).
        if self._is_degenerate_reply(final_text) and turn.stream_error:
            yield {"type": "error", "data": turn.stream_error}
            final_text = f"ERROR: LLM call failed: {turn.stream_error}"
        elif not final_text and turn.iterations >= turn.max_iterations:
            final_text = prompts.NO_FINAL_RESPONSE
        elif not final_text and self.depth == 0 and not self.unattended:
            yield {"type": "notice", "data": prompts.EMPTY_REPLY_NOTICE}
        if turn.iterations >= turn.max_iterations and not self.budget_hit:
            self.budget_hit = "max_iterations"
        trace_out = self._build_trace(final_text, turn.iterations, turn.trace_steps)
        unbacked = traced_unbacked_files(turn, final_text)
        if unbacked:
            trace_out["unbacked_files"] = unbacked
        missing = traced_missing_reads(turn)
        if missing:
            trace_out["missing_reads"] = missing
        withheld = getattr(self.provider, "last_pictures_withheld", 0)

        response = ChatResponse(
            reply=final_text,
            reasoning=turn.reasoning.strip(),
            conversation=self._conversation_out(turn),
            iterations=turn.iterations,
            tool_results=[step_summary(s) for s in turn.trace_steps],
            trace=trace_out,
            # "masked": the private values of the last call (app.engine.
            # privacy), greyed out in the chat and counted under the reply;
            # "mask_degraded": its detector could not read it all;
            # "pictures_withheld": how many pictures could not be covered and
            # were not sent. Read leniently: a provider double in a test
            # carries neither the flag nor the count.
            context=({**turn.ctx_state, "peak_used": turn.ctx_peak, "demoted": turn.ctx_demoted,
                      **({"masked": list(self.provider.last_masked)}
                         if self.provider.last_masked else {}),
                      **({"mask_degraded": True} if self.provider.last_mask_degraded else {}),
                      **({"pictures_withheld": withheld} if withheld else {})}
                     if turn.ctx_state else None),
        )
        yield {"type": "done", "data": response.model_dump()}

    @staticmethod
    def _is_degenerate_reply(text: str) -> bool:
        """A final reply that is empty or just one of the plumbing markers means
        the model looped on tool calls (or echoed a marker) instead of answering.

        One of the two places that must recognize the markers the text-protocol
        path writes; both read them from app.engine.prompts."""
        t = (text or "").strip()
        return (not t) or t.startswith(prompts.ASSISTANT_MARKER_PREFIXES)

    def _conversation_out(self, turn: TurnState) -> list[ChatMessage]:
        """The conversation the caller stores: the whole window, not what was
        sent to the model."""
        # Whole window back to the caller: system, EVERY history entry (the
        # foreign ones too — they were only kept out of the prompt), then what
        # this turn produced. Persisting `messages` alone would drop the
        # foreign turns from the stored conversation for good.
        # The turn-control prompts are NOT stored: `conversation` is what the
        # caller persists and what the next turn reads back as dialogue.
        tail = [m for i, m in enumerate(turn.messages[turn.history_end:], turn.history_end)
                if i not in turn.control_indices]
        if self.history_message is not None and tail and tail[0].get("role") == "user":
            tail[0] = {**tail[0], "content": self.history_message}
        return [ChatMessage(role=m.get("role", "assistant"),
                            content=flatten_content(m.get("content")),
                            tool_calls=m.get("tool_calls"),
                            tool_call_id=m.get("tool_call_id"),
                            name=m.get("name"))
                for m in turn.messages[:1] + turn.history + tail]
