"""Tool calls written in a reply's text: the only call channel of a model on
the text protocol, and the parse of last resort for a native one.
"""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from app.engine import trace
from app.engine.toolcall_parser import QWEN_FUNCTION, parse_tool_calls_from_text, stray_tool_call
from app.engine.turn.permissions import agent_can_call
from app.engine.turn.state import TurnState
from app.engine.turn.tool_calls import MAX_MALFORMED_RETRIES, looks_like_tool_call

if TYPE_CHECKING:
    from app.engine.executor import Stores
    from app.engine.llm_provider import LLMProvider
    from app.models import Agent

log = logging.getLogger(__name__)


class TextCalls:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    stores: Stores
    provider: LLMProvider

    def _calls_in_text(self, turn: TurnState, content: str,
                       callable_defs: list[dict]) -> tuple[list[dict] | None, bool]:
        """The tool calls a reply holds as text, and whether to ask the model
        for its call again because it did not parse."""
        text_mode = self.provider.supports_tools is False
        # In NATIVE mode a structured call is how the model calls tools, so
        # prose is only scavenged when it carries an explicit JSON call shape
        # (looks_like_tool_call) — a final answer that merely MENTIONS tool
        # names (e.g. «retrieve it with memory_read(s-000014)») must survive as
        # the answer, not get eaten and replayed as junk calls. Qwen's call
        # markup is a call on its own, whatever tool it names: the endpoint
        # left it unparsed. In text mode the reply is the only call channel,
        # so parse always.
        if (text_mode or looks_like_tool_call(content, callable_defs)
                or QWEN_FUNCTION.search(content)):
            parsed = self._parse_text_tool_calls(content, callable_defs)
            if parsed:
                log.info("Stream fallback: parsed %d tool call(s) from text", len(parsed))
                trace.log(f"  Parsed from text: {json.dumps(parsed, ensure_ascii=False)}")
                return parsed, False
            if (text_mode and turn.malformed_retries < MAX_MALFORMED_RETRIES
                    and looks_like_tool_call(content, callable_defs)):
                # The model decided on a tool but its JSON doesn't parse — one
                # stray quote inside a message is enough. Treating that as the
                # final answer silently drops the step it had decided on (and
                # ends a multi-step chain), so show it the problem and ask for
                # the call again. Bounded, and only in text mode: a native
                # tool_call is structured by construction.
                turn.malformed_retries += 1
                log.info("Malformed text tool call, asking the model to resend")
                trace.log("  MALFORMED tool call -> asking for a resend")
                return None, True
        # A reply that is only a call to a tool this agent does not hold:
        # run it through the dispatch, whose permission check answers
        # "ERROR: Unknown tool", so the model learns it and answers in
        # words instead of the raw JSON reaching the user as the reply.
        stray = stray_tool_call(content)
        if stray:
            trace.log(f"  Call to an unheld tool: {json.dumps(stray, ensure_ascii=False)}")
            return [stray], False
        return None, False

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
                if agent_can_call(self.agent, a)
            }
        return parse_tool_calls_from_text(content, definitions, agent_ids_provider)
