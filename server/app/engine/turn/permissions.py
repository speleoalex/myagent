"""Who may call what: an agent's tool grants, the tools a web chat may lend,
the agents it may delegate to or schedule, the skills its turn can run.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from app import skills
from app.engine.turn.system_prompt import directory_entry
from app.engine.turn.tool_calls import ACTIVATE_TOOLS
from app.models import Agent
from app.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from app.engine.executor import Stores

# What a turn from a messaging channel is told about a tool that changes
# MyAgent (AgentExecutor.external): held, but not from there.
FROM_CHANNEL = ("changes MyAgent: not from a messaging channel. "
                "The user can ask for it in the web chat.")


def granted_tools(tool_registry: ToolRegistry, tools: list[str], external: bool) -> set[str]:
    """An agent's tool grants with group wildcards (``<category>/*``)
    expanded: the wildcard-aware form of ``x in agent.tools``. In a turn from
    outside (``external``) without the tools that change MyAgent."""
    granted = set(tool_registry.expand_tool_ids(tools))
    if external:
        granted = {tid for tid in granted if not changes_myagent(tool_registry, tid)}
    return granted


def changes_myagent(tool_registry: ToolRegistry, tool_id: str) -> bool:
    """Whether a tool rewrites agents, tools or code: ``"restore_point": true``
    in its tool.json."""
    return bool((tool_registry.get_definition(tool_id) or {}).get("restore_point"))


def lendable(definition: dict) -> bool:
    """Whether the user may lend this tool to a web chat's agent
    (AgentExecutor.chat_tools): any but the gate, which grants nothing, and
    those that change MyAgent ("restore_point": true). Lent, those would come
    without the managing agent's prompt, budget and model, and the restore
    point and the channel barrier read the agent's own grant."""
    return not definition.get("restore_point") and definition["id"] != ACTIVATE_TOOLS


def agent_can_call(caller_agent, target: dict) -> bool:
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


def agent_can_schedule(caller_agent, target: dict) -> bool:
    """Whether ``caller_agent`` may manage ``target``'s tasks.

    Single source of truth for the scheduling gate, the way agent_can_call is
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
            return f"ERROR: /{skill.id} {FROM_CHANNEL}"
        holders = [a["id"] for a in stores.agents.list_all()
                   if a.get("enabled", True) and set(missing)
                   <= set(tool_registry.expand_tool_ids(a.get("tools", [])))]
        return (f"ERROR: /{skill.id} needs {', '.join(missing)}. Agent "
                f"'{agent.id}' does not have {'it' if len(missing) == 1 else 'them'}."
                + (f" Agents that do: {', '.join(holders)}." if holders else ""))
    return ""


class Permissions:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    agent: Agent
    stores: Stores
    tool_registry: ToolRegistry
    external: bool
    _lent: set[str]
    _full_tool_defs: list[dict]
    _lazy_catalogue: list[dict]
    _turn_skills: dict[str, skills.Skill]

    def _granted_tools(self) -> set[str]:
        """The agent's tool grants with group wildcards (``<category>/*``)
        expanded — the wildcard-aware form of ``x in self.agent.tools``.
        Without the tools that change MyAgent in a turn from outside, with
        those the user lent this chat (chat_tools)."""
        return granted_tools(self.tool_registry, self.agent.tools, self.external) | self._lent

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
        if tool_id == ACTIVATE_TOOLS and (self._lazy_catalogue or self._turn_skills):
            return True
        if any(d["id"] == tool_id for d in self._full_tool_defs):
            return True
        self.tool_registry.mark_dirty()
        return tool_id in self._granted_tools()

    def _delegation_targets(self) -> list[dict]:
        """Raw agent dicts this agent is allowed to delegate to, and that
        directory_entry lists: the call_agent enum and the directory must
        name the same agents."""
        return [a for a in self.stores.agents.list_all()
                if agent_can_call(self.agent, a)
                and directory_entry(a, self.tool_registry) is not None]

    def can_call(self, target: dict) -> bool:
        """Whether THIS agent may delegate to ``target`` (a raw agent dict)."""
        return agent_can_call(self.agent, target)

    def _scheduling_targets(self) -> list[dict]:
        """Raw agent dicts whose schedule this agent may manage."""
        return [a for a in self.stores.agents.list_all()
                if agent_can_schedule(self.agent, a)]

    def scheduling_target_ids(self) -> list[str]:
        """Ids of the agents whose tasks this agent may manage:
        exactly the enum the schema advertises, so manage_tasks and
        autonomy_control enforce what the model was offered."""
        return sorted(a["id"] for a in self._scheduling_targets())
