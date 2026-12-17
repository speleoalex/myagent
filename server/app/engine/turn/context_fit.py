"""In-turn demotion of tool results, triggered by how full the context is.

A turn's tool results are appended to `messages` and re-sent on EVERY
iteration, so the cost is quadratic: measured on one real turn, 12 tool
calls (2 searches plus 10 local_read pages of one PDF) cost 22 model calls
and ~221k input tokens, and iterations 9-13 each overflowed a 16384-token
window, paid an HTTP 400, and were rescued by a trim that _build_payload
then threw away.

Why HERE and not in LLMProvider._trim_tool_results, which already trims at
the wire: the provider sees only {role, tool_call_id, content}. It does not
know WHICH tool produced a result or with what arguments, so all it can do
is head-slice a blob. The executor knows both, so its stub can say "call
local_read(id=…) again for the rest" — actionable instead of merely
shorter. The wire trim stays as the last-resort guard.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app import config
from app.engine import prompts, trace
from app.engine.llm_provider import LLMProvider
from app.engine.turn.earlier_turns import EarlierTurns
from app.engine.turn.tool_calls import tool_call_args, tool_call_key
from app.storage.sessions import DELEGATION_TOOL

if TYPE_CHECKING:
    from app.models import Agent

log = logging.getLogger(__name__)


class ContextFit:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    provider: LLMProvider

    #: Newest tool results never demoted. Measured: keeping 1 gives 3.0x fewer
    #: tokens and keeping 2 gives 2.2x, but a `search -> read -> read(offset)`
    #: chain routinely needs the previous page, so 2 is the honest default.
    _CTX_KEEP_VERBATIM = 2
    #: Head left in a stub. Deliberately _TOOL_RESULTS_CHARS_OLDER, reused: the
    #: across-turn and within-turn recency policies must not drift apart.
    _CTX_DEMOTE_CHARS = EarlierTurns._TOOL_RESULTS_CHARS_OLDER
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

    def _estimate_text_tokens(self, text: str) -> int:
        """Ratio-corrected token estimate of one text."""
        return self.provider.estimate_payload_tokens([{"content": text}])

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
                    keys.append(tool_call_key(tc))
                    if not args:
                        args = tool_call_args(tc) or {}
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
            trace.log(
                f"  CONTEXT: demoted {demoted} tool result(s) to fit "
                f"{state['used']}/{fit} tokens (window {state['window']})")
            log.info("Agent '%s': demoted %d tool result(s) to fit the context",
                     self.agent.id, demoted)
        return state
