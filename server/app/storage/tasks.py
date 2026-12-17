"""The scheduled-task store: one JSON file per task, under ``config/tasks/``.

Tasks live in CONFIG_DIR, not in the autonomy runtime dir, because a schedule is
user intent — small, precious, part of the backup set — just like agents and
models. Persistence, atomic writes and id safety come from JsonStore; what this
adds is the ONE thing the rest of the system must not reimplement: turning a
``cron``/``at`` schedule into ``next_at``.

Delivery semantics, inherited from the event queue this replaces:
**run-once-on-success**. ``next_at`` is only advanced after a run that did not
error, so a failed run is retried (at-least-once; the wake prompt warns about
repeats), each time after a longer wait (``retry_at``). Retry pressure is also
bounded by ``max_wakes_per_hour``, see AutonomyService.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from app import config
from app.engine import cron as cron_parser
from app.models import INTROSPECTION, Task
from app.storage.sessions import now_iso
from app.storage.store import JsonStore

log = logging.getLogger(__name__)


#: The self-check's schedule when switched on: often enough to notice a failed
#: task the same morning, rare enough that a NOOP round is one call an hour.
INTROSPECTION_CRON = "0 * * * *"


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class TaskStore:
    def __init__(self, directory: Path):
        self.store = JsonStore(Path(directory))
        # Set by AutonomyService: called after any change, so a task that is due
        # now starts within an instant instead of at the next 5s scan.
        self.on_change: Callable[[str], None] | None = None

    # ------------------------------------------------------------------- read
    def list_all(self, agent_id: str = "") -> list[dict]:
        """All scheduled tasks (optionally of one agent), soonest first. Tasks
        with no next occurrence (a one-shot already run) sort last, not first:
        an empty ``next_at`` would win a plain string comparison.

        Background jobs are not listed: they are a delegation in flight, owned
        by the job runner, and a scheduled task is something the user or the
        agent may edit (see jobs())."""
        rows = [t for t in self.store.list_all()
                if not t.get("job")
                and (not agent_id or t.get("agent_id") == agent_id)]
        return sorted(rows, key=lambda t: (not t.get("next_at"),
                                           t.get("next_at") or "",
                                           t.get("id") or ""))

    def get(self, task_id: str) -> dict | None:
        return self.store.get(task_id)

    def jobs(self) -> list[dict]:
        """The background jobs, oldest first: the order they run in."""
        return sorted((t for t in self.store.list_all() if t.get("job")),
                      key=lambda t: (t.get("created_at") or "", t.get("id") or ""))

    def is_live(self, agent: dict | None) -> bool:
        """THE definition of a live agent: enabled, with at least one enabled
        task. Computed, never stored: a stored switch beside the task list
        said "6 autonomous agents" on a node where one had anything to do,
        and "off" on one whose tasks were all enabled and never ran."""
        if not agent or not agent.get("enabled", True):
            return False
        return any(t.get("enabled", True) for t in self.list_all(agent.get("id", "")))

    def introspection(self, agent_id: str) -> dict | None:
        """The agent's self-check task, None when it never had one."""
        return next((t for t in self.list_all(agent_id)
                     if t.get("kind") == INTROSPECTION), None)

    def due(self, agent_id: str, now: str | None = None,
            retrying: bool = False) -> list[dict]:
        """Enabled tasks of one agent whose time has come, soonest first, the
        self-check last: it looks at the agent's state, so it reads it best
        after the tasks due with it have run. A task waiting to be retried
        after a failure is left out, unless ``retrying``. String comparison on
        the now_iso() format, as everywhere else."""
        now = now or now_iso()
        rows = [t for t in self.list_all(agent_id)
                if t.get("enabled", True) and t.get("next_at")
                and t["next_at"] <= now
                and (retrying or (t.get("retry_at") or "") <= now)]
        return sorted(rows, key=lambda t: t.get("kind") == INTROSPECTION)

    # ------------------------------------------------------------------ write
    def save(self, task: Task) -> dict:
        """Persist a task, (re)computing ``next_at`` from its schedule. A task
        with no id (the UI sends none on creation) gets one here."""
        task.id = task.id or self.new_id()
        data = task.model_dump()
        data["created_at"] = data.get("created_at") or now_iso()
        data["next_at"] = self.compute_next(task) if task.enabled else ""
        # A saved task starts over: whoever edited it has seen the failures.
        data["errors"], data["retry_at"] = 0, ""
        self.store.save(task.id, data)
        self._changed(task.agent_id)
        return data

    def set_introspection(self, agent_id: str, enabled: bool) -> dict | None:
        """The "Autonomous" switch: create the self-check on first use, then
        only enable or disable it, so a schedule or prompt the user changed
        survives switching off and on. None when switching off what never
        existed."""
        current = self.introspection(agent_id)
        if current is None:
            if not enabled:
                return None
            return self.save(Task(id=self.new_id(), agent_id=agent_id, prompt="",
                                  kind=INTROSPECTION, cron=INTROSPECTION_CRON))
        return self.save(Task(**{**current, "enabled": enabled}))

    def save_job(self, task: dict) -> None:
        """Write a background job back as the job runner left it. Raw, unlike
        save(): ``next_at`` of a job is the runner's (the next turn now, a
        report when the session is free), not a schedule's."""
        self.store.save(task["id"], task)
        self._changed(task.get("agent_id", ""))

    def kick(self) -> None:
        """Have the scheduler look again now, without waiting for its scan."""
        self._changed("")

    def delete(self, task_id: str) -> bool:
        task = self.store.get(task_id)
        if not self.store.delete(task_id):
            return False
        self._changed((task or {}).get("agent_id", ""))
        return True

    def delete_for_agent(self, agent_id: str) -> int:
        """Drop every task of a deleted agent (nothing would ever run them)."""
        gone = 0
        for t in self.list_all(agent_id):
            gone += 1 if self.store.delete(t["id"]) else 0
        return gone

    def run_now(self, task_id: str) -> dict | None:
        """Make a task due immediately (the UI's "run now" and an external
        poke). Enables it too: asking for a run implies wanting it to run, and
        not after the wait a failure left on it."""
        data = self.store.get(task_id)
        if data is None:
            return None
        data["enabled"] = True
        data["next_at"] = now_iso()
        data["retry_at"] = ""
        self.store.save(task_id, data)
        self._changed(data.get("agent_id", ""))
        return data

    def retry_now(self, agent_id: str) -> None:
        """Lift the wait a failure left on the agent's tasks."""
        for t in self.list_all(agent_id):
            if t.get("retry_at"):
                t["retry_at"] = ""
                self.store.save(t["id"], t)
        self._changed(agent_id)

    def advance(self, task_id: str, result: str, reply: str = "", *,
                retry_at: str = "") -> None:
        """Record the outcome of a run and schedule the next occurrence.

        A recurring task moves to its next cron time; a one-shot has none left,
        so it is disabled and stays in the list as a visible, deletable record
        of what happened (the full transcript is in the autonomous session).

        ``retry_at`` is the failure path: the task keeps its ``next_at``, so it
        stays due, and is tried again from that moment. The outcome is written
        all the same, because otherwise a task that has been failing for an
        hour keeps showing the green result of its last success."""
        data = self.store.get(task_id)
        if data is None:
            return                       # deleted mid-wake: nothing to update
        data["last_run"] = now_iso()
        data["last_result"] = result
        data["last_reply"] = reply or ""
        data["retry_at"] = retry_at
        data["errors"] = data.get("errors", 0) + 1 if retry_at else 0
        if retry_at:
            self.store.save(task_id, data)
            return
        if data.get("cron"):
            nxt = cron_parser.next_after(data["cron"], config.now_local())
            data["next_at"] = _iso(nxt) if nxt else ""
            if not data["next_at"]:
                data["enabled"] = False  # expression with no future occurrence
        else:
            data["next_at"] = ""
            data["enabled"] = False
        self.store.save(task_id, data)

    # ------------------------------------------------------------------ misc
    def compute_next(self, task: Task, after: datetime | None = None) -> str:
        """The next moment this task should run, "" if never.

        No schedule at all means "as soon as possible": that is how an external
        poke queues one-shot work. A one-shot whose ``at`` has already passed
        keeps that time, so it fires on the next scan rather than being lost —
        the tool layer is what refuses a hallucinated past timestamp, because
        only there can it tell a mistake from a deliberate catch-up."""
        if task.cron:
            nxt = cron_parser.next_after(task.cron, after or config.now_local())
            return _iso(nxt) if nxt else ""
        return task.at or now_iso()

    def new_id(self) -> str:
        return f"task-{uuid.uuid4().hex[:8]}"

    def _changed(self, agent_id: str) -> None:
        if self.on_change is None:
            return
        try:
            self.on_change(agent_id)
        except Exception:
            # The task is durably stored either way; a failed kick only delays
            # pickup to the next scan (~5s).
            log.debug("task kick for '%s' failed", agent_id, exc_info=True)
