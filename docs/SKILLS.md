# Writing skills

A skill is a set of instructions for one kind of job: how to publish a web app,
how to file an expense report, how your office names its documents. It adds no
capability. The agent uses the tools it already holds, and the skill tells it
how to use them for that job.

```text
~/myagent/skills/my-skill/
├── SKILL.md        # front matter + instructions
└── template.html   # optional: anything the instructions refer to
```

The layout is the one Claude Code uses for its skills, so a skill written for
that drops in unchanged. Keys MyAgent does not know are ignored.

## Two layers

Skills come from two layers, like [tools](TOOLS.md), with no install step:

- `server/skills/` in the repo is shipped with the app, read-only;
- `~/myagent/skills/` (moved with `MYAGENT_SKILLS`) is yours. A folder there
  with the same name as a shipped skill replaces it.

To change a shipped skill, copy its folder into `~/myagent/skills/` and edit
the copy. Delete the copy to go back to the shipped one. There is no editor in
the UI. Folders are read at every turn, so changes need no restart.

## `SKILL.md`

The file opens with a front matter block: `key: value` lines between two
`---` lines.

```markdown
---
description: Publish a web page or a small web app that people open in a browser from a public URL.
tools: file_write, list_dir
---

# Publishing a web page or app
...
```

| Key | Required | Meaning |
|---|---|---|
| `description` | yes | the line the model reads to decide whether the skill fits the job; a folder without it is skipped, with a warning in the log |
| `tools` | no | tool ids the instructions rely on, separated by commas or spaces; the skill is offered only to agents that hold all of them. Without it, every agent sees the skill |
| `enabled` | no | `false` switches the skill off |

To switch off a shipped skill on one install, give it a folder of its own in
`~/myagent/skills/` holding only this:

```markdown
---
enabled: false
---
```

The folder name is the skill's id: lowercase letters, digits, `-` and `_`.

## How the agent gets it

Only a catalogue goes into the system prompt: one line per skill with its id,
description and the absolute path of its `SKILL.md`. The prompt tells the agent
that when a request matches, its first tool call must be `file_read` on that
path. The agent reads the rest only then. A long skill therefore costs nothing until it is
used.

An agent sees the catalogue only if it holds `file_read`, since it could not
open the files otherwise. With no matching skill, the prompt is exactly what it
was before skills existed.

## Writing one

- Write for a small model: numbered steps, short sentences, the exact tool to
  call. Say what to do when something is missing, or the model will improvise.
- `file_read` returns the first 200 lines by default. Keep `SKILL.md` well
  under that and move long material into separate files that the instructions
  name.
- Write paths in the home directory as `~/...` and tell the model to copy
  them as written: the file tools expand `~` to the home of the account the
  server runs as. A small model asked to work out a path tends to copy an
  example or the skill's own folder instead. Files of the skill itself are
  next to the `SKILL.md` path the agent just read.
- A template the model copies works better than a page of rules describing
  the result.
- Write it in English, like the rest of the prompt. The agent still answers in
  the user's language.

## Shipped skills

| Skill | What it does |
|---|---|
| `web-publishing` | writes web pages and small apps into `public_html`, see [WEB-PUBLISHING.md](WEB-PUBLISHING.md) |
