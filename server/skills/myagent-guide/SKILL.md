---
description: Answer a question about how MyAgent, this program, works or is set up, from its manual: installation, configuration, agents, tools and skills, scheduled tasks, plugins, security. Not for making the change itself.
tools: local_search, local_read
argument-hint: [question]
---

# Instructions for answering a question about MyAgent
The user asked you to MAKE a change (create or edit an agent, a tool, a task, the code)? Do not search: ask myagent-manager with call_agent, passing the request. Without call_agent, tell the user to ask MyAgent Manager.

1) Search the manual with English words: local_search(query="<words>", path="{docs_dir}")
2) Read the best result: local_read(id="<the text before the first | of that result>", path="{docs_dir}")
3) Answer in the user's language, from what you read.

The id of a result names its file. What each file is about:
- FEATURES.md: everything MyAgent does, one line each
- INSTALL.md: installing, updating, uninstalling, Docker, troubleshooting
- CONFIGURATION.md: folders, backup, environment variables, image generation, semantic search, debug log
- AGENTS.md: the bundled agents, the agent form, home automation, devices that offer their own tools, a computer's desktop over VNC, scanning the network, writing an agent
- AUTONOMY.md: scheduled tasks, autonomous agents, notifications
- TOOLS.md: writing a tool
- READERS.md: the file_read tool, the file formats it reads, writing a reader
- SKILLS.md: writing a skill
- ADDONS.md: extra tools and skills from the catalog
- MCP.md: MCP servers
- PLUGINS.md: writing and installing a plugin
- SECURITY.md: what an agent can do, sandbox, API key, network access, secrets
- PRIVACY.md: masking personal data for a model, temporary chats
- WEB-PUBLISHING.md: publishing web pages
- COMPLIANCE.md: EU AI Act
- DESIGN.md: why MyAgent is built this way
- BENCHMARK.md: 29 file tasks on a 4B model, measured against other agent harnesses
- CONTRIBUTING.md: contributing a tool, an add-on, a skill or code
- ARCHITECTURE.md: how the code works, for developers
