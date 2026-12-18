# Autonomous agents and scheduled tasks

Any agent can run unattended: give it a **task**. An agent with at least one
enabled task is **live**, and its card says so. A routine is just a task with a
recurring schedule. To stop an agent, disable its tasks, or disable the agent.

An agent can also be **autonomous**: it looks at its own situation every hour
and acts when something needs it, without being told what to do. That is one
more task, the *self-check*, behind the **Autonomous** switch (see below).

## Tasks

A task is *an agent* + *what to do* + *when*. Create them on the **Tasks** page,
where the *when* is a set of presets — once, every N minutes or hours, daily,
certain days of the week, or a raw cron expression — with a preview of the next
runs.

Or just ask the agent, if it has the `manage_tasks` tool (the bundled
**Master** ships with it):

> *"wake up in an hour and remind me to call the accountant"*
> *"every Monday at 9, prepare my week"*
> *"what is your next task?"*

A task's prompt can start a skill: `/name arguments`, as in the chat (see
[SKILLS.md](SKILLS.md#starting-a-skill-yourself)). The wake carries the
skill's text in place of the prompt. A task an agent scheduled cannot start a
skill that only the user may start.

In the task form, `/` at the start of the prompt lists the skills. A task
lends no tools, so the list says when a skill runs on another agent: picking
it makes that agent the task's. A prompt naming a skill the task's agent
cannot run gets a warning under the field, before the task fails at its first
run.

Tasks are stored in `~/myagent/config/tasks/`, one JSON file each — they are
configuration, not runtime state, because a schedule is your intent and belongs
in your backup.

A one-shot task that has run stays in the list, disabled, as a visible record
you can delete. An agent imported from a package arrives with its tasks
disabled: enable them when you are ready.

## Autonomous: the self-check

The **Autonomous** switch, in the *Scheduled tasks* section of the agent's form
(or *Make autonomous* in the agent's menu), gives the agent a task of its own
kind, the **Self-check**, hourly by default. It applies at once, with no Save.
Switched off, the task stays, disabled, so a schedule or a prompt you changed
survives the next time you switch it on.

![The Scheduled tasks section of an agent: the Autonomous switch, the Self-check and a daily task](images/agent-tasks.png)

At every self-check the agent is shown its state, built by the server:

- the date and time;
- what is wrong with the install, only when something is: the default model
  falling back to another or not answering, a tool that failed three times in
  a row (with its last error), the code that went back on its own since the
  previous self-check (see [Configuration](CONFIGURATION.md#code-on-trial)).
  *Settings → Diagnostics* shows the first two under *System status*;
- its other enabled tasks with their last outcome, the ones that **failed** or
  were **not delivered** listed first;
- the background jobs it started that are still running;
- its long-term memory, if it has memory on (as in every turn).

and is asked to act on it: find out why a task failed and fix it or tell you,
tell you what you should know, schedule work that is missing. Most rounds have
nothing to do, and end with `NOOP`; those are not added to the run log, or an
hourly check would push the real tasks' runs out of it within two days.

The self-check is an ordinary task in every other way: it is listed on the
Tasks page, it can be run now, given another schedule or deleted. Its prompt is
empty, and an empty prompt means the default one, written in the code and read
at every round, so an improved default reaches every agent; the task form shows
it in grey. Write a prompt of your own to replace it. When a task and the
self-check are due together, the task runs first, so the check sees its outcome.

In a chat, an agent with `autonomy_control` switches itself: *"be autonomous"*,
*"stop"*, *"are you active?"*. The switch is also
`PUT /api/autonomy/{agent_id}/introspection` with `{"enabled": true|false}`.

## What a wake looks like

When a task comes due the agent runs a normal turn in its own session, marked
with a robot icon in the chat history. It reads the task and decides what to do,
including nothing: a wake that ends with `NOOP` and no tool call leaves no
trace.

A wake runs one task. Tasks due at the same moment run one after the other,
soonest first, each in its own turn: its own outcome, its own reply, its own
retries. The agent is given the whole text of the task, however long.

By default a wake gets **no chat history**. A recurring task's history is
dozens of near-identical copies of itself, and a small local model reading its
own last output will happily reproduce it: we watched an agent report the same
stale failure for three wakes after the problem was fixed. Continuity comes
from long-term memory instead; add `memory_search` to the task text if the
agent needs more.

A task that must build on its last run ("report only what is new since
yesterday") can ask for it: **Remember previous runs** in the task form
(`history_runs`, 0 to 10). The agent then rereads that many of the task's own
previous runs, each as the request and the final reply, never the tool calls
and never another task's runs. They may fill at most a quarter of the model's
context; what doesn't fit is dropped oldest first.

## Checks: wake the agent only when there is something to do

A task that watches something (the heating, a disk, a web page) finds nothing
on most rounds, and every round is still a whole turn of the model. A **check**
moves the looking into a tool. When the task is due, the scheduler runs that
tool first, with no model, and reads what it printed:

| The check prints | What happens |
|---|---|
| nothing, or `NOOP` | nothing to do: the task moves on, no turn, no token |
| a line starting with `ERROR` | the task failed: it is retried and you are notified, as for a failed wake |
| anything else | the agent is woken, with the output under the task's order |

A task with a check may leave *What it should do* empty: then the output is
sent to you as it is, through the agent's notification target, and no model is
involved at all. An alarm then still arrives with the model down or busy.

Set it on the task form, under *Advanced*: one of the agent's own tools (not an
internal one such as `call_agent`) and its arguments as JSON. Or ask the agent:
`manage_tasks` takes the same `check`, as `{"tool": ..., "args": {...}}`. The
tool runs as in one of the agent's turns, with its permissions, its environment
and its sandbox. A check does not count toward `max_wakes_per_hour` and the
rounds that find nothing are not added to the run log; the wake that follows
a finding counts as usual.

A tool written for this keeps its own rule and state: it remembers in
`MYAGENT_STATE_DIR` what it has already reported, and prints only what is new.
The `thermostat` add-on's `watch` action is an example
([contrib/tuya-thermostat](../contrib/tuya-thermostat/README.md)), and so is
`network_scan` with `{"new_only": true}`: it prints only the hosts no earlier
scan of that network saw, so a task with no order tells you when a new device
joins the network ([AGENTS.md](AGENTS.md#finding-what-to-integrate)).

## Useful pieces to give an agent with tasks

- **`manage_tasks`** — it schedules, reviews and cancels its own work
  ("check the backup log every morning").
- **`autonomy_control`** — it switches its own self-check on and off from the
  chat, and says whether it is active.
- **`notify_user`** — it reaches you through the
  [connectors plugin](../connectors/README.md): a Telegram message, an email,
  or a sentence spoken by a voice satellite. Recipients are contacts addressed
  by **name**, and the default one is set beside the tool (Tools tab). The
tool is not tied to autonomy: an agent in chat can send a message too. When
  several bots could carry the message, the agent's own bots come first, then
  the one the person last talked to; the agent form shows, per contact, which
  bot that is and which agent will answer a reply. Besides
  the text it takes an optional **subject** and **attachments** (files from the
  workspace, such as a report the agent just wrote): on email they become the
  Subject header and real attachments, on Telegram the first line and one
  upload per file; a voice device speaks the text and the tool result tells the
  agent which files could not be delivered (max 5 files, 15 MB each). During a
  wake this is the ONLY way out: a picture the agent draws or a page it writes
  is saved in the workspace and shown to nobody until it is attached here, and
  the tool result says "NOT shown" rather than the "shown to the user" it says
  in a live chat.
- **Memory** (`memory_enabled`) — so it remembers what it did across wakes.
- **`POST /api/tasks`** — trigger one from a script or a webhook. A task with
  no schedule is due immediately and runs once, which makes it a clean external
  poke.
- **Scheduling for others** (`schedule_others`) — let one agent create tasks
  for, and start, the *other* agents it can reach. Off by default.

## Guard rails

An agent does nothing on its own until it has a task, and the protections are
not optional:

| Limit | Default | What it does |
|---|---|---|
| `max_wakes_per_hour` | 12 | ceiling on wakes in a rolling hour, one per turn (a check that finds nothing is not one); tasks over it wait, nothing is lost |
| `max_consecutive_errors` | 5 | failures in a row of one task after which you are **notified** |
| `wake_timeout_s` | 600 | a stuck turn is cancelled |

A failed wake does **not** advance the schedule — the task stays due and is
retried — but the failure is still recorded, so the Tasks page shows red
instead of the last success. A wake whose every `notify_user` call was refused
is marked `undelivered` (yellow) rather than `acted`: the work was done, so it
is not retried, but nobody received it. A task's page lists its last runs —
start, duration, tool calls, outcome — and flags a run cut short by
`max_tool_calls` or `max_iterations`, since such a run looks finished but may
have skipped part of the job. An agent with tasks and fewer than 10 tool calls
per turn gets a warning on its form: the chat default (5) is often too few for a
scheduled job. If the agent's working folder is unreachable (an unmounted
disk), the wake fails before the model starts and is retried like any error.

**A failing task is never abandoned.** Each failure waits longer than the last
(1 minute, then 2, 4, 8, … capped at 30) and it keeps being tried indefinitely.
The wait belongs to the task: the agent's other tasks run on time meanwhile.
Disabling the task, or the agent, is the only thing that stops it,
because that decision is yours: most failures are transient (the network isn't
up yet, Ollama isn't started, a remote API returns 429), and even a permanent
one (an expired API key, an exhausted credit balance) is usually fixed
*outside* MyAgent, so the task has to come back on its own.

`max_consecutive_errors` is therefore about **being told**, not about giving up:
when one task fails that many times in a row you get one message through the
agent's own notify target, naming the agent, the task and the actual error, and
one more when the task works again. The scheduler sends it, not the agent: an
agent that cannot complete a turn cannot report that it can't. Set it to `0` to
never be notified.

**What a wake changed in MyAgent is told too.** When an agent that can change
MyAgent (one holding `manage_agents`, `manage_tools`, `manage_code`,
`manage_addons` or `manage_mcp`, or
calling one that does) changes agents, tools, skills, settings or code during
a wake, the scheduler sends the list of changed files and the
[restore point](CONFIGURATION.md#restore-points) taken before the change.
Rescheduled tasks are left out of it. A change to the code is never installed
by a wake: it becomes a proposal, and a pull request where you gave a token
([Changes to the code by an agent](CONFIGURATION.md#changes-to-the-code-by-an-agent)).

*Run now* on a task skips its retry delay and the hourly limit;
`POST /api/autonomy/{id}/resume` skips the delay of every task of the agent.
`GET /api/autonomy/status` (or the badge on the agent card) shows the scheduler
state: `retrying` while a failed task waits, with `retry_after` saying when the
next attempt is due. `POST /api/autonomy/{id}/wake` forces a turn, the main way
to test an agent's behaviour without waiting for its schedule.

Tasks are files, so a reboot changes nothing: what was enabled runs again.
Disabling a task, or the agent, takes effect within seconds.
