# Writing skills

A skill is instructions for one kind of job: build a web page, file an expense
report, name documents your office's way. It adds no capability: the
agent uses the tools it holds, and the skill says how.

```text
~/myagent/skills/my-skill/
├── SKILL.md        # front matter + instructions
└── template.html   # optional: anything the instructions refer to
```

The layout is Claude Code's, so its skills drop in unchanged.
Unknown keys are ignored.

## Two layers

Skills come from two layers, like [tools](TOOLS.md), with no install:

- `server/skills/` ships with the app, read-only;
- `~/myagent/skills/` is yours (`MYAGENT_SKILLS` moves it; it is created at
  startup), and a folder with a shipped skill's name replaces it.

Folders are read at every turn, so changes need no restart.

## Managing them in the UI

**Tools → Skills** (`#/tools/skills`):

- **Your skills** can be edited, switched off and deleted.
- **Built-in skills** can be edited (saving makes a copy in your layer, *Reset to
  original* deletes it) and switched off, not deleted.
- *Switch off* writes `enabled: false` into the front matter (into a copy, for
  a built-in). *Switch on* removes it, and drops a copy matching the original.
- The editor changes `SKILL.md` only; other files, such as a template, are
  listed and written with the file tools or an editor.
- Above the text, *Who starts it* (the agent and you, only the agent, only
  you), *What to write after /id* and *Path after /id* set `user-invocable`,
  `disable-model-invocation`, `argument-hint` and `myagent/argument-path` in
  the front matter; the text stays what is saved.
- The badges *only the user starts it* and *only agents load it* mark skills
  not started both ways.
- A skill marked *not valid* has no `SKILL.md`, or no `description`: agents do
  not see it.

The same operations: `GET|POST /api/skills`, `GET|PUT|DELETE /api/skills/{id}`,
`PUT /api/skills/{id}/enabled`, `POST /api/skills/{id}/reset`. An agent with
file tools can also write a skill folder in `~/myagent/skills/`.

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
| `myagent/argument-path` | no | `folder`, `file` or `any`, under `metadata:`: the first argument is a path on the server, see [A skill that needs a path](#a-skill-that-needs-a-path) |

The four before the last are Claude Code's, with its defaults; quotes are
stripped.

To switch off a shipped skill on one install, give it a folder in
`~/myagent/skills/` with only this:

```markdown
---
enabled: false
---
```

The folder name is the skill's id: lowercase letters, digits, `-` and `_`.

`{docs_dir}`, when the agent reads the instructions, becomes the folder
holding this manual; the path differs in every install mode, so a skill
cannot write it out. The other placeholders are for a skill you start
yourself, below.

## How the agent gets it

Skills are offered through `activate_tools`, which an agent with lazy tools
uses to switch on a category. Its list holds the categories, then each skill's
id and description; asked for one, it returns `SKILL.md` without front matter
and the tools now ready. Nothing about skills is in the system prompt, and a
long skill costs nothing until used.

- With lazy tools, loading a skill switches on only the tools named in its `tools`
  line, not whole categories.
- An agent without lazy tools gets `activate_tools` too when offered a skill,
  listing only the skills.
- `activate_tools` is added by the server, not in the agent form's tool list.

When the skill's folder holds other files, the reply ends with the folder and
their names; the agent needs `file_read` to open them.

A skill with `disable-model-invocation: true` is not in the list.

## Pinning a skill to an agent

Loading depends on the model choosing to; a small model may not. An agent can
instead **pin** skills (agent form, Tools tab, *Pinned skills*): their text,
without front matter, is in its instructions every turn.

- Nothing has to be loaded.
- The text cannot be trimmed away in a long job, as an old tool result can.
- It costs its full size at every step. Pin only skills the agent exists for,
  and keep them short.
- A `SKILL.md` over 8 KB cannot be pinned: it is skipped rather than cut, and
  the agent list shows a *Skill problem* badge. The same badge appears when a
  pinned skill is missing or switched off, needs a tool the agent lacks, or
  has `disable-model-invocation: true` (then it is not injected either).
- A pinned skill is not offered again by `activate_tools`; the others still
  are.

Exporting an agent (*Agents → ⋯ → Export*) includes the pinned skills of your
layer. Shipped skills are not included, since every install has them; one the other
lacks is listed on import.

## Starting a skill yourself

Write `/` and the skill's id at the start of a message; whatever follows is
its arguments:

```text
/html-page a page with this week's sales
```

The agent gets the skill's text in place of your message, arguments filled in,
the tools it names switched on; no decision to load anything, which a small
model gets wrong. It works in the web chat, from a messaging channel (Telegram
commands have no `-`: write `/html_page`, the `_` reads as `-`) and as a task's
prompt.

In the web chat:

- The **+** left of the message box lists the skills you can start with the
  selected agent; typing `/` at the start of a message does too, with arrows
  and Enter (or Tab) to pick.
- The list says what picking does: the agent the chat moves to, the tools
  [lent to the chat](SECURITY.md#what-a-tool-grant-guarantees), or the tools no
  agent has; a skill with missing tools cannot be picked.
- A picked skill becomes a label above the box; what you type, or dictate, is
  its arguments, sent as `/id arguments`.
- A sent message opening with a skill shows the same label; editing keeps it,
  and the box holds only the arguments. Removing the label sends the text
  alone.

### A skill that needs a path

A skill that works on a file or a folder of the server can say so:

```markdown
---
description: Summarize the documents in a folder.
argument-hint: [folder] [what to look for]
metadata:
  myagent/argument-path: folder
---
```

Picking it in the web chat, or in a task's prompt, opens the server's files;
the path chosen goes first after the id, in quotes when it holds spaces, and
stays text you can edit. `file` takes only a file, `any` either. Cancel and
write the path by hand, or open the files again from the skill's label. In the
skill's text, `$0` is the path. From a messaging channel it is written by hand.

Other programs have no such key: it sits under `metadata`, where the
[Agent Skills](https://agentskills.io/specification) format puts them, and
there the path is typed.

**+ → File or folder on the server** writes a path in any message. Nothing is
copied, unlike an attachment: the agent works on the original. One with the
[sandbox](SECURITY.md) on reads files outside the workspace and its own folder,
and cannot change them.

### From a messaging channel, and limits

A Telegram bot's `/` menu lists, after its own commands, the skills its agent
can run from a channel: not another agent's, nor one needing a tool the agent
lacks or one that changes MyAgent, which a channel turn never gets. On Auto, a
skill is listed when the agent it would go to can run it. The menu is built at
bot start, and saving the binding restarts it: save after adding a skill or
changing the agent's tools.

- The text stays in the conversation, so your next message can build on it; it
  is paid again at every later turn, like a pinned skill, and has the same
  8 KB cap.
- A message that only looks like a command, such as `/tmp/notes.txt` or an
  id no skill has, is sent as it is.
- A skill gives the agent no tool it lacks: when it cannot run it, the turn
  ends with an error naming the missing tools and the agents that have them,
  and no model is called.
- In the web chat a skill can move the chat to another agent: the one its
  `agent` key names or, when the selected agent lacks its tools, the first
  that has them. The selector follows, and so do the next messages. On Auto
  the skill decides, with no classification; a channel's agent is fixed, and
  another agent's skill refused.
- A task an agent scheduled cannot start a skill with
  `disable-model-invocation: true`, and `manage_tasks` refuses to create one.

In the text of the skill, when you start it:

| Placeholder | Becomes |
|---|---|
| `$ARGUMENTS` | everything after the id |
| `$0`, `$1`, ... or `$ARGUMENTS[0]`, ... | one argument, counting from 0, split like a shell: `"two words"` is one. With no such argument it stays as written |
| `${CLAUDE_SKILL_DIR}` | the skill's folder |
| `\$0` | the text `$0` |

With none of them, the arguments are appended as `ARGUMENTS: ...`. These are
Claude Code's placeholders; its `` !`command` `` lines, which run a shell
before sending, are not run here: they would run in the server, outside the
agent's tools and sandbox.

## Writing one

- Write for a small model: few lines, short sentences, the exact tool to call
  and the exact path to write. Every rule you add makes the others less likely
  to be followed.
- Keep `SKILL.md` short; move long material into separate files that the
  instructions name.
- Write home paths as `~/...` and tell the model to copy them: the file tools
  expand `~` to the account's home; asked to work out a path, a small model
  copies an example.
- A template the model copies works better than a page of rules describing
  the result.
- Write it in English, like the rest of the prompt. The agent still answers in
  the user's language.

## Shipped skills

| Skill | What it does |
|---|---|
| `html-page` | builds a self-contained web page, report or dashboard; shows it in the chat with `show_file`, or writes it into `public_html` when the user wants it online, see [WEB-PUBLISHING.md](WEB-PUBLISHING.md) |
| `init` | first setup, typed as `/init` or `/init 192.168.1.0/24`: scans the network and this machine with `network_scan`, lists what MyAgent could use and asks which to set up, changing nothing in that turn. The add-ons, MCP servers, devices and the [check for new devices](AGENTS.md#finding-what-to-integrate) are then handed to MyAgent Manager with `call_agent`; model servers, shares and the satellite for a camera or a microphone are left to the user, with what to enter. Only the user starts it (`disable-model-invocation`); from the web chat the **+** lends `network_scan` to an agent that lacks it |
| `project` | opens a code project in a folder of the server, chosen from its files, and works on it by its own rules, `AGENTS.md` and `CLAUDE.md`, such as one made with Claude Code or opencode. It runs on the Coder; with no request it changes nothing and says what the project is. Those files instruct an agent that has a shell: open only projects you trust |
| `myagent-guide` | answers questions about MyAgent itself from this manual: it searches the `docs/` folder with `local_search` and reads the result with `local_read`. Offered to every agent that holds both tools. The manual is in English, so the skill tells the agent to search with English words; it also says what each file is about |
| `myagent-agents` | creating or changing an agent with `manage_agents`: partial updates, the whole `tools` list, a description that routes, a short prompt |
| `myagent-tools` | building a tool with `manage_tools`: the shape of `tool.json`, the contract of the `run` script, save then test |
| `myagent-automations` | "check X and tell me when Y": the check is a tool that prints nothing or the message, tested both ways, given to the agent that runs it, scheduled as a task with a [check](AUTONOMY.md#checks-wake-the-agent-only-when-there-is-something-to-do) and no prompt, then a test message |
| `myagent-code` | changing MyAgent's own code with `manage_code`: open, find, edit the working copy, diff, apply ([how it is guarded](CONFIGURATION.md#changes-to-the-code-by-an-agent)) |
| `myagent-integrations` | setting up what `network_scan` found: an add-on with `manage_addons` (then its tools to an agent), an MCP server with `manage_mcp` (the password entered by the user), a device in Home Automation's list, the task that watches for new devices |

The last five are the bundled MyAgent Manager's: it holds every tool they
need, so all five are offered, each loaded only when needed. An agent
holding `manage_tools` for another reason finds the same instructions.
