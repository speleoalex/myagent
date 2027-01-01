---
description: Open a code project in a folder of this computer and work on it by its own rules (AGENTS.md, CLAUDE.md), such as one made with Claude Code or opencode.
tools: list_dir, file_search, file_read, file_edit, file_append, file_write, shell_exec
agent: coder
argument-hint: [project folder] [what to do]
metadata:
  myagent/argument-path: folder
---

The project folder comes first in ARGUMENTS, then what the user asks. With no folder, ask for it and stop.

1. Call list_dir on the project folder.
2. Read its rules with file_read: AGENTS.md, and CLAUDE.md. Read both when both are there, and any file they include with a line such as `@AGENTS.md`. With neither, read README.md.
3. Follow those rules for all the work in this project, in the next messages too. Before working in a subfolder that has its own AGENTS.md or CLAUDE.md, read that one.
4. Work in the project folder, not in the workspace: give the file tools full paths, and start every shell_exec command with `cd "<project folder>" && `.
5. Do what the user asks. When they ask nothing, change nothing: say in a few lines what the project is, how it is run and tested, and ask what to do.
6. After every change, before you answer, do each thing the rules ask for after a change, one by one: run their checks, update the files they name. To add a line to a changelog use file_append: what is there stays. Say a check passed only if you ran it in this turn.
7. In each later message, read the rules files again before changing anything.
8. Commit, push or publish only when the user asks.
9. Answer in the language of the user's request.
