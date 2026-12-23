"""AutonomyService — runs the due tasks of enabled agents.

There is exactly ONE thing that makes an agent run unattended: a due Task (see
``app.models.Task`` and ``app.storage.tasks``). No separate heartbeat — a
routine is just a task with a cron expression — so "when does this agent act,
and to do what" is answerable by looking at one list.

An enabled agent with an enabled task is live (TaskStore.is_live, computed,
never stored): a single supervisor loop (5s resolution) scans the agent and
task stores fresh on every round, so a task switched on or off takes effect
within one scan, with no restart, and spawns one wake task per agent with work
due. Disabling the task stops it; disabling the agent stops all of them.

A wake is one normal executor turn against the dedicated named session
``autonomous_<agent_id>``, driven through the LiveRunManager (cancel/timeout/
attach come for free) and recorded with the same helpers as connector chats.
A wake runs ONE task: tasks due together run one after the other, each with its
own outcome, reply and retries. A reply of exactly ``NOOP`` with zero tool
calls skips session persistence entirely (a 20-min routine must not append ~70
junk turns/day), but the task still counts as run, with no ``last_reply``:
"seen, chose not to act" is a legitimate outcome. Any tool call means the turn
is persisted (actions must be auditable).

A task with a check (Task.check, ``app.engine.task_check``) runs one tool
first, with no model. Nothing found is a NOOP run, an ERROR a failed one; news
wakes the agent with it under the order, or, when the task has no prompt, goes
to the user as it is. Only the turn counts toward ``max_wakes_per_hour``.

Single-wake guarantee, three layers: the ``_wakes`` task map, the
``live.is_active`` check before ``live.start`` (which silently overwrites!),
and the drive taking ``named_sessions.lock(sid)``, the same lock
``_chat_named`` uses, so a user chatting in the autonomous session and a wake
can never interleave.

Rescheduling belongs to TaskStore.advance and happens only after a successful
run: a failed task is RETRIED, with a growing delay (see ``RETRY_BACKOFF_BASE``)
and bounded by ``max_wakes_per_hour``. The wait is the task's own, so one task
that keeps failing delays no other. There is no terminal failure state:
disabling the task (or the agent) is the only stop, because that one is the
user's. One wake at a time per agent is also why a slow local-model turn
can never build up a backlog of overlapping runs. The agent's runtime state
(last wake and its outcome, wake history) is persisted to
``<autonomy>/<agent_id>/state.json``, so a restart causes no wake storm.

``max_consecutive_errors`` says when to TELL THE USER, not when to give up: at
that many failures in a row of one task the service sends one notice through
the agent's own notify target, and one more when the task works again.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from app import config, restore_points, skills
from app.engine import health, prompts, task_check
from app.engine.executor import AgentExecutor
from app.engine.jobs import reply_address
from app.engine.memory_compactor import cancel_compaction, schedule_compaction
from app.engine.turn.history import newest_turns
from app.engine.turn.limits import NOTIFY_USER
from app.models import INTROSPECTION, Agent, AutonomousConfig, ChatMessage, TaskCheck
from app.storage.sessions import (memory_context, now_iso, read_json,
                                  recent_tools, record_turn, steps_from,
                                  write_json)
from app.tools.task_tools import task_line

log = logging.getLogger(__name__)

# Supervisor loop resolution: an enable/disable/interval change or a rate-limit
# window opening is noticed within this many seconds (a queued event kicks the
# loop immediately instead).
SCAN_INTERVAL = 5.0
# Conversation cap for autonomous sessions of agents WITHOUT memory: recurring
# wakes would otherwise grow the compact history without bound. Agents with
# memory_enabled get real continuity from the compactor instead.
NO_MEMORY_CONV_CAP = 40

# A failed wake waits longer each time, and NEVER stops being retried. The old
# behaviour — auto-pause after max_consecutive_errors, cleared only by a human
# (POST /resume or re-saving the agent) — got the design backwards twice:
#
#  * Most failures are transient (network not up at boot, Ollama not started,
#    a remote 429/5xx), which is exactly what an unattended agent must ride out.
#    The connectors side already holds this line: BaseConnector.start() retries
#    transport errors with the poll loop's own backoff.
#  * Even a "permanent" failure gets fixed OUTSIDE MyAgent. Observed: master
#    auto-paused on "credit balance is too low" and stayed dark for ~20 hours;
#    the cause was fixed by switching the default model, and the agent only came
#    back because an unrelated re-save happened to touch its mtime.
#
# The old code also had no floor BETWEEN consecutive attempts — max_wakes_per_hour
# is a rolling COUNT — so five identical failures burned the whole error budget
# in 1.4 seconds (measured) before anyone could see them.
RETRY_BACKOFF_BASE = 60.0      # after the first failure
RETRY_BACKOFF_MAX = 1800.0     # ceiling: keep trying twice an hour, forever

_NOOP_RE = re.compile(r"^\s*noop[.!]?\s*$", re.IGNORECASE)

# What the service says when it needs the user. Plain sentences, no emoji: this
# can be spoken by a voice satellite, and Raspberry Pi OS has no emoji font.
_ALERT_TEXT = (
    "Scheduler notice for agent '{name}': the task \"{task}\" failed {n} times "
    "in a row. Last error: {reason}. Retrying every {mins} minutes: nothing is "
    "lost, the task stays due. Fix the cause, or disable the task if that is "
    "what you want."
)
_RECOVERED_TEXT = (
    "Scheduler notice for agent '{name}': the task \"{task}\" is working again "
    "(after {n} failures in a row)."
)


class FolderMissing(RuntimeError):
    """A wake refused before the model runs: an expected state (a disk that is
    down), so it is logged as one line, not as a crash with a traceback."""


def _retry_delay(errors: int) -> float:
    """Seconds to wait before retrying, after *errors* consecutive failures."""
    if errors <= 0:
        return 0.0
    return min(RETRY_BACKOFF_BASE * 2 ** (errors - 1), RETRY_BACKOFF_MAX)


def _iso_in(seconds: float) -> str:
    """A timestamp *seconds* from now, in ``now_iso``'s exact shape.

    ``timespec="seconds"`` is not cosmetic here: a task's ``retry_at`` is
    compared against ``now_iso()`` LEXICOGRAPHICALLY (TaskStore.due), so a
    different precision would silently order wrong.
    """
    return (config.now_local() + timedelta(seconds=seconds)).isoformat(timespec="seconds")

# How many past wakes each agent keeps in its run log (<autonomy>/<id>/runs.json).
# A month of a daily task, or a few days of a frequent one: enough to tell
# "fails sometimes" from "failed once", small enough to rewrite every wake.
RUN_LOG_MAX = 50

# What an unattended turn changed (_report_changes). The tasks are left out:
# the scheduler itself rewrites them at every wake, and scheduling is not a
# change to MyAgent (manage_tasks takes no restore point).
SCHEDULER_WRITES = "config/tasks/"
CHANGES_SHOWN = 8

# Naming convention of the dedicated per-agent autonomous session. Owned here;
# other layers (the sessions router) must use these helpers, never the literal.
AUTONOMOUS_PREFIX = "autonomous_"


def session_id_for(agent_id: str) -> str:
    return f"{AUTONOMOUS_PREFIX}{agent_id}"


def _short(text: str, limit: int = 200) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _delivery_error(tool_events: list[dict]) -> str:
    """The last notify_user error, when the turn called it and NO call got through.

    A wake is "acted" as soon as it calls a tool, so a task whose notification
    was refused looked like a success: on the Orin, 2026-11, the master's daily
    tasks lost every message for days (two bots, the recipient ambiguous) while the Tasks page showed them green, and the refusal
    lived only in the model's own reply. One failed attempt followed by one that
    worked is a delivery, so it takes ALL of them failing."""
    calls = [e for e in tool_events if e.get("tool") == NOTIFY_USER]
    previews = [(e.get("result_preview") or "").strip() for e in calls]
    if not previews or not all(p.startswith("ERROR") for p in previews):
        return ""
    return previews[-1]


def _when(task: dict) -> str:
    """How a task's schedule reads in the prompt: the cron expression is what
    the model can act on (it may be asked to change it), the clock time alone
    is not."""
    if task.get("cron"):
        return f"recurring, cron {task['cron']}"
    return "one-off" + (f", due {(task.get('next_at') or '')[11:16]}"
                        if task.get("next_at") else "")


# The tools the wake prompt names by name below. They are handed to the executor
# as `preload_tools` so their schemas are in the payload from the first
# iteration even when the agent runs with Agent.lazy_tools: a prompt that says
# "use the notify_user tool" while notify_user is only a catalogue entry makes
# the turn hinge on one guess, and there is no user here to notice the wrong one
# and repeat the question. Kept beside the prompt that names them — a name added
# there and not here silently goes back to being a guess.
WAKE_PROMPT_TOOLS = ("notify_user", "manage_tasks", "call_agent")

#: Share of the context window the previous runs may fill, whatever the task
#: asks for: the rest belongs to this run's own tool results.
TASK_HISTORY_SHARE = 0.25


def task_prompt(task: dict) -> str:
    """What a task asks: its own text, or for a self-check left empty the
    default, read now so that improving it reaches every agent."""
    text = (task.get("prompt") or "").strip()
    if not text and task.get("kind") == INTROSPECTION:
        return prompts.INTROSPECTION
    return text


def task_label(task: dict) -> str:
    """A task named in a notice: what it asks, or the check of one that asks
    nothing (its output goes to the user as it is)."""
    text = task_prompt(task)
    if not text and task.get("check"):
        text = task_check.describe(TaskCheck(**task["check"]))
    return _short(text, 80)


def task_history(session: dict, task: dict | None, budget_tokens: int,
                 estimate) -> list[ChatMessage]:
    """The previous runs the task asked to see (Task.history_runs), as
    request/reply pairs, oldest first.

    Only the task's OWN runs: every wake marks its user entry with the id it
    served, so a morning greeting never shows up in a job search. A run from
    before that marking is matched by the task's text, which the wake prompt
    quotes. Interrupted runs don't count: their reply is a fragment. Newest
    first into ``budget_tokens``; the newest is cut rather than dropped, so a
    task that asked for history always gets some.
    """
    wanted = (task or {}).get("history_runs", 0)
    if not wanted:
        return []
    runs, current = [], None
    for m in session.get("messages", []):
        if m.get("role") == "user":
            current = None
            if m.get("autonomous"):
                ids = m.get("task_ids")
                # By text only with a text to match: "" is in every prompt.
                if (task["id"] in ids if ids is not None
                        else task["prompt"] and task["prompt"] in (m.get("text") or "")):
                    current = {"ts": m.get("ts", ""), "reply": ""}
                    runs.append(current)
        elif m.get("role") == "assistant" and current is not None:
            current["reply"] = m.get("text") or ""
    runs = [r for r in runs if r["reply"].strip() and prompts.INTERRUPTED not in r["reply"]]

    pairs: list[dict] = []
    for r in runs[-wanted:]:
        pairs += [{"role": "user", "content": f"[Earlier run, {r['ts']}] {task_prompt(task)}"},
                  {"role": "assistant", "content": r["reply"]}]
    return [ChatMessage(**m) for m in newest_turns(pairs, budget_tokens, estimate)]


def build_wake_prompt(agent: Agent, task: dict | None,
                      granted_tools: set[str] | None = None,
                      next_task: dict | None = None, state: str = "",
                      found: str = "", invoked: skills.Invocation | None = None) -> str:
    """The user message of a wake. A self-check (Task.kind introspection)
    gets its own frame: what it asks, then ``state``, and NOOP as the normal
    answer, because it is a look around and not an order. ``found`` is what
    the task's check printed, the reason this wake happens at all.
    ``invoked``: the skill the task's prompt invokes (``/id``), whose text is
    quoted in place of the prompt."""
    # Group wildcards (<category>/*) in agent.tools hide the concrete ids, so
    # the caller passes the expanded set; fall back to the raw list when not.
    granted = granted_tools if granted_tools is not None else set(agent.tools)
    asked = invoked.text if invoked else task_prompt(task) if task else ""
    check = asked if task and task.get("kind") == INTROSPECTION else ""
    if check:
        task = None   # none of a due task's lines below: nothing is due
    lines = [
        f"[AUTONOMOUS WAKE — {now_iso()}]",
        "You are running unattended; no user is reading this reply.",
    ]
    if check:
        lines.append("\nSelf-check, no task is due:\n" + check)
        if state:
            lines.append("\n" + state)
    # The due task is phrased as an order, not as a bulletin. Measured failure
    # (when a wake listed several, standing instructions first): the model ran
    # the imperative, specific routine, ignored a scheduled reminder holding a
    # message for the user, and replied NOOP, after which the event was
    # archived as handled and was gone. One task per wake removes the choice;
    # the phrasing is what stopped the deferring, so keep it.
    if task:
        # The whole text: it is the order of this turn, and a cut one is
        # carried out by half.
        lines.append(f"\nTask due now, carry it out in THIS wake:\n[{_when(task)}] {asked}")
        if found:
            # Data under the order, the whole of it: it is what the task acts on.
            lines.append(f"Output of its check ({task_check.describe(TaskCheck(**task['check']))}):\n"
                         f"{found}")
        # "Last chance" is literally true (a successful turn advances the task
        # to its next occurrence) and it is what stops the model from deferring.
        # The tool is named only when the agent holds it: this text is what
        # WAKE_PROMPT_TOOLS preloads against, and naming a tool that will not
        # be in the payload is the failure that list exists to prevent.
        deliver = ("send it with notify_user now"
                   if "notify_user" in granted else "deal with it now")
        lines.append(
            "It was scheduled earlier, usually by you on the user's behalf. "
            f"If it carries or asks for something the user should see, {deliver}: "
            "once this wake ends the task moves on and you "
            "will not be shown it again.")
        if "manage_tasks" in granted:
            # Observed: given "handle it now", the model re-queued the very task
            # it was handed (three wakes for one proverb): scheduling is an
            # available action and "later" is the cheapest plan. It is due; the
            # only correct time is now.
            lines.append("Do NOT schedule a new task for it: "
                         "it is due now, so carry it out in this wake.")
        # Measured, 2026-09-17, Qwen3-VL-4B on the Orin: a RECURRING task whose
        # own history says "Task completed: Sent a heart image" makes the model
        # report the delivery again without producing anything: it reads its
        # predecessor's success as this run's. Reproduced 0/3 without this line
        # and 3/3 with it, and removing the misleading history line instead was
        # NOT enough (0/3): the model has to be told that making the thing is
        # part of the job, not just sending it.
        lines.append("Whatever it asks you to produce, produce it in THIS "
                     "wake with your own tools: an earlier run of the same "
                     "recurring task does not count, and its output is gone.")
        lines.append("(After a failure, the task may be presented again.)")
    elif not check:
        lines.append("\nNo task is due — this is a manual wake.")
    if next_task:
        lines.append(f"\nNext scheduled: {next_task.get('next_at') or '?'} — "
                     f"{task_label(next_task)}")
    if "notify_user" in granted:
        lines.append("\nTo contact the user, use the notify_user tool "
                     "(it takes a subject and file attachments as separate "
                     "parameters). Your reply text is only logged.")
    if "manage_tasks" in granted:
        line = ("You can schedule future work for yourself, and review or "
                "cancel what is already scheduled, with the manage_tasks tool.")
        # Kept in step with the injected agent_id parameter (executor
        # _with_scheduling_targets): unannounced, a model that holds the grant
        # does not reach for it during a wake, where there is no user to suggest it.
        if getattr(agent, "schedule_others", False):
            line += " Pass its agent_id to schedule work for another agent."
        lines.append(line)
    if "call_agent" in granted:
        # Load-bearing, not a courtesy: a router-style agent typically holds no
        # tool that can observe anything (master has none), so delegation is its
        # ONLY way to learn a fact. And its system prompt is written for
        # interactive use ("the user's current request", "ask the user for
        # clarification"), which describes nothing that exists during a
        # wake. Without this line the model reliably skips call_agent and
        # invents the answer instead, while happily using the two tools named
        # above. Keep it symmetrical with them.
        lines.append("To find something out, delegate with call_agent to one of "
                     "the agents listed in your system prompt: there is no user "
                     "to ask, so gather the facts yourself before reporting. "
                     "Never state anything you have not verified this way.")
    if task:
        # NOT the bare "reply NOOP" line here: offered as the closing option, it
        # reads as permission to skip the task above. Asking for a summary also
        # makes the task's recorded `last_reply` say what happened to it.
        lines.append("When the task is handled, close with one short line "
                     "saying what you did (logged, not sent). Reply exactly NOOP "
                     "only if there was genuinely nothing to do.")
    elif check != prompts.INTROSPECTION:   # the default ends with it already
        lines.append("If there is nothing to do, reply exactly: NOOP")
    return "\n".join(lines)


def introspection_state(tasks, agent_id: str, check_id: str,
                        install_problems: list[str] = ()) -> str:
    """The state a self-check looks at: the clock, what is wrong with the
    install (``install_problems``, engine.health.problem_lines), the agent's other
    enabled tasks, the failing and undelivered first, and the background jobs
    it started that are still running. Memory is not here: the executor adds
    it to every turn of an agent that has it."""
    rows = [t for t in tasks.list_all(agent_id)
            if t["id"] != check_id and t.get("enabled", True)]
    problems = [t for t in rows
                if t.get("errors") or t.get("last_result") == "undelivered"]
    lines = [f"State now ({config.now_local().strftime('%A %d %B %Y %H:%M')}):"]
    if install_problems:
        lines += ["Problems:", *install_problems]
    if problems:
        lines += ["Tasks with a problem:"] + [task_line(t) for t in problems]
    others = [t for t in rows if t not in problems]
    if others:
        lines += ["Tasks:" if not problems else "Other tasks:"] + [task_line(t) for t in others]
    if not rows:
        lines.append("Tasks: none besides this self-check.")
    jobs = [j for j in tasks.jobs() if (j.get("job") or {}).get("caller_id") == agent_id]
    if jobs:
        lines.append("Background jobs you started, still running:")
        lines += [f"- {j['id']} | "
                  + (f"tool '{j['job']['tool']}'" if j["job"].get("tool")
                     else f"agent '{j.get('agent_id', '')}'")
                  + f" | {_short(j.get('prompt') or '', 120)}" for j in jobs]
    return "\n".join(lines)


def migrate_live_switch(agents, tasks) -> None:
    """Retire the stored ``live`` switch: being live is now having an enabled
    task (TaskStore.is_live). The tasks of an agent that was switched off are
    disabled, or they would start running on the upgrade (on the Orin the
    master had been switched off on purpose with two daily tasks enabled).
    Runs at every start; an agent file without the key is already done."""
    for data in agents.list_all():
        if "live" not in data or not data.get("id"):
            continue
        if not data["live"]:
            for t in tasks.list_all(data["id"]):
                if t.get("enabled", True):
                    t["enabled"], t["next_at"] = False, ""
                    tasks.store.save(t["id"], t)
                    log.info("task %s of '%s' disabled: the agent was not live",
                             t["id"], data["id"])
        data.pop("live")
        agents.save(data["id"], data)


class AutonomyService:
    def __init__(self, stores, tool_registry, named_sessions,
                 live, tasks, base_dir: Path):
        self.stores = stores
        self.tool_registry = tool_registry
        # Rotation/archival of the autonomous sessions is the named store's own
        # policy (save_rotating), so no web SessionStore handle is needed here.
        self.named = named_sessions
        self.live = live
        self.tasks = tasks
        self.base = Path(base_dir)
        self._loop_task: asyncio.Task | None = None
        self._wakes: dict[str, asyncio.Task] = {}
        self._kick = asyncio.Event()
        self._states: dict[str, dict] = {}  # agent_id -> persisted state (cached)
        # agent_id -> {"started", "task_id"} of the wake running now. Kept apart
        # from _wakes (a bare asyncio.Task) because the Tasks page asks per TASK:
        # "is this one running?" needs the id the wake was handed.
        self._running: dict[str, dict] = {}
        # How the SERVICE speaks to the user, set in main.py with a closure over
        # app.state — the connectors plugin that delivers registers itself later,
        # exactly like ToolRegistry.notify_targets. None = no channel installed.
        self.send_notification = None
        # The background jobs (app.engine.jobs.JobRunner), set in main.py. They
        # ride this loop: one scan, one kick, whatever made the task list move.
        self.jobs = None
        # Whether the server is shutting down (uvicorn's should_exit), set in
        # main.py. Between the signal and the lifespan's shutdown uvicorn waits
        # for open connections: a turn started then is cut a moment later, and
        # a job report cut that way showed twice in its chat after the restart.
        self.stopping = lambda: False
        tasks.on_change = self.notify

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self.jobs is not None:
            self.jobs.recover()
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._loop())
            log.info("Autonomy scheduler started")

    async def aclose(self) -> None:
        if self._loop_task is not None:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except (asyncio.CancelledError, Exception):
                pass
            self._loop_task = None
        if self.jobs is not None:
            await self.jobs.aclose()
        # Stop in-flight wakes (their drives persist the partial turn).
        for agent_id, task in list(self._wakes.items()):
            if not task.done():
                await self.live.stop(session_id_for(agent_id))
        pending = [t for t in self._wakes.values() if not t.done()]
        if pending:
            await asyncio.wait(pending, timeout=10)
        self._wakes.clear()

    def notify(self, agent_id: str) -> None:
        """A task changed: wake the supervisor loop immediately."""
        self._kick.set()

    # ------------------------------------------------------------ state file
    def _state_path(self, agent_id: str) -> Path:
        return self.base / agent_id / "state.json"

    def _state(self, agent_id: str) -> dict:
        st = self._states.get(agent_id)
        if st is None:
            st = read_json(self._state_path(agent_id)) or {}
            self._states[agent_id] = st
        return st

    def _save_state(self, agent_id: str, st: dict) -> None:
        self._states[agent_id] = st
        path = self._state_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, st)

    # ------------------------------------------------------------- main loop
    async def _loop(self) -> None:
        while True:
            try:
                self._tick()
            except Exception:
                log.exception("autonomy scan failed")
            try:
                await asyncio.wait_for(self._kick.wait(), timeout=SCAN_INTERVAL)
            except asyncio.TimeoutError:
                pass
            self._kick.clear()

    def _wakes_last_hour(self, st: dict) -> list[str]:
        floor = (config.now_local() - timedelta(hours=1)).isoformat(timespec="seconds")
        return [t for t in st.get("wake_history", []) if t >= floor]

    def _tick(self) -> None:
        if self.stopping():
            return      # what is due stays due, and starts after the restart
        now = now_iso()
        if self.jobs is not None:
            self.jobs.tick()
        for data in self.stores.agents.list_all():
            if not data.get("enabled", True):
                continue
            try:
                agent = Agent(**data)
            except Exception:
                continue
            aid = agent.id
            running = self._wakes.get(aid)
            if running is not None and not running.done():
                continue  # one wake at a time (layer 1)
            cfg = agent.autonomous or AutonomousConfig()
            if not self.tasks.due(aid, now):
                continue  # nothing due, or only tasks waiting to be retried
            if self.live.is_active(session_id_for(aid)):
                continue  # someone is using the session: next scan
            if len(self._wakes_last_hour(self._state(aid))) >= cfg.max_wakes_per_hour:
                continue  # rate-limited: tasks wait, nothing is lost
            self._wakes[aid] = asyncio.create_task(self._wake(agent, cfg))

    # ------------------------------------------------------------- one wake
    async def _wake(self, agent: Agent, cfg: AutonomousConfig,
                    manual: bool = False, task_id: str = "") -> None:
        """One turn for one task: the soonest due, or ``task_id`` when the
        user asked for that one. A manual wake also takes a task still waiting
        to be retried, and with nothing due it is a turn all the same."""
        aid = agent.id
        try:
            # Layer 2: live.start would silently overwrite an active run.
            if self.live.is_active(session_id_for(aid)):
                return
            task = next((t for t in self.tasks.due(aid, retrying=manual)
                         if not task_id or t["id"] == task_id), None)
            # None: gone or changed since the scan (or the click) that saw it.
            if task or (manual and not task_id):
                await self._run(agent, cfg, task, manual)
        finally:
            self._wakes.pop(aid, None)
            self._kick.set()  # re-evaluate immediately (more due tasks?)

    async def _run(self, agent: Agent, cfg: AutonomousConfig,
                   task: dict | None, manual: bool) -> None:
        aid = agent.id
        sid = session_id_for(aid)
        started = now_iso()
        st = self._state(aid)
        st["last_wake"] = started
        self._save_state(aid, st)
        result = {"reply": "", "tool_calls": 0, "error": None, "delivery_error": ""}
        timed_out = False
        stopped = False
        try:
            due_ids = {task["id"]} if task else set()
            self._running[aid] = {"started": started,
                                  "task_id": task["id"] if task else ""}
            # What comes AFTER this wake, so the agent can answer "what's next?"
            # without a tool call. Not a task that is due too: it gets a wake
            # of its own right after this one, and named here it is done twice.
            # Never the self-check: it is not something the user waits for.
            upcoming = next((t for t in self.tasks.list_all(aid)
                             if t.get("enabled", True)
                             and t.get("kind") != INTROSPECTION
                             and (t.get("next_at") or "") > started), None)
            # Before the model is involved: with its folder gone the agent
            # would improvise around failing tools and the wake would look
            # fine. A failure instead, so it is retried with backoff and, after
            # max_consecutive_errors, reported: a mount that comes back fixes
            # it by itself.
            if agent.folder and await agent.folder.missing():
                raise FolderMissing(f"the agent's folder is not reachable: {agent.folder.path}")
            found = ""
            if task and task.get("check"):
                found = await self._check(agent, task, result)
                if not found:
                    return      # settled with no model; recorded in finally
            # Only a turn counts toward max_wakes_per_hour: a check is a tool
            # run, and counting a 5-minute one would use up the hour by itself.
            st["wake_history"] = self._wakes_last_hour(st) + [started]
            self._save_state(aid, st)
            executor = await AgentExecutor.create_for_agent(
                aid, self.tool_registry, self.stores)
            granted = set(self.tool_registry.expand_tool_ids(agent.tools))
            # Nothing renders this turn, the same statement the wake prompt
            # opens with, told where the TOOL results are phrased: a file the
            # agent produces is saved in the workspace and seen by nobody
            # until notify_user carries it. Manual wakes included: they run
            # this identical prompt, which already says so.
            executor.unattended = True
            executor.due_task_ids = due_ids
            # A job launched by this wake reports in this session, as a wake.
            executor.reply_to = reply_address("named", sid)
            executor.preload_tools = {t for t in WAKE_PROMPT_TOOLS
                                      if t in granted}
            state = ""
            if task and task.get("kind") == INTROSPECTION:
                state = introspection_state(
                    self.tasks, aid, task["id"], await health.problem_lines(
                        self.stores.models, self.tool_registry, task.get("last_run") or ""))
            # A task an agent scheduled may not start what only the user may
            # (manage_tasks refuses it too, but a user's task can be edited).
            invoked = skills.invocation(task_prompt(task), from_user=task.get(
                "source") != "agent") if task else None
            prompt = build_wake_prompt(agent, task, granted, next_task=upcoming,
                                       state=state, found=found, invoked=invoked)
            drive = self._make_autonomous_drive(agent, executor, sid, prompt,
                                                result, task, invoked)
            run = self.live.start(sid, drive, agent_id=aid,
                                  kind="task" if task else "wake")
            try:
                await asyncio.wait_for(asyncio.shield(run.task), cfg.wake_timeout_s)
            except asyncio.TimeoutError:
                timed_out = True
                await self.live.stop(sid)  # drive persists the partial turn
                try:
                    await run.task
                except (asyncio.CancelledError, Exception):
                    pass
            stopped = run.stopped and not timed_out
            await self._report_changes(agent, executor)
        except FolderMissing as e:
            log.warning("wake of '%s' not started: %s", aid, e)
            result["error"] = str(e)
        except Exception as e:
            log.exception("wake of '%s' failed", aid)
            result["error"] = str(e) or type(e).__name__
        finally:
            self._running.pop(aid, None)
            self._finish_wake(agent, cfg, task, result, timed_out,
                              stopped, manual)

    async def _check(self, agent: Agent, task: dict, result: dict) -> str:
        """Run the task's check. Returns its output when the agent must be
        woken with it; otherwise settles the run in ``result`` and returns "".

        Nothing or NOOP is a NOOP run, an ERROR a failed one (retried and
        announced like a failed wake), and news without a prompt is sent to
        the user as it is: decided here, by the output, never by a model."""
        found = await task_check.run(TaskCheck(**task["check"]), agent,
                                     self.tool_registry, self.stores)
        if not found or _NOOP_RE.match(found):
            result["reply"] = "NOOP"
        elif found.startswith("ERROR"):
            result["error"] = found
        elif task_prompt(task):
            return found
        else:
            result["reply"] = found
            result["delivery_error"] = await self._send(agent, found)
        return ""

    def _finish_wake(self, agent: Agent, cfg: AutonomousConfig,
                     task: dict | None, result: dict,
                     timed_out: bool, stopped: bool, manual: bool) -> None:
        aid = agent.id
        st = self._state(aid)
        # How many failures in a row before the user is told. 0 is storable and
        # means "never tell me", and silences the recovery notice too.
        threshold = cfg.max_consecutive_errors
        streak = (task or {}).get("errors", 0)   # as the wake found it
        label = task_label(task) if task else ""
        if timed_out or result["error"] is not None:
            reason = "wake timed out" if timed_out else result["error"]
            st["last_result"] = "timeout" if timed_out else "error"
            st["last_error"] = reason
            if task:
                # The task keeps its next_at, so it stays due and is retried,
                # but it DOES record the attempt, or the Tasks page would keep
                # showing the last success while nothing is getting done.
                delay = _retry_delay(streak + 1)
                self.tasks.advance(task["id"], st["last_result"],
                                   _short(reason or "", 120), retry_at=_iso_in(delay))
                log.warning("task %s of '%s' failed (%d in a row), retrying in %ds: %s",
                            task["id"], aid, streak + 1, int(delay),
                            _short(reason or "", 120))
                # Exactly AT the threshold, so the notice is sent once and not
                # on every later retry: a channel that repeats the same alert
                # every 30 minutes is a channel the user mutes.
                if threshold > 0 and streak + 1 == threshold:
                    self._announce(agent, _ALERT_TEXT.format(
                        name=agent.name, task=label, n=threshold,
                        reason=_short(reason or "", 160),
                        mins=max(1, int(_retry_delay(threshold + 1) // 60))))
        elif stopped:
            st["last_result"] = "stopped"  # user intervention: not an error
        else:
            noop = result["tool_calls"] == 0 and _NOOP_RE.match(result["reply"] or "")
            # A refused notification is NOT a failed wake: the task still moves
            # on and no retry is scheduled. Retrying would redo work that did
            # happen (a 3-minute search, a report already written), and the
            # scheduler's own alert would travel the same refused channel. What
            # it needs is a human fixing the target, so it is shown instead:
            # its own outcome, and the tool's error first in last_reply (that
            # text names the cause, the model's reply usually does not).
            undelivered = "" if noop else result.get("delivery_error", "")
            outcome = "noop" if noop else "undelivered" if undelivered else "acted"
            st["last_result"] = outcome
            st.pop("last_error", None)
            if task:
                reply = ""
                if not noop:
                    tools = f" [tools: {result['tool_calls']}]" if result["tool_calls"] else ""
                    reply = _short(result["reply"]) + tools
                    if undelivered:
                        reply = f"{NOTIFY_USER}: {_short(undelivered, 160)} | {reply}"
                # Only now does the task move on: run-once-on-success.
                self.tasks.advance(task["id"], outcome, reply)
                # Only if the user was told it was broken. Silence after an
                # alert reads as "still broken", and the whole point of
                # alerting is that nobody is watching the badge.
                if threshold > 0 and streak >= threshold:
                    self._announce(agent, _RECOVERED_TEXT.format(
                        name=agent.name, task=label, n=streak))
        self._save_state(aid, st)
        # A self-check or a check that found nothing is most of their rounds:
        # logged, an hourly NOOP would push the real tasks' runs out of the
        # RUN_LOG_MAX entries within two days.
        if not (task and (task.get("kind") == INTROSPECTION or task.get("check"))
                and st["last_result"] == "noop" and not manual):
            self._log_run(aid, st, task, result, timed_out, manual)
        log.info("wake of '%s' finished: %s%s", aid, st.get("last_result", ""),
                 " (manual)" if manual else "")

    # -------------------------------------------------------------- run log
    def _runs_path(self, agent_id: str) -> Path:
        return self.base / agent_id / "runs.json"

    def _log_run(self, agent_id: str, st: dict, task: dict | None,
                 result: dict, timed_out: bool, manual: bool) -> None:
        """Append this wake to the agent's run log, newest first.

        A task keeps only its LAST outcome, which cannot say whether a recurring
        job is reliable: "acted" today hides that it timed out three days in a
        row last week. Duration, tool count and the limit that cut it short are
        what tell a healthy run from one that ran out of road. Best-effort: the
        log is for a human, and failing to write it must not fail the wake."""
        started = st.get("last_wake", "")
        finished = now_iso()
        try:
            duration = (datetime.fromisoformat(finished)
                        - datetime.fromisoformat(started)).total_seconds()
        except ValueError:
            duration = 0
        entry = {
            "started": started,
            "duration_s": int(duration),
            "result": st.get("last_result", ""),
            # A list: the runs of when a wake served several tasks are still
            # in the log, and runs() reads both.
            "task_ids": [task["id"]] if task else [],
            "tool_calls": result.get("tool_calls", 0),
            "budget_hit": result.get("budget_hit", ""),
            "manual": manual,
            "reply": _short(result.get("reply") or "", 300),
            "error": ("wake timed out" if timed_out else result.get("error") or
                      result.get("delivery_error") or ""),
        }
        try:
            runs = read_json(self._runs_path(agent_id)) or []
            write_json(self._runs_path(agent_id), ([entry] + runs)[:RUN_LOG_MAX])
        except Exception as e:
            log.warning("could not write the run log of '%s': %s", agent_id, e)

    def runs(self, agent_id: str, task_id: str = "") -> list[dict]:
        """The agent's past wakes, newest first; only the ones that served
        *task_id* when given."""
        runs = read_json(self._runs_path(agent_id)) or []
        return [r for r in runs if not task_id or task_id in r.get("task_ids", [])]

    def forget_runs(self, agent_id: str, started: list[str]) -> int:
        """Drop from the run log the wakes that began at these times; returns
        how many went. Synchronous like _log_run, so the two never interleave."""
        runs = read_json(self._runs_path(agent_id)) or []
        kept = [r for r in runs if r.get("started") not in started]
        if len(kept) != len(runs):
            write_json(self._runs_path(agent_id), kept)
        return len(runs) - len(kept)

    def running_since(self, agent_id: str, task_id: str) -> str:
        """When the wake running *task_id* started, "" when it is not running."""
        run = self._running.get(agent_id)
        return run["started"] if run and task_id == run["task_id"] else ""

    def _announce(self, agent: Agent, text: str) -> None:
        """Tell the user out-of-band about the SCHEDULER's own state.

        An agent whose wakes keep failing is precisely the one that cannot
        report it: it never gets to run, so ``notify_user`` is never called.
        The old auto-pause only wrote a log line, and the agent went dark for
        ~20 hours with nobody told — found by noticing a badge.

        Fire-and-forget: this runs inside _finish_wake's bookkeeping, and a
        notice that could not be delivered must not turn into a second failure.
        """
        if self.send_notification is None:
            return          # no connectors plugin: the log line is all there is

        async def deliver() -> None:
            failed = await self._send(agent, text)
            if failed:
                log.warning("could not announce state of '%s': %s", agent.id, failed)

        asyncio.create_task(deliver())

    async def _report_changes(self, agent: Agent, executor) -> None:
        """What this unattended turn, or an agent it called, changed in
        MyAgent (agents, tools, skills, settings, code), told to the user
        with the point to go back to: said by the server, not left to the
        model. Only a turn that took a restore point can have changed any."""
        point = executor.restore_point
        if point is None:
            return
        changed = [name for name in await asyncio.to_thread(restore_points.changed_since, point)
                   if not name.startswith(SCHEDULER_WRITES)]
        if not changed:
            return
        shown = ", ".join(changed[:CHANGES_SHOWN])
        if len(changed) > CHANGES_SHOWN:
            shown += f" and {len(changed) - CHANGES_SHOWN} more"
        self._announce(agent, f"While running unattended, {agent.name} changed MyAgent: "
                              f"{shown}. To undo it: Settings → Restore points, point "
                              f"{point['id']}.")

    async def _send(self, agent: Agent, text: str) -> str:
        """Send ``text`` to the agent's notify target: "" once delivered,
        otherwise why not, as an ERROR line."""
        if self.send_notification is None:
            return "ERROR: no channel is installed to reach the user"
        try:
            result = await self.send_notification(agent, text)
        except Exception as e:
            return f"ERROR: {e}"
        return result if isinstance(result, str) and result.startswith("ERROR") else ""

    def _make_autonomous_drive(self, agent: Agent, executor, sid: str,
                               prompt: str, result: dict, task: dict | None,
                               invoked: skills.Invocation | None = None):
        """Mirror of routers.chat._make_drive on the named-session store,
        plus the NOOP contract. The session is loaded INSIDE named.lock(sid)
        (layer 3), so a user turn in the same session can't interleave.
        Recording goes through the same storage helpers as channel chats, so
        the autonomous session stays byte-compatible with them."""
        # Marks the run, so task_history can tell whose past it is.
        task_ids = [task["id"]] if task else []

        async def drive(run):
            async with self.named.lock(sid):
                session = await asyncio.to_thread(self.named.get, sid, agent.id)
                session.setdefault("channel", sid)
                session["source"] = "autonomous"
                session["agent_id"] = agent.id
                if not session.get("title"):
                    session["title"] = f"{agent.name} (live)"
                # No conversation and no findings blocks: a recurring task is
                # self-similar, and its own past fed back verbatim made models
                # repeat stale answers (a forecast four days old, re-sent every
                # morning). What a task asks to see is its own previous runs,
                # request and reply only (Task.history_runs).
                provider = executor.provider
                fit = (await provider.context_state([], None))["fit"]
                prior = task_history(
                    session, task, int(fit * TASK_HISTORY_SHARE),
                    lambda text: int(provider._estimate_tokens(text) * provider.token_ratio()))
                tool_events: list[dict] = []
                reply_text = ""
                reasoning_text = ""
                recorded = False
                try:
                    cancel_compaction(sid)  # do not race this wake for the model
                    async for event in executor.run_stream(
                            prompt, prior, None, memory_context(session),
                            recent_tools=recent_tools(session), invoked=invoked):
                        et = event.get("type")
                        if et == "tool_result":
                            tool_events.append(event.get("data", {}))
                        elif et == "token":
                            reply_text += event.get("data", "")
                        elif et == "reasoning":
                            reasoning_text += event.get("data", "")
                        elif et == "clear_tokens":
                            reply_text = ""
                        elif et == "error":
                            result["error"] = str(event.get("data", "")) or "error"
                        elif et == "done":
                            data = event.get("data", {})
                            reply = data.get("reply") or reply_text
                            result["reply"] = reply
                            result["tool_calls"] = len(tool_events)
                            result["delivery_error"] = _delivery_error(tool_events)
                            result["budget_hit"] = executor.budget_hit
                            noop = not tool_events and _NOOP_RE.match(reply or "")
                            if not noop:
                                session["messages"].append({
                                    "role": "user", "text": prompt,
                                    "autonomous": True, "agent_id": agent.id,
                                    "task_ids": task_ids, "ts": now_iso(),
                                })
                                steps = steps_from(data.get("trace"), tool_events)
                                conv = data.get("conversation")
                                record_turn(session, steps, reply, conv,
                                            data.get("reasoning") or reasoning_text,
                                            data.get("context"))
                                if not agent.memory_enabled:
                                    session["conversation"] = \
                                        session.get("conversation", [])[-NO_MEMORY_CONV_CAP:]
                                await asyncio.shield(asyncio.to_thread(
                                    self.named.save_rotating, sid, session))
                            recorded = True
                        run.emit(event)
                except asyncio.CancelledError:
                    # Stop/timeout mid-generation: keep the partial turn, and
                    # the count of what it did (the run log showed a wake that
                    # ran 16 searches for ten minutes as "0 tools").
                    result["tool_calls"] = len(tool_events)
                    if not recorded:
                        session["messages"].append({
                            "role": "user", "text": prompt, "autonomous": True,
                            "agent_id": agent.id, "task_ids": task_ids, "ts": now_iso(),
                        })
                        partial = (f"{reply_text}\n\n{prompts.INTERRUPTED}" if reply_text
                                   else prompts.INTERRUPTED)
                        record_turn(session, steps_from(None, tool_events),
                                    partial, None, reasoning_text)
                        self.named.save_rotating(sid, session)
                    raise
            if result["tool_calls"] and agent.memory_enabled:
                schedule_compaction(executor, sid, named=self.named)
        return drive

    # ------------------------------------------------------------ public API
    async def wake_now(self, agent_id: str, task_id: str = "") -> bool:
        """Manual trigger (UI/tests): runs ``task_id``, or the soonest due
        task, now, bypassing the rate limit and the wait after a failure: an
        explicit user action. With nothing due it is still a real turn (the
        prompt says so), which is what makes it a usable smoke test. Returns
        False when the agent is unknown or disabled, or when a wake is already
        running."""
        data = self.stores.agents.get(agent_id)
        if data is None or not data.get("enabled", True):
            return False
        try:
            agent = Agent(**data)
        except Exception:
            return False
        task = self._wakes.get(agent_id)
        if (task is not None and not task.done()) or \
                self.live.is_active(session_id_for(agent_id)):
            return False
        cfg = agent.autonomous or AutonomousConfig()
        self._wakes[agent_id] = asyncio.create_task(
            self._wake(agent, cfg, manual=True, task_id=task_id))
        return True

    async def stop(self, agent_id: str) -> bool:
        return await self.live.stop(session_id_for(agent_id))

    async def resume(self, agent_id: str) -> None:
        """Retry now: lift the wait a failure left on the agent's tasks."""
        self.tasks.retry_now(agent_id)

    def drop_agent(self, agent_id: str) -> None:
        """Forget a deleted agent: cached runtime state, its on-disk directory
        (state.json) and its tasks — nothing would ever run them again. This
        module owns that layout: callers (the delete endpoint) must not reach
        into it themselves."""
        self._states.pop(agent_id, None)
        self._wakes.pop(agent_id, None)
        agent_dir = self.base / agent_id
        if agent_dir.is_dir():
            shutil.rmtree(agent_dir, ignore_errors=True)
        self.tasks.delete_for_agent(agent_id)

    def status(self) -> dict:
        """Per-agent runtime status for the UI/API."""
        out = {}
        now = now_iso()
        for data in self.stores.agents.list_all():
            aid = data.get("id")
            live_flag = self.tasks.is_live(data)
            st = self._state(aid)
            if not live_flag and not st:
                continue  # never-autonomous agent: keep the payload small
            try:
                cfg = AutonomousConfig(**(data.get("autonomous") or {}))
            except Exception:
                cfg = AutonomousConfig()
            task = self._wakes.get(aid)
            running = task is not None and not task.done()
            agent_tasks = self.tasks.list_all(aid)
            failing = [t for t in agent_tasks
                       if t.get("enabled", True) and t.get("errors", 0)]
            # The soonest retry among the failing tasks, "" once it is due.
            retry_after = min((t["retry_at"] for t in failing
                               if (t.get("retry_at") or "") > now), default="")
            if not live_flag:
                state = "disabled"
            elif running:
                state = "running"
            elif len(self._wakes_last_hour(st)) >= cfg.max_wakes_per_hour:
                state = "rate_limited"
            elif retry_after:
                state = "retrying"   # failing, but still trying: not stopped
            elif failing:
                state = "error"
            else:
                state = "idle"
            out[aid] = {
                "state": state,
                "live": live_flag,
                "last_wake": st.get("last_wake", ""),
                "last_result": st.get("last_result", ""),
                "last_error": st.get("last_error", ""),
                # Not a stored field any more: the next wake IS the soonest
                # scheduled task, so there is nothing to keep in sync.
                "next_wake": next((t["next_at"] for t in agent_tasks
                                   if t.get("enabled", True) and t.get("next_at")), ""),
                # The longest failure streak among the agent's tasks.
                "consecutive_errors": max((t["errors"] for t in failing), default=0),
                # When the next failed task is tried again. Needed separately
                # from next_wake: a failed task keeps its next_at, so next_wake
                # sits in the PAST while this is what actually gates.
                "retry_after": retry_after,
                "wakes_last_hour": len(self._wakes_last_hour(st)),
                "tasks": len(agent_tasks),
                "due_tasks": sum(1 for t in agent_tasks if t.get("enabled", True)
                                 and t.get("next_at") and t["next_at"] <= now),
                "session_id": session_id_for(aid),
            }
        return out
