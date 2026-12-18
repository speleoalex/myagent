---
description: Set up something network_scan found: an add-on, an MCP server, a device for Home Automation, a check for new devices.
tools: manage_addons, manage_mcp, manage_agents, manage_tools, manage_tasks
agent: myagent-manager
argument-hint: [a line of the network_scan result]
---

# Instructions for setting up what network_scan found
- addon <id>: `manage_addons` `install` <id>. Give its tools to the agent that will use them (`manage_agents` `save`: its current tools plus the new ones). The settings the result lists as not filled in: the user enters them on the Tools page.
- mcp: `manage_mcp` `save` an MCP server for that service, without any password. The user enters the password in Settings → MCP servers; then `manage_mcp` `test`.
- home-automation: `manage_agents` `list`, then `save` home-automation with one line per device under "My devices" (name, what it does, exact URL) and enabled true.
- tool: build it as the myagent-tools skill says, for the address or device shown. "no access for this user, group G": the user adds MyAgent's user to group G, you do not.
- the check for new devices: `manage_tasks` `add` with `agent_id` of an agent that has network_scan (give it with `manage_agents` if none has it), cron every 30 minutes, `check` = {"tool": "network_scan", "args": {"new_only": true}} and NO prompt.
- Never ask for a password or a token in the chat.

After "OK:", say what was set up and what the user still has to do, from the REAL results.
