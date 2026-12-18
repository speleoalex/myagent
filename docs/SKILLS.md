# Writing skills

A skill is a set of instructions for one kind of job: how to build a web page,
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
- Above the text, *Who starts it* (the agent and you, only the agent, only
  you) and *What to write after /id* set `user-invocable`,
  `disable-model-invocation` and `argument-hint` in the front matter you are
  editing. The text stays what is saved.
- The badges *only the user starts it* and *only agents load it* mark the
  skills that are not started both ways.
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
description: Build a web page (HTML page, report, dashboard, small web app), shown in the chat or published on the web.
tools: file_write, make_dir, show_file
---

# Building a web page
...
```

| Key | Required | Meaning |
|---|---|---|
| `description` | yes | the line the model reads to decide whether the skill fits the job; a folder without it is skipped, with a warning in the log |
| `tools` | no | tool ids the instructions rely on, separated by commas or spaces; the skill is offered only to agents that hold all of them, and loading it switches them on for an agent with lazy tools. Without it, every agent sees the skill |
| `enabled` | no | `false` switches the skill off |
| `user-invocable` | no | `false`: you cannot start it with `/`, only the agent loads it. Default `true` |
| `disable-model-invocation` | no | `true`: only you start it. The agent does not see it in `activate_tools` and it cannot be pinned. Default `false` |
| `agent` | no | the agent the skill runs on when you start it, see [Starting a skill yourself](#starting-a-skill-yourself). An id that names no agent on this install is ignored |
| `argument-hint` | no | what to write after the id, shown next to it in the chat's **+** menu, e.g. `[subnet]` |

The last four keys are Claude Code's, with its defaults. A value in quotes
is read without them.

To switch off a shipped skill on one install, give it a folder of its own in
`~/myagent/skills/` holding only this:

```markdown
---
enabled: false
---
```

The folder name is the skill's id: lowercase letters, digits, `-` and `_`.

`{docs_dir}` in the instructions is replaced with the folder that holds this
manual when the agent reads them. That folder is in a different place in every
install mode, so a skill cannot write it out. The other placeholders are for a
skill you start yourself, below.

## How the agent gets it

Skills are offered through `activate_tools`, the tool an agent with lazy
tools uses to switch on a category. Its list holds the categories and, after
them, the id and description of each skill the agent is offered. Asked for a
skill, it returns the text of `SKILL.md` without the front matter and the
tools that are now ready. Nothing about skills is in the system prompt, and a
long skill costs nothing until it is used.

- With lazy tools, loading a skill switches on only the tools named in its
  `tools` line, not their whole categories: for a web page the agent gets the
  three file tools it needs instead of all ten.
- An agent without lazy tools gets `activate_tools` too when it is offered a
  skill, listing only the skills.
- `activate_tools` is added by the server and is not in the agent form's tool
  list.

There used to be a separate `use_skill` tool. Its description asked the model
to call it first, and Qwen3.5-4B loaded the web-page skill even for a Python
script.

When the skill's folder holds other files, the reply ends with the folder and
their names. The agent needs `file_read` to open them.

A skill with `disable-model-invocation: true` is not in the list.

## Pinning a skill to an agent

Loading relies on the model choosing to do it, and on a small model
that is not guaranteed. An agent can instead **pin** skills (agent form,
Tools tab, *Pinned skills*): their text, without the front matter, is then part
of its instructions at every turn.

- The agent does not have to load anything.
- The text cannot be trimmed away in a long job, as an old tool result can.
- It costs its full size at every step of every turn. Pin only the skills an
  agent exists for, and keep them short.
- A `SKILL.md` over 8 KB cannot be pinned: it is skipped rather than cut, and
  the agent list shows a *Skill problem* badge. The same badge appears when a
  pinned skill is missing or switched off, needs a tool the agent lacks, or
  has `disable-model-invocation: true` (then it is not injected either).
- A pinned skill is not offered again by `activate_tools`. The other skills
  still are.

Exporting an agent (*Agents → ⋯ → Export*) includes the pinned skills of your
layer. Shipped skills are not included, since every install has them; one that
the other install lacks is listed when the package is imported.

## Starting a skill yourself

Write `/` and the skill's id at the start of a message. Whatever follows is
its arguments:

```text
/html-page a page with this week's sales
```

The agent gets the skill's text in place of your message, with the arguments
filled in, and the tools the skill names are switched on. It does not have to
decide to load anything, which is what a small model gets wrong. This works in
the web chat, from a messaging channel (Telegram commands have no `-`: write
`/html_page`, the `_` is read as `-`) and as the prompt of a scheduled task.

In the web chat you do not have to remember the id:

- The **+** left of the message box lists the skills you can start with the
  selected agent. Typing `/` at the start of a message lists them too: arrows
  and Enter (or Tab) pick one.
- The list says what picking a skill does: the agent the chat moves to, the
  tools [lent to the chat](SECURITY.md#what-a-tool-grant-guarantees), or the tools no
  agent has. A skill with missing tools cannot be picked.
- A picked skill becomes a label above the box. What you type, or dictate,
  is its arguments, and the message is sent as `/id arguments`, as if typed.
- A sent message that opens with a skill shows it as the same label.
  Editing the message keeps the label, and the box holds only the
  arguments; removing the label sends the text alone.

A Telegram bot lists in its `/` menu, after its own commands, the skills its
agent can run from a channel: not one of another agent, nor one that needs
a tool the agent lacks or a tool that changes MyAgent, which a turn from a
channel never gets. On a bot set to Auto, a skill is listed when the agent
it would be sent to can run it. The menu is built when the bot starts, and
saving the binding restarts it: after adding a skill or changing the
agent's tools, save the binding to see the change.

- The text stays in the conversation, so your next message can build on it.
  It is paid again at every later turn, like a pinned skill, and has the same
  8 KB cap.
- A message that only looks like a command, such as `/tmp/notes.txt` or an
  id no skill has, is sent as it is.
- A skill gives the agent no tool it lacks. When the agent cannot run it, the
  turn ends with an error that names the missing tools and the agents that
  have them, and no model is called.
- In the web chat a skill can move the chat to another agent: the one its
  `agent` key names or, when the selected agent lacks its tools, the first
  agent that has them. The agent selector follows, and the next messages go
  there too. On Auto the skill decides, with no classification. A channel's
  agent is fixed: there a skill of another agent is refused.
- A task an agent scheduled cannot start a skill with
  `disable-model-invocation: true`, and `manage_tasks` refuses to create one.

In the text of the skill, when you start it:

| Placeholder | Becomes |
|---|---|
| `$ARGUMENTS` | everything after the id |
| `$0`, `$1`, ... or `$ARGUMENTS[0]`, ... | one argument, counting from 0, split like a shell: `"two words"` is one. With no such argument it stays as written |
| `${CLAUDE_SKILL_DIR}` | the skill's folder |
| `\$0` | the text `$0` |

When the text uses none of them, the arguments are added at the end as
`ARGUMENTS: ...`. These are Claude Code's placeholders. Claude Code's
`` !`command` `` lines, which run a shell before the text is sent, are not
run here: they would run in the server, outside the agent's tools and
sandbox.

## Writing one

- Write for a small model: few lines, short sentences, the exact tool to call
  and the exact path to write. Every rule you add makes the others less likely
  to be followed.
- Keep `SKILL.md` short and move long material into separate files that the
  instructions name.
- Write paths in the home directory as `~/...` and tell the model to copy
  them as written: the file tools expand `~` to the home of the account the
  server runs as. A small model asked to work out a path tends to copy an
  example instead.
- A template the model copies works better than a page of rules describing
  the result.
- Write it in English, like the rest of the prompt. The agent still answers in
  the user's language.

## Shipped skills

| Skill | What it does |
|---|---|
| `html-page` | builds a self-contained web page, report or dashboard; shows it in the chat with `show_file`, or writes it into `public_html` when the user wants it online, see [WEB-PUBLISHING.md](WEB-PUBLISHING.md) |
| `init` | first setup, typed as `/init` or `/init 192.168.1.0/24`: scans the network and this machine with `network_scan`, lists what MyAgent could use and asks which to set up, changing nothing in that turn. The add-ons, MCP servers, devices and the [check for new devices](AGENTS.md#finding-what-to-integrate) are then handed to MyAgent Manager with `call_agent`; model servers, shares and the satellite for a camera or a microphone are left to the user, with what to enter. Only the user starts it (`disable-model-invocation`); from the web chat the **+** lends `network_scan` to an agent that lacks it |
| `myagent-guide` | answers questions about MyAgent itself from this manual: it searches the `docs/` folder with `local_search` and reads the result with `local_read`. Offered to every agent that holds both tools. The manual is in English, so the skill tells the agent to search with English words; it also says what each file is about |
| `myagent-agents` | creating or changing an agent with `manage_agents`: partial updates, the whole `tools` list, a description that routes, a short prompt |
| `myagent-tools` | building a tool with `manage_tools`: the shape of `tool.json`, the contract of the `run` script, save then test |
| `myagent-automations` | "check X and tell me when Y": the check is a tool that prints nothing or the message, tested both ways, given to the agent that runs it, scheduled as a task with a [check](AUTONOMY.md#checks-wake-the-agent-only-when-there-is-something-to-do) and no prompt, then a test message |
| `myagent-code` | changing MyAgent's own code with `manage_code`: open, find, edit the working copy, diff, apply ([how it is guarded](CONFIGURATION.md#changes-to-the-code-by-an-agent)) |
| `myagent-integrations` | setting up what `network_scan` found: an add-on with `manage_addons` (then its tools to an agent), an MCP server with `manage_mcp` (the password entered by the user), a device in Home Automation's list, the task that watches for new devices |

The last five are what the bundled MyAgent Manager knows: it holds every tool
they need, so all five are offered to it, and each is loaded only when a job
needs it. An agent that holds `manage_tools` for another reason finds the same
instructions.
