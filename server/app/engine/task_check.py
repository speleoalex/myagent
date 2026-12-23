"""A task's check (Task.check): one tool the scheduler runs with no model.

Most runs of a task that watches something find nothing, and a wake that finds
nothing still costs a whole turn: on the 4B about a minute of the GPU, every
25 minutes, to answer NOOP. A check moves the looking into a tool, which holds
the rule and its own state (MYAGENT_STATE_DIR), and leaves the model only what
needs one. What the check prints is read by AutonomyService._run, with the
contract every tool already has: nothing or NOOP, ERROR, or the news.

The tool runs as in one of the agent's own turns: its grants, its environment,
its sandbox. Not through an AgentExecutor, which picks a model first and may
probe it: a check must work with the model down, which is when an alarm sent
with no model is needed most.
"""
from __future__ import annotations

import json

from app.engine.executor import AgentExecutor
from app.models import Agent, TaskCheck


def problem(check: TaskCheck | None, agent_tools: list[str], registry) -> str:
    """Why an agent with these grants cannot run this check, "" when it can.

    Asked when the task is saved, so a wrong check is refused there and not at
    its first run at night, and again at every run: a grant taken away since
    then makes the task fail, and the user hears of it."""
    if check is None:
        return ""
    meta = registry.get_definition(check.tool)
    if meta is None or check.tool not in registry.expand_tool_ids(agent_tools):
        return f"the agent does not hold the tool {check.tool!r}"
    if meta.get("internal"):
        # call_agent would run a whole agent: that is a wake, not a check.
        return f"{check.tool!r} is an internal tool: a check runs a tool of its own"
    if not meta.get("enabled", True):
        return f"the tool {check.tool!r} is disabled"
    return ""


def describe(check: TaskCheck) -> str:
    """A check as a list shows it: the tool and its arguments."""
    args = json.dumps(check.args, ensure_ascii=False) if check.args else ""
    return f"{check.tool} {args}".strip()


class _ToolContext:
    """What ToolRegistry.execute reads off an executor to run a tool for an
    agent. The environment is the executor's own method, so a check sees what
    a turn of the agent sees, variable for variable."""

    unattended = True   # nobody reads the output as it is produced

    def __init__(self, agent: Agent, stores):
        self.agent = agent
        self.stores = stores
        self.sandboxed = bool(agent.sandbox)

    tool_env_overrides = AgentExecutor.tool_env_overrides

    @staticmethod
    def room_chars(share: float) -> int:
        """No turn, so no window to share: the tool sizes its result itself
        (no MYAGENT_RESULT_CHARS), as before the first fit of a turn."""
        return 0


async def run(check: TaskCheck, agent: Agent, registry, stores) -> str:
    """Run the check for ``agent`` and return what it printed, stripped. A
    check the agent may not run comes back as an ERROR, like a failed tool."""
    refused = problem(check, agent.tools, registry)
    if refused:
        return f"ERROR: check not run: {refused}"
    out = await registry.execute(check.tool, check.args,
                                 executor=_ToolContext(agent, stores))
    return (out or "").strip()
