---
description: Create or change MyAgent's agents: their model, instructions, tools and who they may call.
tools: manage_agents
agent: myagent-manager
argument-hint: [the agent and what to change]
---

# Instructions for creating or changing an agent
- `list` to see what exists; `save` creates or updates. Updates are partial: pass only what changes. `copy_from` clones an agent.
- `tools` replaces the whole list: to add one, pass the agent's current ids plus the new one. An unknown id makes the result list the valid ids. Grant ONLY what the task needs: every tool costs context.
- Folder access is not a field: grant the file tools or local_search and name the folder in the system_prompt.
- `description` says WHEN to use the agent: a router reads it to delegate.
- system_prompt: short and imperative, with NO JSON tool-call examples: they make small models write JSON text instead of calling tools.
- The user deletes agents from the UI.

After "OK:", one or two sentences with the agent id and its tools, from the REAL result.
