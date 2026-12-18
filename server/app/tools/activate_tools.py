"""activate_tools, the gate of Agent.lazy_tools: a category of tools switched
on for the rest of the turn, or a skill loaded."""

from __future__ import annotations

import re


# Same lesson as manage_tasks' _NOT_SCHEDULED and recall_delegation's
# _NOT_RECALLED: a bare "ERROR: ..." makes a small model give up and tell the
# user the capability is missing. Every refusal here names the valid keys and
# asks for the retry in the SAME turn.
_NOT_ACTIVATED = "NOTHING ACTIVATED — "


async def activate_tools_handler(category: str = "", executor=None,
                                 **kwargs) -> str:
    """Switch a category of tools on for the rest of this turn, or load a
    skill: its instructions come back, with its tools switched on.

    The schema advertises ONE category, because that is what a small model
    handles reliably and the round it costs is refunded. The handler still
    accepts a comma- or space-separated list: models write one anyway, and
    rejecting it would spend a real iteration teaching syntax.

    The executor does the work (activate_tool_categories); this only talks. The
    reply names the tools that just became callable, so the model can call one
    immediately instead of asking what it got.
    """
    if executor is None:
        return "ERROR: No executor context available for activate_tools"
    keys = [k for k in re.split(r"[,\s]+", (category or "").strip()) if k]
    available = executor.lazy_catalogue_keys()
    # A skill key returns its instructions, with its tools switched on
    # (executor.load_skill). Answered first: the model asked to be told how.
    loaded = []
    for key in [k for k in keys if executor.turn_skill(k) is not None]:
        keys.remove(key)
        text = executor.load_skill(executor.turn_skill(key))
        loaded.append(text if text is not None else
                      f"The instructions of skill {key} could not be read: "
                      "go on with your tools.")
    if loaded and not keys:
        return "\n\n".join(loaded)
    categories = [k for k in available if executor.turn_skill(k) is None]
    if not categories:
        # The flag is off (the gate lists only skills), or every category is
        # already on. Either way the schemas are already there: say so rather
        # than offering the skills as the categories to pick.
        return "\n\n".join(loaded + [
            "Every tool you hold is already available. Call the one you "
            "need directly, without activating anything."])
    if not keys:
        return (_NOT_ACTIVATED + "no category was given. Call activate_tools "
                f"again with category set to one of: {', '.join(available)}.")

    # An agent's name is not a category: switch call_agent on and say how to
    # reach that agent, instead of a refusal the model reads as "no coder".
    agents = [k for k in keys if executor.delegation_target(k)]
    if agents:
        keys = [k for k in keys if k not in agents] + ["call_agent"]
        loaded.append(f"{', '.join(agents)} is an agent, not a category. "
                      "call_agent is now on: call it with agent_id="
                      f"'{agents[0]}' and the request as message.")
    activated, unknown = executor.activate_tool_categories(keys)
    if unknown and not activated:
        return (_NOT_ACTIVATED + f"unknown category: {', '.join(unknown)}. "
                f"Call activate_tools again with one of: {', '.join(available)}.")

    parts = []
    if activated:
        names = executor.lazy_tool_names(activated)
        parts.append(f"OK, you can now call: {', '.join(names)}.")
    else:
        parts.append(f"Already active: {', '.join(keys)}. Call its tools "
                     "directly.")
    if unknown:
        parts.append(f"Ignored unknown category: {', '.join(unknown)}.")
    return "\n\n".join(loaded + [" ".join(parts)])
