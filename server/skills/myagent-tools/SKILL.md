---
description: Create, change, test or delete MyAgent's tools: the scripts agents call.
tools: manage_tools
agent: myagent-manager
argument-hint: [the tool and what it does]
---

# Instructions for building a tool
A tool:
- id: the folder name, lowercase with underscores (`word_count`).
- `description`: what other models read to decide when to call it. Precise and concrete.
- `parameters`: a JSON Schema {"type": "object", "properties": {...}, "required": [...]}, with a "description" on every property. No arguments: {"type": "object", "properties": {}}.
- `script`: the whole `run` script, starting with a shebang (`#!/usr/bin/env python3`, `#!/bin/bash`, `#!/usr/bin/env node`).

The run script:
- reads the arguments as ONE JSON object on stdin (`json.load(sys.stdin)`);
- prints a short plain-text result on stdout: the calling model reads it;
- on error writes to stderr and exits non-zero;
- runs in the workspace, where relative paths land;
- keeps what it must remember between runs in the folder `$MYAGENT_STATE_DIR`;
- uses only the Python standard library: other packages are not installed.
Optional: `timeout` (seconds, default 30), `max_output` (characters, default 10000).

Workflow:
- Changing a tool: `get` it, then `save` the whole new `script`. Omitted fields keep their value.
- A new tool: `save`, then ALWAYS `test` it with realistic arguments; on failure read stdout/stderr, fix, `save` and `test` again.
- Say a tool works only after a result starting with "OK: test passed".
- Delete only when the user asked in this turn, and never `manage_tools` itself.
