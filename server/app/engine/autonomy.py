"""AutonomyService — runs the due tasks of live agents.

There is exactly ONE thing that makes an agent run unattended: a due Task (see
``app.models.Task`` and ``app.storage.tasks``). No separate heartbeat — a
routine is just a task with a cron expression — so "when does this agent act,
and to do what" is answerable by looking at one list.

An agent with ``live: true`` (and ``enabled``) is autonomous: a single
supervisor loop (5s resolution) scans the agent store fresh on every round —
so toggling ``live`` from the UI takes effect within one scan, with no restart
(``live: false`` IS the kill switch) — and spawns one wake task per agent with
work due. Because ``live`` is persisted in the agent's JSON, a started agent
restarts by itself after a service or machine reboot.

A wake is one normal executor turn against the dedicated named session
``autonomous_<agent_id>``, driven through the LiveRunManager (cancel/timeout/
attach come for free) and recorded with the same helpers as connector chats.
The wake prompt lists the due tasks; a reply of exactly ``NOOP`` with zero tool
calls skips session persistence entirely (a 20-min routine must not append ~70
junk turns/day), but the tasks still count as run, with no ``last_reply`` —
"seen, chose not to act" is a legitimate outcome. Any tool call means the turn
is persisted (actions must be auditable).

Single-wake guarantee, three layers: the ``_wakes`` task map, the
``live.is_active`` check before ``live.start`` (which silently overwrites!),
and the drive taking ``named_sessions.lock(sid)`` — the same lock
``_chat_named`` uses, so a user chatting in the autonomous session and a wake
can never interleave.

Rescheduling belongs to TaskStore.advance and happens only after a successful
wake: a failed run is RETRIED, with a growing delay (see ``RETRY_BACKOFF_BASE``)
and bounded by ``max_wakes_per_hour``. There is no terminal failure state —
``live: false`` is the only stop, because that one is the user's. Several tasks
due at the same moment share ONE wake (and one rate-limit slot), which is also
why a slow local-model turn can never build up a backlog of overlapping runs.
Per-agent runtime state (last wake, error streak, retry_after, wake history) is
persisted to ``<autonomy>/<agent_id>/state.json``, so a restart causes no wake
storm.

``max_consecutive_errors`` says when to TELL THE USER, not when to give up: at
that many failures in a row the service sends one notice through the agent's own
notify target, and one more when wakes start working again.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from app import config
from app.engine import prompts
from app.engine.executor import NOTIFY_USER, AgentExecutor, newest_turns
from app.engine.jobs import reply_address
from app.engine.memory_compactor import cancel_compaction, schedule_compaction
from app.models import Agent, AutonomousConfig, ChatMessage
from app.storage.sessions import (memory_context, now_iso, read_json,
                                  recent_tools, record_turn, steps_from,
                                  write_json)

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
    "Scheduler notice for agent '{name}': {n} scheduled runs failed in a row. "
    "Last error: {reason}. Retrying every {mins} minutes — nothing is lost, the "
    "tasks stay due. Fix the cause, or switch the agent off if that is what you "
    "want."
)
_RECOVERED_TEXT = (
    "Scheduler notice for agent '{name}': scheduled runs are working again "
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

    ``timespec="seconds"`` is not cosmetic here: ``retry_after`` is compared
    against ``now_iso()`` LEXICOGRAPHICALLY (see _tick), so a different
    precision would silently order wrong.
    """
    return (config.now_local() + timedelta(seconds=seconds)).isoformat(timespec="seconds")

# How many past wakes each agent keeps in its run log (<autonomy>/<id>/runs.json).
# A month of a daily task, or a few days of a frequent one: enough to tell
# "fails sometimes" from "failed once", small enough to rewrite every wake.
RUN_LOG_MAX = 50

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

#: Share of the context window the previous runs may fill, whatever the tasks
#: ask for: the rest belongs to this run's own tool results.
TASK_HISTORY_SHARE = 0.25


def task_history(session: dict, tasks: list[dict], budget_tokens: int,
                 estimate) -> list[ChatMessage]:
    """The previous runs the due tasks asked to see (Task.history_runs), as
    request/reply pairs, oldest first.

    Only each task's OWN runs: every wake marks its user entry with the ids it
    served, so a morning greeting never shows up in a job search. A run from
    before that marking is matched by the task's text, which the wake prompt
    quotes. Interrupted runs don't count: their reply is a fragment. Newest
    first into ``budget_tokens``; the newest is cut rather than dropped, so a
    task that asked for history always gets some.
    """
    wanted = {t["id"]: t for t in tasks if t.get("history_runs", 0) > 0}
    if not wanted:
        return []
    runs, current = [], None
    for m in session.get("messages", []):
        if m.get("role") == "user":
            current = None
            if m.get("autonomous"):
                ids = m.get("task_ids")
                text = m.get("text") or ""
                served = [t for tid, t in wanted.items()
                          if (tid in ids if ids is not None else t["prompt"] in text)]
                if served:
                    current = {"ts": m.get("ts", ""), "tasks": served, "reply": ""}
                    runs.append(current)
        elif m.get("role") == "assistant" and current is not None:
            current["reply"] = m.get("text") or ""
    runs = [r for r in runs if r["reply"].strip() and prompts.INTERRUPTED not in r["reply"]]

    # Per task, its last N; a run serving two tasks is taken once.
    keep = set()
    for tid, task in wanted.items():
        own = [i for i, r in enumerate(runs) if any(t["id"] == tid for t in r["tasks"])]
        keep.update(own[-task["history_runs"]:])

    pairs: list[dict] = []
    for i in sorted(keep):
        r = runs[i]
        pairs += [{"role": "user", "content": f"[Earlier run, {r['ts']}] "
                   + " / ".join(t["prompt"] for t in r["tasks"])},
                  {"role": "assistant", "content": r["reply"]}]
    return [ChatMessage(**m) for m in newest_turns(pairs, budget_tokens, estimate)]


def build_wake_prompt(agent: Agent, tasks: list[dict],
                      granted_tools: set[str] | None = None,
                      next_task: dict | None = None) -> str:
    # Group wildcards (<category>/*) in agent.tools hide the concrete ids, so
    # the caller passes the expanded set; fall back to the raw list when not.
    granted = granted_tools if granted_tools is not None else set(agent.tools)
    lines = [
        f"[AUTONOMOUS WAKE — {now_iso()}]",
        "You are running unattended; no user is reading this reply.",
    ]
    # The due tasks are phrased as orders, not as a bulletin. Measured failure
    # (when standing instructions were a separate concept, listed first): the
    # model ran the imperative, specific routine, ignored a scheduled reminder
    # holding a message for the user, and replied NOOP — after which the event
    # was archived as handled and was gone. Everything is one list now, but the
    # phrasing is what stopped that, so keep it.
    if tasks:
        lines.append(f"\nTasks due now ({len(tasks)}) — handle every one "
                     "of them in THIS wake:")
        for i, t in enumerate(tasks, 1):
            lines.append(f"{i}. [{_when(t)}] {_short(t.get('prompt') or '', 300)}")
        # "Last chance" is literally true (a successful turn advances the task
        # to its next occurrence) and it is what stops the model from deferring.
        # The tool is named only when the agent holds it: this text is what
        # WAKE_PROMPT_TOOLS preloads against, and naming a tool that will not
        # be in the payload is the failure that list exists to prevent.
        deliver = ("send it with notify_user now"
                   if "notify_user" in granted else "deal with it now")
        lines.append(
            "Each one was scheduled earlier, usually by you on the user's behalf. "
            f"If a task carries or asks for something the user should see, {deliver}: "
            "once this wake ends the task moves on and you "
            "will not be shown it again.")
        if "manage_tasks" in granted:
            # Observed: given "handle it now", the model re-queued the very task
            # it was handed (three wakes for one proverb) — scheduling is an
            # available action and "later" is the cheapest plan. It is due; the
            # only correct time is now.
            lines.append("Do NOT schedule a new task for anything listed above: "
                         "it is due now, so carry it out in this wake.")
        # Measured, 2026-09-17, Qwen3-VL-4B on the Orin: a RECURRING task whose
        # own history says "Task completed: Sent a heart image" makes the model
        # report the delivery again without producing anything — it reads its
        # predecessor's success as this run's. Reproduced 0/3 without this line
        # and 3/3 with it, and removing the misleading history line instead was
        # NOT enough (0/3): the model has to be told that making the thing is
        # part of the job, not just sending it.
        lines.append("Whatever a task asks you to produce, produce it in THIS "
                     "wake with your own tools: an earlier run of the same "
                     "recurring task does not count, and its output is gone.")
        lines.append("(After a failure, a task may be presented again.)")
    else:
        lines.append("\nNo task is due — this is a manual wake.")
    if next_task:
        lines.append(f"\nNext scheduled: {next_task.get('next_at') or '?'} — "
                     f"{_short(next_task.get('prompt') or '', 120)}")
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
            line += (" Pass its agent_id to schedule work for another agent, and "
                     "autonomy_control's agent_id to start one.")
        lines.append(line)
    if "call_agent" in granted:
        # Load-bearing, not a courtesy: a router-style agent typically holds no
        # tool that can observe anything (master has none), so delegation is its
        # ONLY way to learn a fact. And its system prompt is written for
        # interactive use — "the user's current request", "ask the user for
        # clarification" — which describes nothing that exists during a
        # wake. Without this line the model reliably skips call_agent and
        # invents the answer instead, while happily using the two tools named
        # above. Keep it symmetrical with them.
        lines.append("To find something out, delegate with call_agent to one of "
                     "the agents listed in your system prompt: there is no user "
                     "to ask, so gather the facts yourself before reporting. "
                     "Never state anything you have not verified this way.")
    if tasks:
        # NOT the bare "reply NOOP" line here: offered as the closing option, it
        # reads as permission to skip the tasks above. Asking for a summary also
        # makes the task's recorded `last_reply` say what happened to them.
        lines.append("When every task above is handled, close with one short line "
                     "saying what you did (logged, not sent). Reply exactly NOOP "
                     "only if there was genuinely nothing to do for any of them.")
    else:
        lines.append("If there is nothing to do, reply exactly: NOOP")
    return "\n".join(lines)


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
        # agent_id -> {"started", "task_ids"} of the wake running now. Kept apart
        # from _wakes (a bare asyncio.Task) because the Tasks page asks per TASK:
        # "is this one running?" needs the ids the wake was handed.
        self._running: dict[str, dict] = {}
        # How the SERVICE speaks to the user, set in main.py with a closure over
        # app.state — the connectors plugin that delivers registers itself later,
        # exactly like ToolRegistry.notify_targets. None = no channel installed.
        self.send_notification = None
        # The background jobs (app.engine.jobs.JobRunner), set in main.py. They
        # ride this loop: one scan, one kick, whatever made the task list move.
        self.jobs = None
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
            # Legacy: the terminal auto-pause that RETRY_BACKOFF_* replaced.
            # Dropped on read, and the error streak with it — nothing clears
            # that flag any more, so an upgrade would otherwise leave an agent
            # stopped forever, and the streak would start the backoff at its
            # ceiling and skip the notification.
            if st.pop("paused", None) is not None:
                st.pop("paused_agent_mtime", None)
                st.pop("retry_after", None)
                st["consecutive_errors"] = 0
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
        now = now_iso()
        if self.jobs is not None:
            self.jobs.tick()
        for data in self.stores.agents.list_all():
            if not (data.get("enabled", True) and data.get("live")):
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
            st = self._state(aid)
            retry_after = st.get("retry_after") or ""
            if retry_after and now < retry_after:
                continue  # error backoff still running; the tasks stay due
            if not self.tasks.due(aid, now):
                continue
            if len(self._wakes_last_hour(st)) >= cfg.max_wakes_per_hour:
                continue  # rate-limited: tasks wait, nothing is lost
            self._wakes[aid] = asyncio.create_task(self._wake(agent, cfg))

    # ------------------------------------------------------------- one wake
    async def _wake(self, agent: Agent, cfg: AutonomousConfig,
                    manual: bool = False) -> None:
        aid = agent.id
        sid = session_id_for(aid)
        started = now_iso()
        st = self._state(aid)
        st["last_wake"] = started
        st["wake_history"] = self._wakes_last_hour(st) + [started]
        self._save_state(aid, st)
        result = {"reply": "", "tool_calls": 0, "error": None, "delivery_error": ""}
        timed_out = False
        stopped = False
        wake_tasks: list[dict] = []
        try:
            # Layer 2: live.start would silently overwrite an active run.
            if self.live.is_active(sid):
                return
            wake_tasks = self.tasks.due(aid, started)
            due_ids = {t["id"] for t in wake_tasks}
            self._running[aid] = {"started": started, "task_ids": sorted(due_ids)}
            # What comes AFTER this wake, so the agent can answer "what's next?"
            # without a tool call. Skipping the ones running right now: they are
            # in the list above and will have moved on by the time it matters.
            upcoming = next((t for t in self.tasks.list_all(aid)
                             if t.get("enabled", True) and t.get("next_at")
                             and t["id"] not in due_ids), None)
            # Before the model is involved: with its folder gone the agent
            # would improvise around failing tools and the wake would look
            # fine. A failure instead, so it is retried with backoff and, after
            # max_consecutive_errors, reported — a mount that comes back fixes
            # it by itself.
            if agent.folder and await agent.folder.missing():
                raise FolderMissing(f"the agent's folder is not reachable: {agent.folder.path}")
            executor = await AgentExecutor.create_for_agent(
                aid, self.tool_registry, self.stores)
            granted = set(self.tool_registry.expand_tool_ids(agent.tools))
            # Nothing renders this turn — the same statement the wake prompt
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
            prompt = build_wake_prompt(
                agent, wake_tasks, granted, next_task=upcoming)
            drive = self._make_autonomous_drive(agent, executor, sid, prompt,
                                                result, wake_tasks)
            run = self.live.start(sid, drive, agent_id=aid,
                                  kind="task" if due_ids else "wake")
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
        except FolderMissing as e:
            log.warning("wake of '%s' not started: %s", aid, e)
            result["error"] = str(e)
        except Exception as e:
            log.exception("wake of '%s' failed", aid)
            result["error"] = str(e) or type(e).__name__
        finally:
            self._running.pop(aid, None)
            self._finish_wake(agent, cfg, wake_tasks, result, timed_out,
                              stopped, manual)
            self._wakes.pop(aid, None)
            self._kick.set()  # re-evaluate immediately (more due agents?)

    def _finish_wake(self, agent: Agent, cfg: AutonomousConfig,
                     wake_tasks: list[dict], result: dict,
                     timed_out: bool, stopped: bool, manual: bool) -> None:
        aid = agent.id
        st = self._state(aid)
        # How many failures in a row before the user is told. 0 is storable and
        # means "never tell me" — it must silence the recovery notice too, or a
        # `>= 0` test would fire one after every successful wake.
        threshold = cfg.max_consecutive_errors
        failed = timed_out or result["error"] is not None
        if failed:
            # The tasks keep their next_at, so they stay due and are retried —
            # but they DO record the attempt, or the Tasks page would keep
            # showing the last success while nothing is getting done.
            reason = "wake timed out" if timed_out else result["error"]
            for t in wake_tasks:
                self.tasks.advance(t["id"], "timeout" if timed_out else "error",
                                   _short(reason or "", 120), reschedule=False,
                                   wake_tasks=len(wake_tasks))
            errors = st.get("consecutive_errors", 0) + 1
            st["consecutive_errors"] = errors
            st["last_result"] = "timeout" if timed_out else "error"
            st["last_error"] = reason
            delay = _retry_delay(errors)
            st["retry_after"] = _iso_in(delay)
            log.warning("agent '%s' wake failed (%d in a row), retrying in %ds: %s",
                        aid, errors, int(delay), _short(reason or "", 120))
            # Exactly AT the threshold, so the notice is sent once and not on
            # every later retry: a channel that repeats the same alert every
            # 30 minutes is a channel the user mutes.
            if threshold > 0 and errors == threshold:
                self._announce(agent, _ALERT_TEXT.format(
                    name=agent.name, n=errors, reason=_short(reason or "", 160),
                    mins=max(1, int(_retry_delay(errors + 1) // 60))))
        elif stopped:
            st["last_result"] = "stopped"  # user intervention: not an error
        else:
            noop = result["tool_calls"] == 0 and _NOOP_RE.match(result["reply"] or "")
            # A refused notification is NOT a failed wake: the tasks still move
            # on and no retry is scheduled. Retrying would redo work that did
            # happen (a 3-minute search, a report already written), and the
            # scheduler's own alert would travel the same refused channel. What
            # it needs is a human fixing the target, so it is shown instead:
            # its own outcome, and the tool's error first in last_reply — that
            # text names the cause, the model's reply usually does not.
            undelivered = "" if noop else result.get("delivery_error", "")
            outcome = "noop" if noop else "undelivered" if undelivered else "acted"
            reply = ""
            if not noop:
                tools = f" [tools: {result['tool_calls']}]" if result["tool_calls"] else ""
                reply = _short(result["reply"]) + tools
                if undelivered:
                    reply = f"{NOTIFY_USER}: {_short(undelivered, 160)} | {reply}"
            # Only now do the tasks move on: same run-once-on-success contract
            # the event queue had. All tasks of one wake share one outcome.
            for t in wake_tasks:
                self.tasks.advance(t["id"], outcome, reply,
                                   wake_tasks=len(wake_tasks))
            recovered = st.get("consecutive_errors", 0)
            st["consecutive_errors"] = 0
            st["last_result"] = outcome
            st.pop("last_error", None)
            st.pop("retry_after", None)
            # Only if the user was told it was broken. Silence after an alert
            # reads as "still broken", and the whole point of alerting is that
            # nobody is watching the badge.
            if threshold > 0 and recovered >= threshold:
                self._announce(agent, _RECOVERED_TEXT.format(
                    name=agent.name, n=recovered))
        self._save_state(aid, st)
        # A wake that served no task and was not asked for by hand did nothing
        # worth a row (the session was busy and it stood down).
        if wake_tasks or manual:
            self._log_run(aid, st, wake_tasks, result, timed_out, manual)
        log.info("wake of '%s' finished: %s%s", aid, st["last_result"],
                 " (manual)" if manual else "")

    # -------------------------------------------------------------- run log
    def _runs_path(self, agent_id: str) -> Path:
        return self.base / agent_id / "runs.json"

    def _log_run(self, agent_id: str, st: dict, wake_tasks: list[dict],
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
            "task_ids": [t["id"] for t in wake_tasks],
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

    def running_since(self, agent_id: str, task_id: str) -> str:
        """When the wake running *task_id* started, "" when it is not running."""
        run = self._running.get(agent_id)
        return run["started"] if run and task_id in run["task_ids"] else ""

    def _announce(self, agent: Agent, text: str) -> None:
        """Tell the user out-of-band about the SCHEDULER's own state.

        An agent whose wakes keep failing is precisely the one that cannot
        report it: it never gets to run, so ``notify_user`` is never called.
        The old auto-pause only wrote a log line, and the agent went dark for
        ~20 hours with nobody told — found by noticing a badge.

        Fire-and-forget: this runs inside _finish_wake's bookkeeping, and a
        notice that could not be delivered must not turn into a second failure.
        """
        sender = self.send_notification
        if sender is None:
            return          # no connectors plugin: the log line is all there is

        async def deliver() -> None:
            try:
                result = await sender(agent, text)
            except Exception as e:
                log.warning("could not announce state of '%s': %s", agent.id, e)
                return
            if isinstance(result, str) and result.startswith("ERROR"):
                log.warning("could not announce state of '%s': %s", agent.id, result)

        asyncio.create_task(deliver())

    def _make_autonomous_drive(self, agent: Agent, executor, sid: str,
                               prompt: str, result: dict, wake_tasks: list[dict]):
        """Mirror of routers.chat._make_drive on the named-session store,
        plus the NOOP contract. The session is loaded INSIDE named.lock(sid)
        (layer 3), so a user turn in the same session can't interleave.
        Recording goes through the same storage helpers as channel chats, so
        the autonomous session stays byte-compatible with them."""
        # Marks the run, so task_history can tell whose past it is.
        task_ids = sorted(t["id"] for t in wake_tasks)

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
                    session, wake_tasks, int(fit * TASK_HISTORY_SHARE),
                    lambda text: int(provider._estimate_tokens(text) * provider.token_ratio()))
                tool_events: list[dict] = []
                reply_text = ""
                reasoning_text = ""
                recorded = False
                try:
                    cancel_compaction(sid)  # do not race this wake for the model
                    async for event in executor.run_stream(
                            prompt, prior, None, memory_context(session),
                            recent_tools=recent_tools(session)):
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
    async def wake_now(self, agent_id: str) -> bool:
        """Manual trigger (UI/tests): runs whatever is due right now, bypassing
        the rate limit and the pause — an explicit user action. With nothing
        due it is still a real turn (the prompt says so), which is what makes
        it a usable smoke test. Returns False when the agent is unknown or
        disabled, or when a wake is already running."""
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
            self._wake(agent, cfg, manual=True))
        return True

    async def stop(self, agent_id: str) -> bool:
        return await self.live.stop(session_id_for(agent_id))

    async def resume(self, agent_id: str) -> None:
        """Retry now: clear the error backoff and the streak."""
        st = self._state(agent_id)
        st["consecutive_errors"] = 0
        st.pop("retry_after", None)
        st.pop("paused", None)              # legacy field, see _state
        st.pop("paused_agent_mtime", None)
        self._save_state(agent_id, st)
        self._kick.set()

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
            live_flag = bool(data.get("enabled", True) and data.get("live"))
            st = self._state(aid)
            if not live_flag and not st:
                continue  # never-autonomous agent: keep the payload small
            try:
                cfg = AutonomousConfig(**(data.get("autonomous") or {}))
            except Exception:
                cfg = AutonomousConfig()
            task = self._wakes.get(aid)
            running = task is not None and not task.done()
            if not live_flag:
                state = "disabled"
            elif running:
                state = "running"
            elif len(self._wakes_last_hour(st)) >= cfg.max_wakes_per_hour:
                state = "rate_limited"
            elif st.get("retry_after", "") > now:
                state = "retrying"   # failing, but still trying — not stopped
            elif st.get("consecutive_errors", 0) > 0:
                state = "error"
            else:
                state = "idle"
            agent_tasks = self.tasks.list_all(aid)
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
                "consecutive_errors": st.get("consecutive_errors", 0),
                # When the error backoff lets the next attempt through. Needed
                # separately from next_wake: a failed task keeps its next_at, so
                # next_wake sits in the PAST while this is what actually gates.
                "retry_after": st.get("retry_after", ""),
                "wakes_last_hour": len(self._wakes_last_hour(st)),
                "tasks": len(agent_tasks),
                "due_tasks": sum(1 for t in agent_tasks if t.get("enabled", True)
                                 and t.get("next_at") and t["next_at"] <= now),
                "session_id": session_id_for(aid),
            }
        return out
