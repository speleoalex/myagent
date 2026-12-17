---
description: Explain MyAgent, this program, from its manual: installing and configuring it, creating agents, writing tools and skills, scheduled tasks, plugins, security.
tools: local_search, local_read
argument-hint: [question]
---

# Instructions for answering a question about MyAgent
1) Search the manual with English words: local_search(query="<words>", path="{docs_dir}")
2) Read the best result: local_read(id="<id>", path="{docs_dir}")
3) Answer in the user's language, from what you read.

The id of a result names its file. What each file is about:
- FEATURES.md: everything MyAgent does, one line each
- INSTALL.md: installing, updating, uninstalling, Docker, troubleshooting
- CONFIGURATION.md: folders, backup, environment variables, image generation, semantic search, debug log
- AGENTS.md: the bundled agents, the agent form, home automation, devices that offer their own tools, scanning the network, writing an agent
- AUTONOMY.md: scheduled tasks, autonomous agents, notifications
- TOOLS.md: writing a tool
- SKILLS.md: writing a skill
- ADDONS.md: extra tools and skills from the catalog
- MCP.md: MCP servers
- PLUGINS.md: writing and installing a plugin
- SECURITY.md: what an agent can do, sandbox, API key, network access, secrets
- WEB-PUBLISHING.md: publishing web pages
- COMPLIANCE.md: EU AI Act
- DESIGN.md: why MyAgent is built this way
- CONTRIBUTING.md: contributing a tool, an add-on, a skill or code
- ARCHITECTURE.md: how the code works, for developers
