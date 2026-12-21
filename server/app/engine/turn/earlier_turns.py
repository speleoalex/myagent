"""The system prompt's sections about earlier turns of the chat: the
agent's memory, what its sub-agents reported, what its tools returned.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.engine import prompts
from app.engine.turn.history import cut_text
from app.engine.turn.tool_calls import ACTIVATE_TOOLS
from app.storage.memory import topic_slug

if TYPE_CHECKING:
    from app.engine.executor import Stores
    from app.models import Agent


class EarlierTurns:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    stores: Stores
    _turn_fit: int
    _delegations: list[dict]
    _tool_results: list[dict]
    _device_tools: dict[str, str | None]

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
                md = cut_text(md, budget / cost) if budget > 0 else ""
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
        #
        # Nor is a device's picture (a screen, a page): the model saw it for
        # one round, and what is carried over is the file's path. After a turn
        # at a desktop the four entries of the window were four such paths.
        facts = [t for t in self._tool_results
                 if t.get("tool") != ACTIVATE_TOOLS
                 and self._device_tools.get(t.get("tool")) != "image"]
        window = facts[-self._TOOL_RESULTS_WINDOW:]
        lines = []
        for pos, t in enumerate(reversed(window)):      # newest first
            result = t.get("result") or ""
            # A note about the turn stays in that turn: carried over, "5 of 30
            # tool calls left in this turn" opened the next one.
            cut = min((at for at in map(result.find, prompts.TURN_NOTE_STARTS) if at >= 0),
                      default=len(result))
            result = " ".join(result[:cut].split())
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
