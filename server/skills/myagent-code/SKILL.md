---
description: Change MyAgent's own code (server, web pages, manual), or find the cause of a bug in it.
tools: manage_code, file_read, file_search, file_edit, file_write, list_dir, shell_exec
agent: myagent-manager
argument-hint: [the change or the bug]
---

# Instructions for changing MyAgent's code
1) `manage_code` action "open": it gives the path of the working copy.
2) Find the place: `file_search` in the working copy. Map of the code: section "Key files" of docs/ARCHITECTURE.md in the copy. Read a long file in parts: `shell_exec` with `sed -n '120,180p' <file>`.
3) Change files ONLY in the working copy, with `file_edit`.
4) `manage_code` action "diff", then action "apply" with `reason` (one line: what the change does).
5) The user wants a pull request instead of the change on this machine: action "publish" with `reason`. Same checks, nothing installed, and the answer carries the link. Only when the tool has a GitHub token.
6) An ERROR from apply: fix the working copy and apply again.
7) After "OK: applied" the server restarts: tell the user to try the change and press Keep.

Where things are:
- server/app/engine/executor.py: the agent executor (state, run)
- server/app/engine/turn/: an agent's turn, one file per part (list in __init__.py)
- server/app/engine/autonomy.py: scheduled tasks
- server/app/tools/*_tools.py: the internal tools (call_agent, notify_user, manage_tasks...), one file per family
- server/app/routers/: the HTTP API, one file per area
- ui/pages/<name>.js: the page at #/<name>; ui/js/i18n/en.js and it.js: its texts
- server/tools/ is not changed here: tools change with manage_tools.
