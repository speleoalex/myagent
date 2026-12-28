"""Running the tool calls of a round: permission and restore point, launch
(the delegations of one round together), the sub-agents' events and traces,
the trace step and the notes on each result, the results handed back to the
model, the environment a tool runs in.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from contextvars import ContextVar
from typing import TYPE_CHECKING

from app import config, restore_points
from app.engine import embedding, imagegen, prompts, trace
from app.engine.turn.limits import budget_warn_at
from app.engine.turn.permissions import FROM_CHANNEL, changes_myagent
from app.engine.turn.state import TurnState
from app.engine.turn.tool_calls import (ACTIVATE_TOOLS, answer_may_change, bare_answer, listed_id_in,
                                        listed_ids, parsed_args, tool_call_args,
                                        tool_call_key, tool_call_name)
from app.storage.sessions import DELEGATION_TOOL, now_iso as _now_iso
from app.tools import resources as resource_channel
from app.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from app.engine.executor import Stores
    from app.engine.llm_provider import LLMProvider
    from app.models import Agent

log = logging.getLogger(__name__)


#: After this many calls to the SAME tool in one turn, each further result
#: carries prompts.REPEATED_TOOL_NOTE. 3 because two pages of a document is
#: normal reading and ten is the loop this exists for.
_REPEAT_TOOL_NUDGE_AT = 3

# How many delegations of one round run at the same time. A guard, not a
# design limit: a model that fans out to more gets them in batches of this size.
_DELEGATIONS_AT_ONCE = 4
#: Share (%) of the turn's free room one result of a tool that sizes its own
#: output may take (MYAGENT_RESULT_CHARS, read by the `file_read` tool). A
#: quarter: the turn still needs room to answer, the result is demoted later,
#: and on the 4B a smaller part is 28% of the turn's time less for the same
#: answers (measured 2026-12-23, 5 runs of 7 questions a quota: 26/35 right at
#: half against 27/35, 211 s a run against 152; the price is that a far page
#: of a long PDF is mistaken for the end of the file more often).
RESULT_SHARE = 25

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
    if tool_call_name(batch[0]) == DELEGATION_TOOL:
        for tc in tool_calls[index + 1:index + _DELEGATIONS_AT_ONCE]:
            if tool_call_name(tc) != DELEGATION_TOOL or parsed_args(tc) is None:
                break
            batch.append(tc)
    return batch


def step_summary(step: dict) -> dict:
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


class ToolRound:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    stores: Stores
    tool_registry: ToolRegistry
    provider: LLMProvider
    depth: int
    external: bool
    unattended: bool
    reply_to: dict | None
    seen_texts: list[str]
    restore_point: dict | None
    _calls: dict[int, asyncio.Task]
    _restore_task: asyncio.Task | None
    _sub_events: asyncio.Queue[dict]
    _sub_traces: dict[int, dict]
    _device_tools: dict[str, str | None]
    _device_of: dict

    async def _run_calls(self, turn: TurnState, tool_calls: list[dict],
                         callable_defs: list[dict]):
        """Run the round's tool calls, streaming their start, their sub-agents'
        events and their results, and record each result for the model."""
        turn.round_results.clear()
        turn.round_images.clear()
        for call_idx, tc in enumerate(tool_calls):
            func_name = tc["function"]["name"]
            call_id = tc.get("id", "")

            # Malformed arguments: report the error instead of silently
            # running the tool with empty args (which can do the wrong thing,
            # e.g. file_write with no path).
            func_args = parsed_args(tc)
            if func_args is None:
                raw_args = tc["function"].get("arguments", "{}")
                result = f"ERROR: Could not parse tool arguments: {raw_args}"
                if not self._is_gate_call(tc):
                    turn.total_tool_calls += 1
                    turn.progress.append(False)
                turn.executed_calls.add(tool_call_key(tc))
                step = self._make_step(func_name, {}, result)
                turn.trace_steps.append(step)
                yield {"type": "tool_start", "data": {"tool": func_name, "arguments": {}}}
                yield {"type": "tool_result", "data": step_summary(step)}
                self._hand_result(turn, func_name, call_id, result)
                continue

            # The step this call becomes numbers it. Delegations that
            # follow one another start together: each announces itself
            # here, in order, and is waited for at its own turn in this
            # loop, so results and steps keep the order of the calls.
            call = len(turn.trace_steps)
            if call not in self._calls:
                batch = _started_together(tool_calls, call_idx)
                if len(batch) > 1:
                    trace.log(f"  PARALLEL: {len(batch)} delegations started together")
                for number, started in enumerate(batch, call):
                    yield {"type": "tool_start", "data": {
                        "tool": tool_call_name(started),
                        "arguments": tool_call_args(started), "call": number}}
                    self._launch(number, tool_call_name(started),
                                 tool_call_args(started))

            # Concurrent execution: agent_event envelopes pushed by a
            # delegated sub-agent stream out HERE, between its step's
            # tool_start and tool_result — exactly where the UI nests them.
            result = ""
            async for kind, item in self._follow(call):
                if kind == "event":
                    yield item
                else:
                    result = item
            # What a device says with its picture, unless only OK, is read
            # again after the picture: the model reads the picture last, and
            # Qwen3.5 4B, told "NOT typed" before it, described the page and
            # stopped.
            said = result.partition("\n[[resource:")[0]
            # Resource markers come out HERE, before the result flows
            # anywhere: the model (and the text protocol's replay) sees the
            # short note, the UI gets {path, mime, title, size} on the step.
            # Source markers too, leaving no note at all.
            result, step_resources, step_sources = resource_channel.extract(
                result, config.workspace_dir(), unattended=self.unattended
            )
            if self._device_tools.get(func_name) == "image":
                turn.round_images += [dict(item, said=said if said != "OK" else "") for item in step_resources]

            if not self._is_gate_call(tc):
                turn.total_tool_calls += 1
                self._note_progress(turn, func_name, func_args, result)

            # A call whose answer may change stays runnable until it gets the
            # same answer twice: that is the loop, not the world changing.
            key = tool_call_key(tc)
            if (not answer_may_change(self.tool_registry.get_definition(func_name),
                                      func_args, result, func_name in self._device_tools)
                    or turn.last_answers.get(key) == result):
                turn.executed_calls.add(key)
            else:
                turn.last_answers[key] = result
            result = self._result_notes(turn, func_name, func_args, result,
                                        call_idx == len(tool_calls) - 1, callable_defs)
            # Rich trace step (full result + the sub-agent trace
            # call_agent_handler recorded for this call). The SSE/
            # tool_results summary is a projection of the same step —
            # single source of truth.
            self.seen_texts.append(result)
            step = self._make_step(func_name, func_args, result,
                                   resources=step_resources,
                                   sources=step_sources, call=call)
            turn.trace_steps.append(step)
            yield {"type": "tool_result", "data": {**step_summary(step), "call": call}}
            trace.log(f"  Tool result: {func_name} -> {trace.brief(result)}")

            self._hand_result(turn, func_name, call_id, result)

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
                    return f"ERROR: '{func_name}' {FROM_CHANNEL}"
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
            # The same share the file tools read from MYAGENT_RESULT_CHARS: an
            # MCP result is sized by the model's context, not by a constant.
            return await self.tool_registry.execute(func_name, func_args, executor=self,
                                                    max_output=self.room_chars(RESULT_SHARE))
        self._calls[call] = asyncio.create_task(run())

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

    def may_background(self) -> bool:
        """Is call_agent's ``background`` offered, and honoured, in this turn?
        Only to an agent granted it, and only in a turn whose session the
        result can come back to (see ``reply_to``)."""
        return bool(self.agent.background_jobs and self.reply_to and self.depth == 0)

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

    def record_sub_trace(self, trace: dict) -> None:
        """Keep a called agent's full trace for the step of the call that ran
        it, so the whole multi-agent flow is persisted recursively."""
        self._sub_traces[_CALL.get()] = trace

    async def _restore_point_first(self, func_name: str) -> str:
        """Before the first tool of a turn of an agent that can change MyAgent,
        a restore point (app/restore_points.py). Every call of the turn waits
        for it, and what the agent then does with shell_exec or the file tools
        in the same turn is covered too. "" to go on; an ERROR when no point
        could be taken: nothing runs without the way back."""
        if func_name == ACTIVATE_TOOLS:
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

    def _changes_myagent(self) -> bool:
        """Whether this agent holds a tool marked ``"restore_point": true``
        in its tool.json: one that rewrites agents, tools or code. The whole
        grant, also from outside: the point covers its shell too."""
        return any(changes_myagent(self.tool_registry, tid)
                   for tid in self.tool_registry.expand_tool_ids(self.agent.tools))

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

    @staticmethod
    def _image_parts(resources: list[dict]) -> list[dict]:
        """The pictures among a tool's resources as content parts, read back
        from the workspace where the resource channel left them, each followed
        by what its tool said with it."""
        parts = []
        for item in resources:
            try:
                raw = (config.workspace_dir() / item["path"]).read_bytes()
            except (KeyError, OSError):
                continue
            url = f"data:{item['mime']};base64,{base64.b64encode(raw).decode()}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
            if item.get("said"):
                parts.append({"type": "text", "text": item["said"]})
        return parts

    def _note_progress(self, turn: TurnState, func_name: str, func_args: dict,
                       result: str) -> None:
        """Record whether a call moved the turn forward: it did not fail, and
        its answer is new to the turn. A device's picture shows a screen that
        just changed, unless the device said otherwise."""
        answer = bare_answer(func_args, result)
        if self._device_tools.get(func_name) == "image":
            answer = result.partition("\n")[0].strip()
            fresh = answer == "OK" or answer not in turn.seen_answers
        else:
            fresh = answer not in turn.seen_answers
        turn.seen_answers.add(answer)
        turn.progress.append(fresh and not result.lstrip().startswith("ERROR"))

    def _result_notes(self, turn: TurnState, func_name: str, func_args: dict,
                      result: str, last_of_round: bool,
                      callable_defs: list[dict]) -> str:
        """The result with the notes it carries to the model: a result id
        passed where it does not open, a tool called too often, and the calls
        left in the turn's budget."""
        # The model cannot count its own calls, and ten sequential
        # local_read(offset=…) reads of one manual is the loop this
        # exists for. The note rides the RESULT and not the tool schema,
        # so it costs nothing until it is needed — and it goes on BEFORE
        # _make_step, so the trace and the debug log show the model
        # exactly what the model saw.
        #
        # Never on a tool that DELIVERS (`"delivery": true`: sends,
        # writes). There a third call is the work itself, one message per
        # recipient or one file per document, and the note's "change
        # approach" made the model redo a send that had succeeded: the
        # message went out twice.
        #
        # Nor on call_agent: three delegations are an orchestrator
        # fanning out, and "different search terms or a different
        # document" says nothing true about them. Its own guards are
        # the dedup on (agent, message) and the turn's budget.
        #
        # Nor on a device tool that answers with a picture (a desktop, a
        # page): look, act, look again is how it is worked. Told to change
        # approach at its third call, a model left the desktop for other
        # tools between focusing a field and typing in it.
        turn.tool_repeats[func_name] = turn.tool_repeats.get(func_name, 0) + 1
        definition = self.tool_registry.get_definition(func_name) or {}
        failed = result.lstrip().startswith("ERROR")
        # Ids a search listed, and a failed call that was handed one of them
        # (see LISTED_ID_NOTE): only on a failure, so a call that worked with
        # a value that happens to look like an id is never contradicted; never
        # on the reader, whose own error says what is wrong with the id.
        if definition.get("read_with") and not failed:
            for rid in listed_ids(result):
                turn.listed_ids.setdefault(rid, func_name)
        elif failed and turn.listed_ids:
            hit = listed_id_in(func_args, turn.listed_ids)
            if hit:
                lister = turn.listed_ids[hit[1]]
                opener = (self.tool_registry.get_definition(lister) or {}).get("read_with")
                if (opener and opener != func_name
                        and any(d["id"] == opener for d in callable_defs)):
                    result += prompts.LISTED_ID_NOTE.format(
                        value=hit[0], tool=lister, reader=opener, id=hit[1])
        if (turn.tool_repeats[func_name] >= _REPEAT_TOOL_NUDGE_AT
                and func_name not in turn.repeat_nudged
                and func_name != DELEGATION_TOOL
                and not definition.get("delivery")
                and self._device_tools.get(func_name) != "image"):
            turn.repeat_nudged.add(func_name)
            # A search that found things nobody opened: there "different
            # search terms" is the wrong advice (see UNREAD_RESULTS_NOTE).
            # Named only if this turn can call the reader.
            reader = definition.get("read_with")
            if (reader and not turn.tool_repeats.get(reader)
                    and any(d["id"] == reader for d in callable_defs)):
                result += prompts.UNREAD_RESULTS_NOTE.format(
                    tool=func_name, n=turn.tool_repeats[func_name], reader=reader)
            else:
                result += prompts.REPEATED_TOOL_NOTE.format(
                    tool=func_name, n=turn.tool_repeats[func_name])
        # The countdown a turn cannot see. Rides the LAST result of the
        # round, like the repeat note: native tool calling has no "decide"
        # nudge to carry it. A turn that finds out at zero has spent its
        # budget exploring and has nothing left to deliver with.
        # Two notes, not one per count: at the quarter mark, where the
        # model can still choose what to drop, and at the last call.
        # Renewed here and not at zero: a turn that will get more calls must
        # not be told to wrap up first.
        warn_at = budget_warn_at(self.agent.max_tool_calls)
        if last_of_round:
            self._renew_budget(turn, warn_at)
        left = turn.max_tool_calls - turn.total_tool_calls
        if (left not in turn.budget_warned
                and left in (warn_at, 1)
                and not turn.delivery_round and last_of_round):
            turn.budget_warned.add(left)
            deliver_with = self._delivery_tool(callable_defs)
            result += prompts.BUDGET_WARNING.format(
                left=left, total=turn.max_tool_calls) + (
                prompts.BUDGET_WARNING_RESERVE.format(tool=deliver_with)
                if deliver_with
                else prompts.BUDGET_WARNING_NO_RESERVE)
            trace.log(f"  BUDGET WARNING: {left} of {turn.max_tool_calls} left")
        return result

    def _hand_result(self, turn: TurnState, func_name: str, call_id: str, result: str) -> None:
        """A result as the protocol carries it back: a tool message, or a line
        of the round's text-protocol reply (see _hand_back_results)."""
        if self.provider.supports_tools is False:
            turn.round_results.append(f"- {func_name}: {result}")
        else:
            turn.messages.append({"role": "tool", "tool_call_id": call_id, "content": result})

    def _hand_back_results(self, turn: TurnState, tool_calls: list[dict]) -> None:
        """Close the round for the model: the text protocol's replay of the
        calls with their results, and the pictures the tools returned."""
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
        if self.provider.supports_tools is False and turn.round_results:
            names = ", ".join(tc["function"]["name"] for tc in tool_calls)
            turn.messages[-1] = {
                "role": "assistant",
                "content": f"{prompts.USED_TOOL_PREFIX} {names})\n" + "\n".join(
                    json.dumps({"name": tc["function"]["name"],
                                "arguments": tool_call_args(tc)}, ensure_ascii=False)
                    for tc in tool_calls),
            }
            turn.messages.append({
                "role": "user",
                "content": (prompts.TOOL_RESULTS_PREFIX + "\n"
                            + "\n\n".join(turn.round_results)
                            + prompts.TOOL_RESULTS_NUDGE),
            })
            # The answering temperature belongs to the answer. While the
            # budget still allows a tool call, the next turn is a DECISION,
            # so keep the tool-calling temperature for it.
            if ((turn.total_tool_calls >= turn.max_tool_calls and not turn.delivery_round)
                    or turn.iterations + 1 >= turn.max_iterations):
                turn.use_response_temp = True
            trace.log("  Added 'decide: next tool or answer' nudge")

        # A picture a tool returned reaches the model in a user turn:
        # `tool` messages are text only on OpenAI-compatible endpoints.
        # The text protocol has just written one, so the picture rides it
        # (two user turns in a row break the templates that alternate).
        image_parts = self._image_parts(turn.round_images)
        if image_parts:
            if self.provider.supports_tools is False:
                turn.messages[-1]["content"] = [
                    {"type": "text", "text": turn.messages[-1]["content"]}] + image_parts
            else:
                turn.add_control([{"type": "text", "text": prompts.TOOL_IMAGES}] + image_parts)
            turn.shown_images.append(len(turn.messages) - 1)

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
        # How much a tool that sizes its own result (file_read) may print: a
        # share of the room this turn has left, so a sheet comes whole to a
        # large window and in parts to a small one. Absent before the first fit.
        room = self.room_chars(RESULT_SHARE)
        if room:
            env["MYAGENT_RESULT_CHARS"] = str(room)
        # Settings → AI-generated marking: file_write adds the marker line to
        # the HTML it writes. Here and not in config.tool_env(), which is fixed
        # at startup: the switch must take effect without a restart.
        if config.ai_marking_enabled():
            env["MYAGENT_AI_MARKING"] = config.AI_MARKING
        return env
