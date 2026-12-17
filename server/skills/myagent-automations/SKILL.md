---
description: Set up an automation: "check X and tell me when Y", "warn me if Z happens".
tools: manage_tools, manage_agents, manage_tasks, notify_user
agent: myagent-manager
argument-hint: [what to check and when to warn]
---

# Instructions for "check X and tell me when Y"
1) The check is a tool: `manage_tools` `save` one that reads X, keeps what it needs between runs in `$MYAGENT_STATE_DIR`, applies the rule, and prints NOTHING, or the message for the user.
2) `test` it twice: once where it must print nothing, once where it must print the message.
3) Give the tool to the agent that will run the check: `manage_agents` `list`, then `save` that agent with its tools plus the new id.
4) `manage_tasks` `add` with `agent_id` (that agent), `cron`, `check` = {"tool": "<id>", "args": {...}} and NO prompt: what the check prints is sent to the user as it is.
5) `notify_user` a test message, to know it reaches the right person.
6) Tell the user what the check cannot see.
