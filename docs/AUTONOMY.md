# Autonomous agents and scheduled tasks

Any agent can run unattended: give it a **task**. An agent with at least one
enabled task is **live**, and its card says so. A routine is a task with a
recurring schedule. To stop an agent, disable its tasks or the agent.

An agent can also be **autonomous**: it looks at its own situation every hour
and acts when something needs it, without being told. That is one more task,
the *self-check*, below.

## Tasks

A task is *an agent* + *what to do* + *when*. Create them on the **Tasks** page,
where *when* is a set of presets (once, every N minutes or hours, daily,
certain days of the week, a raw cron expression) with a preview of the next
runs.

Or ask the agent, if it has `manage_tasks` (bundled with **Master**):

> *"wake up in an hour and remind me to call the accountant"*
> *"every Monday at 9, prepare my week"*
> *"what is your next task?"*

A task's prompt can start a skill: `/name arguments`, as in the chat
([SKILLS.md](SKILLS.md#starting-a-skill-yourself)). The wake carries the
skill's text in place of the prompt. A task an agent scheduled cannot start a
user-only skill.

In the task form, `/` at the start of the prompt lists skills. A task
lends no tools, so the list says when a skill runs on another agent: picking
it makes that agent the task's. A prompt naming a skill the task's agent
cannot run gets a warning under the field, before it fails at its first run.

Tasks are stored in `~/myagent/config/tasks/`, one JSON file each:
configuration, not runtime state, and it belongs in your backup.

A one-shot task that has run stays in the list, disabled, as a record you
can delete. An agent imported from a package arrives with its tasks
disabled: enable them when ready.

## Autonomous: the self-check

The **Autonomous** switch, in the agent's *Autonomy* tab (written with Save), or
*Make autonomous* in the list's agent menu (at once),
gives the agent a task of its own kind, the **Self-check**, hourly by default.
Switched off, the task stays, disabled, so a schedule or prompt you changed
survives the next switch-on.

![The Autonomy tab of an agent: the Autonomous switch, the Self-check and a daily task](images/agent-tasks.png)

At every self-check the agent is shown its state, built by the server:

- the date and time;
- what is wrong with the install, only when something is: the default model
  falling back or not answering, a tool that failed three times in a row (with
  its last error), the code that went back since the previous self-check (see
  [Configuration](CONFIGURATION.md#code-on-trial)). *Settings → Diagnostics*
  shows the first two under *System status*;
- its other enabled tasks with their last outcome, the **failed** or **not
  delivered** first;
- the background jobs it started still running;
- its long-term memory, if memory is on (as in every turn).

and is asked to act: find out why a task failed and fix it or tell you, say
what you should know, schedule missing work. Most rounds have
nothing to do and end with `NOOP`; those are not in the run log, or an hourly check
would push the real tasks' runs out within two days.

The self-check is an ordinary task otherwise: listed on the Tasks page, it can
be run now, given another schedule or deleted. Its prompt is empty, and an
empty prompt means the default one, written in the code and read at every
round, so an improved default reaches every agent; the form shows it in grey;
write your own prompt to replace it. When a task and the self-check are due
together, the task runs first, so the check sees its outcome.

In a chat, an agent with `autonomy_control` switches itself: *"be autonomous"*,
*"stop"*, *"are you active?"*. The switch is also
`PUT /api/autonomy/{agent_id}/introspection` with `{"enabled": true|false}`.

## What a wake looks like

When a task comes due the agent runs a normal turn in its own session, marked
with a robot icon in the history. It reads the task and decides what to
do, including nothing: a wake ending with `NOOP` and no tool call leaves no
trace.

A wake runs one task. Tasks due together run one after another, soonest first,
each in its own turn: own outcome, reply, retries. The agent gets the whole
task text, however long.

By default a wake gets **no chat history**. A recurring task's history is
dozens of near-identical copies, and a small local model reading its own last
output reproduces it: we watched one report the same stale failure for three
wakes after the fix. Continuity comes from long-term memory; add
`memory_search` to the task text if the agent needs more.

A task that must build on its last run ("report only what is new since
yesterday") can ask for it: **Remember previous runs** (`history_runs`, 0 to 10)
in the task form. The agent then rereads that many of the task's own
previous runs, each as the request and the final reply, never the tool calls
and never another task's runs. They may fill at most a quarter of the model's
context; overflow is dropped oldest first.

## Checks: wake the agent only when there is something to do

A task that watches something (the heating, a disk, a web page) finds nothing
on most rounds, yet every round is still a whole model turn. A **check** moves
the looking into a tool. When the task is due, the scheduler runs that tool
first, with no model, and reads what it printed:

| The check prints | What happens |
|---|---|
| nothing, or `NOOP` | nothing to do: the task moves on, no turn, no token |
| a line starting with `ERROR` | the task failed: it is retried and you are notified, as for a failed wake |
| anything else | the agent is woken, with the output under the task's order |

A task with a check may leave *What it should do* empty: the output goes to
you as it is through the agent's notification target, with no model. An alarm
then arrives with the model down or busy.

Set it on the task form, under *Advanced*: one of the agent's own tools (not an
internal one such as `call_agent`) and its arguments as JSON. Or ask the agent:
`manage_tasks` takes the same `check`, as `{"tool": ..., "args": {...}}`. The
tool runs as in a turn, with its permissions, environment and sandbox. A check
does not count toward `max_wakes_per_hour`, and rounds that find nothing are not
in the run log; the wake after a finding counts as usual.

A tool written for this keeps its own rule and state: it remembers in
`MYAGENT_STATE_DIR` what it already reported and prints only what is new. The
`thermostat` add-on's `watch` action is an example
([contrib/tuya-thermostat](../contrib/tuya-thermostat/README.md)), and so is
`network_scan` with `{"new_only": true}`: it prints only hosts no earlier scan saw,
and a task with no order tells you when a new device joins
([AGENTS.md](AGENTS.md#finding-what-to-integrate)).

## Useful pieces to give an agent with tasks

- **`manage_tasks`**: schedules, reviews and cancels its own work ("check the
  backup log every morning").
- **`autonomy_control`**: switches its own self-check on and off from the
  chat, and says whether it is active.
- **`notify_user`** reaches you through the
  [connectors plugin](../connectors/README.md): a Telegram message, an email,
  a sentence from a voice satellite. Recipients are contacts addressed by
  **name**; the default is set beside the tool (Messaging tab), and an agent in
  chat can send a message too, so it is not tied to autonomy. With several
  possible bots, the agent's own come first, then the one the person last
  talked to; the agent form shows, per contact, that bot and which agent
  answers a reply. Besides the text it takes an optional
  **subject** and **attachments** (workspace files, such as a report just
  written): on email, the Subject header and real attachments; on Telegram,
  the first line and one upload per file; on a voice device it speaks the text,
  and the result names the files that could not be delivered (max 5 files,
  15 MB each). During a wake this is the ONLY way out: a picture drawn or a
  page written is saved in the workspace, shown to nobody until attached here,
  and the result says "NOT shown", not the "shown to the user" of a live chat.
- **Memory** (`memory_enabled`): so it remembers across wakes.
- **`POST /api/tasks`**: trigger one from a script or webhook. A task with no
  schedule is due immediately and runs once, a clean external poke.
- **Scheduling for others** (`schedule_others`): let one agent create tasks
  for, and start, the *other* agents it can reach. Off by default.

## Guard rails

An agent does nothing on its own until it has a task; the protections are not
optional:

| Limit | Default | What it does |
|---|---|---|
| `max_wakes_per_hour` | 12 | ceiling on wakes in a rolling hour, one per turn (a check that finds nothing is not one); tasks over it wait, nothing is lost |
| `max_consecutive_errors` | 5 | failures in a row of one task after which you are **notified** |
| `wake_timeout_s` | 600 | a stuck turn is cancelled |

A failed wake does **not** advance the schedule (the task stays due and is
retried), but the failure is recorded, so the Tasks page shows red instead of
the last success. A wake whose every `notify_user` was refused is marked
`undelivered` (yellow), not `acted`: the work was done, so it is not retried,
but nobody received it. A task's page lists its last runs (start, duration,
tool calls, outcome) and flags a run cut short by `max_tool_calls` or
`max_iterations`, since it may have skipped part. An agent with tasks and
fewer than 10 tool calls per turn gets a warning on the form: the chat default
(5) is often too few. If the working folder is unreachable (an unmounted
disk), the wake fails before the model starts and is retried like any error.

**A failing task is never abandoned.** Each failure waits longer than the last
(1 minute, then 2, 4, 8, … capped at 30), and it is tried indefinitely. The
wait belongs to the task: the agent's other tasks run on time meanwhile. Only
disabling the task or the agent stops it: most failures are transient (the
network is not up yet, Ollama not started, a remote API returns 429), and even
a permanent one (expired API key, exhausted credit) is usually fixed *outside*
MyAgent, so the task must come back on its own.

`max_consecutive_errors` is therefore about **being told**, not giving up: when
one task fails that many times in a row you get one message through the
agent's notify target, naming the agent, the task and the actual error, and one
more when it works again. The scheduler sends it, not the agent, which
cannot report a turn it could not complete. Set it to `0` never to be notified.

**What a wake changed in MyAgent is told too.** When an agent that can change
MyAgent (holding `manage_agents`, `manage_tools`, `manage_code`,
`manage_addons` or `manage_mcp`, or calling one that does) changes agents,
tools, skills, settings or code, the scheduler sends the changed files and the
[restore point](CONFIGURATION.md#restore-points) taken before; rescheduled tasks
are left out. A code change is never installed by a wake: it becomes a
proposal, and a pull request where you gave a token
([Changes to the code by an agent](CONFIGURATION.md#changes-to-the-code-by-an-agent)).

*Run now* skips a task's retry delay and the hourly limit;
`POST /api/autonomy/{id}/resume` skips the delay of every task of the agent.
`GET /api/autonomy/status` (or the agent card's badge) shows the scheduler
state: `retrying` while a failed task waits, `retry_after` when the next
attempt is due. `POST /api/autonomy/{id}/wake` forces a turn, the main way
to test an agent without waiting for a schedule.

Tasks are files, so a reboot changes nothing: what was enabled runs again.
Disabling a task or the agent takes effect in seconds.
