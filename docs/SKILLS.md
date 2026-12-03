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
- `~/myagent/skills/` (moved with `MYAGENT_SKILLS`, created at startup) is
  yours. A folder there with the same name as a shipped skill replaces it.

Folders are read at every turn, so changes need no restart.

## Managing them in the UI

**Tools → Skills** (`#/tools/skills`) works like the tools page:

- **Your skills** can be edited, switched off and deleted.
- **Built-in skills** can be edited: saving copies the whole folder into
  `~/myagent/skills/` first and writes there, so the shipped file is never
  changed. *Reset to original* deletes the copy. They cannot be deleted, only
  switched off.
- *Switch off* writes `enabled: false` into the front matter (into a copy, for
  a built-in skill). *Switch on* removes it again, and drops a copy that is
  back to the original.
- The editor changes `SKILL.md` only. Other files of a skill, such as a
  template, are listed and are written with the file tools or an editor.
- A skill marked *not valid* has no `SKILL.md`, or no `description`: agents do
  not see it.

The same operations are available as `GET|POST /api/skills`,
`GET|PUT|DELETE /api/skills/{id}`, `PUT /api/skills/{id}/enabled` and
`POST /api/skills/{id}/reset`. An agent with file tools can also write a skill
folder in `~/myagent/skills/` directly.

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

## Pinning a skill to an agent

The catalogue relies on the model choosing to read the skill, and on a small
model that is not guaranteed. An agent can instead **pin** skills (agent form,
Tools tab, *Pinned skills*): their text, without the front matter, is then part
of its instructions at every turn, together with the folder its files are in.

- The agent does not have to read anything, so it needs no `file_read`.
- The text cannot be trimmed away in a long job, as an old tool result can.
- It costs its full size at every step of every turn. Pin only the skills an
  agent exists for, and keep them short.
- A `SKILL.md` over 8 KB cannot be pinned: it is skipped rather than cut, and
  the agent list shows a *Skill problem* badge. The same badge appears when a
  pinned skill is missing or switched off, or needs a tool the agent lacks.
- A pinned skill is not listed again in the catalogue. The other skills still
  are, for agents with `file_read`.

Exporting an agent (*Agents → ⋯ → Export*) includes the pinned skills of your
layer. Shipped skills are not included, since every install has them; one that
the other install lacks is listed when the package is imported.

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
| `html-page` | builds a self-contained HTML page, report or dashboard and shows it in the chat with `show_file` |
| `web-publishing` | writes web pages and small apps into `public_html`, see [WEB-PUBLISHING.md](WEB-PUBLISHING.md) |
