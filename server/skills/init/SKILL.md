---
description: First setup: scan the local network and this machine, and propose what MyAgent can use (devices, databases, model servers, shares, cameras, printers).
argument-hint: [network, e.g. 192.168.1.0/24]
disable-model-invocation: true
tools: network_scan
---

1. Call network_scan. If an ARGUMENTS line follows, pass it as subnet.
2. Show the user a numbered list, one line per host or device of the result: what it is, what MyAgent could do with it, what it needs. Only what the result shows; to know a host better, call network_scan with host.
3. Add one last item: a check that warns the user when a new device joins the network.
4. Ask which ones to set up, then stop. Change nothing in this turn.
5. When the user has chosen, for each item:
   - addon, mcp, home-automation, tool, the check: ask myagent-manager to set it up with call_agent, passing the item's line. Without call_agent, tell the user to ask MyAgent Manager.
   - models: tell the user to add the URL in Models.
   - folder: tell the user to mount the share, then give its path to an agent as its folder.
   - satellite: tell the user to install the MyAgent satellite on this machine, as satellite/README.md in the MyAgent repository says.
6. Never ask for a password or a token in the chat: they go in the settings of the tool, model or MCP server.
