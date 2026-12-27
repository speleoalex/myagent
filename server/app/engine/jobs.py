"""Background jobs: a delegation that runs on its own and reports back.

``call_agent`` with ``background`` (offered by AgentExecutor.may_background)
does not wait for the called agent: it saves a Task carrying a TaskJob and
returns at once. The runner here, driven by the AutonomyService loop, then

  work    runs the called agent in the session ``job_<task id>``. A turn cut by
          its budget is continued by another one (``JOB_CONTINUE``), up to
          MAX_TURNS; a turn that only repeats the calls of the one before ends
          the job as blocked.
  report  runs ONE turn of the caller in the session that launched the job. The
          turn opens with the job's delegation step (full trace, files
          included), and the model reads ``JOB DONE|FAILED|STOPPED`` and the
          result. Only that first line stays in the session's history: the body
          is the step, which recall_delegation and the findings block already
          read.
  then    the task and the job's session are removed. The record now lives in
          the caller's session, like any delegation.

What the job reuses of the tasks: the file (persistence across restarts), the
scheduler's loop, the live runs (to follow and to stop a job). What it does not:
retries, the hourly rate limit, and whether the called agent has scheduled
tasks of its own. A job always ends with an outcome; a job cut by a
restart is reported as interrupted and never rerun, because its turn may
already have written or sent something.

Where the report goes is the turn's ``reply_to`` (reply_address): set by the web
chat, the channel turns and the autonomous wakes, the three kinds of turn that
have a session someone reads.

A tool call that outruns its ``timeout`` becomes a job too, when its tool.json
declares ``background_timeout`` (ToolRegistry calls ``adopt``). There is no work
turn: the work is the process already running, watched here until it ends or
runs past ``background_timeout`` (then its process group is killed). The report
is the same turn of the caller, opened by the tool's step.
"""
from __future__ import annotations

import asyncio
import json
import logging

from app import config
from app.engine import privacy, prompts
from app.engine.channel_turn import run_channel_turn
from app.engine.executor import AgentExecutor
from app.engine.memory_compactor import cancel_compaction
from app.engine.session_turn import make_web_drive, mark_foreign_if_auto
from app.models import Agent, AutonomousConfig, ChatMessage, ChatRequest, Task, TaskJob
from app.storage.sessions import now_iso, record_user_turn, tool_message_from_step
from app.tools import resources as resource_channel
from app.tools.delegation_tools import produced_files_note, trace_resources

log = logging.getLogger(__name__)

#: Jobs working at the same time, whoever launched them. A guard, not a design
#: limit: on a local model with one slot they queue in llama.cpp anyway.
MAX_RUNNING = 2
#: Jobs of one session at work. One that ended and waits to report is not
#: counted: it reports only when the chat is free, so the turn that launched it
#: would find the slots taken by processes long gone.
MAX_PER_CHAT = 4
#: Jobs launched one from the report of the previous one.
MAX_CHAIN = 5
#: Turns of one job (B5).
MAX_TURNS = 5

#: The model-facing word for each outcome.
_WORD = {"done": "DONE", "stopped": "STOPPED", "timeout": "STOPPED",
         "turn_limit": "STOPPED"}


def job_session_id(task_id: str) -> str:
    return f"job_{task_id}"


def reply_address(kind: str, session_id: str, origin: dict | None = None,
                  chain: int = 0) -> dict:
    """Where a job launched in a turn reports (AgentExecutor.reply_to).
    ``kind`` is the store holding the session: ``web`` or ``named``. ``origin``
    is the messaging chat the connector delivers the report to."""
    return {"kind": kind, "session_id": session_id, "origin": origin or {},
            "chain": chain}


def _call_keys(trace: dict | None) -> list[str]:
    """The calls a turn made, as comparable strings (B5's stall guard)."""
    return sorted({f"{s.get('tool')}:{json.dumps(s.get('arguments'), sort_keys=True)}"
                   for s in (trace or {}).get("steps") or []})


class JobRunner:
    def __init__(self, stores, tool_registry, sessions, named, live, tasks, state=None):
        self.stores = stores
        self.tool_registry = tool_registry
        self.sessions = sessions          # web chats (SessionStore)
        self.named = named                # job, channel and autonomous sessions
        self.live = live
        self.tasks = tasks
        # app.state, read when a report is delivered: the connectors plugin
        # registers itself there after this is built.
        self.state = state
        self._running: dict[str, tuple[str, asyncio.Task]] = {}
        # The tool calls gone to the background, each watched until it ends.
        # Apart from _running: a process is not a turn, and must not take one
        # of the MAX_RUNNING slots.
        self._processes: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------- launching
    def refusal(self, executor) -> str:
        """Why a job launched in this turn cannot be taken, "" when it can."""
        reply = getattr(executor, "reply_to", None)
        if not reply or getattr(executor, "depth", 0):
            return "no chat to report to"
        working = sum(1 for t in self.tasks.jobs()
                      if t["job"]["reply_to"] == reply["session_id"]
                      and t["job"]["phase"] == "work")
        if working >= MAX_PER_CHAT:
            return f"{MAX_PER_CHAT} jobs of this chat are still running"
        if reply.get("chain", 0) >= MAX_CHAIN:
            return f"{MAX_CHAIN} jobs were already launched one after another"
        return ""

    def _save(self, executor, agent_id: str, prompt: str, **job) -> dict:
        reply = executor.reply_to
        return self.tasks.save(Task(
            id=self.tasks.new_id(), agent_id=agent_id, prompt=prompt,
            source="agent", job=TaskJob(
                caller_id=executor.agent.id,
                reply_to=reply["session_id"], reply_kind=reply["kind"],
                origin=reply.get("origin") or {},
                unattended=executor.unattended,
                external=executor.external,
                sandboxed=bool(getattr(executor, "sandboxed", False)),
                model_override=executor.model_override,
                reasoning=executor.reasoning_choice,
                mask=privacy.shield(), temporary=privacy.temporary() or "",
                chain=reply.get("chain", 0), **job)))

    def launch(self, executor, agent_id: str, message: str) -> str:
        """Save the job and return call_agent's result. The caller's
        permission to reach ``agent_id`` was checked by call_agent."""
        why = self.refusal(executor)
        if why:
            return prompts.JOB_REFUSED.format(why=why)
        saved = self._save(executor, agent_id, message)
        log.info("job %s: '%s' -> '%s' (reports to %s)", saved["id"],
                 executor.agent.id, agent_id, executor.reply_to["session_id"])
        return prompts.JOB_STARTED.format(job_id=saved["id"], agent_id=agent_id)

    def adopt(self, executor, tool_id: str, arguments: dict, pid: int,
              finish, kill, limit: int, waited: int) -> str:
        """Take over a tool call still running at its timeout, and return the
        tool's result for the model. ``finish()`` awaits the process and
        returns its output, ``kill()`` ends its process group (a no-op once it
        ended). The caller checked ``refusal`` first."""
        # What the chat shows of the job: shell_exec's command, else the call.
        summary = " ".join(str(arguments.get("command") or json.dumps(arguments)).split())
        saved = self._save(executor, executor.agent.id, summary[:300],
                           tool=tool_id, arguments=arguments, pid=pid,
                           started=now_iso())
        tid = saved["id"]
        task = asyncio.create_task(self._watch(tid, finish, limit))
        self._processes[tid] = task

        def done(finished: asyncio.Task) -> None:
            # Here and not in _watch: a task cancelled before its first step
            # (a stop right after the handover) never runs its body.
            kill()
            self._processes.pop(tid, None)
            if not finished.cancelled() and finished.exception():
                log.error("job %s: watch failed", tid, exc_info=finished.exception())
        task.add_done_callback(done)
        log.info("job %s: '%s' %s went to the background (pid %d, reports to %s)",
                 tid, executor.agent.id, tool_id, pid, executor.reply_to["session_id"])
        return prompts.TOOL_DETACHED.format(timeout=waited, job_id=tid, pid=pid)

    async def _watch(self, tid: str, finish, limit: int) -> None:
        """Wait for a tool call gone to the background. Cancelled by ``stop``
        (which records the outcome) or at shutdown (``recover`` reports it as
        interrupted at the next start). Whatever ends it, ``adopt``'s callback
        kills the group."""
        try:
            result, outcome, detail = await asyncio.wait_for(finish(), limit), "", ""
        except asyncio.TimeoutError:
            result, outcome = "", "timeout"
            detail = f"still running after {limit} s in the background: killed"
        except Exception as e:          # never left in work, holding a slot
            log.exception("job %s: reading the process failed", tid)
            result, outcome, detail = "", "failed", str(e) or type(e).__name__
        t = self.tasks.get(tid)
        if t is None:
            return
        if not outcome:
            outcome = "failed" if result.startswith("ERROR") else "done"
        t["job"]["result"] = result
        self._finish(t, outcome, detail)

    async def stop_chat(self, session_id: str) -> None:
        """End the jobs still working for a chat that is ending (a temporary
        one): each is reported as stopped, finds its chat gone and removes its
        record and session (_report_web)."""
        for t in self.tasks.jobs():
            job = t["job"]
            if job["reply_to"] != session_id or job["phase"] != "work":
                continue
            sid = job_session_id(t["id"])
            if job.get("tool"):
                self.stop(sid)
            elif not await self.live.stop(sid):
                # Not running now (waiting for a slot, or between turns).
                self._finish(t, "stopped", "its chat was closed")

    def stop(self, session_id: str) -> bool:
        """Stop a tool call gone to the background (``job_<id>``, as the chat
        names every job). A delegation is a live run, stopped there."""
        tid = session_id.removeprefix("job_")
        task, t = self._processes.get(tid), self.tasks.get(tid)
        if task is None or t is None or t["job"]["phase"] != "work":
            return False                # gone, or ended an instant ago
        task.cancel()
        self._finish(t, "stopped", "stopped by the user")
        return True

    # ----------------------------------------------------------------- loop
    def recover(self) -> None:
        """At start: a job whose turn was running when the process died is
        reported as interrupted, never rerun (it may have sent something)."""
        for t in self.tasks.jobs():
            job = t["job"]
            if job.get("reported"):
                # Its report was already handed to a turn: queueing it again
                # would send the same header to the same chat twice.
                self.tasks.store.delete(t["id"])
                self.named.delete(job_session_id(t["id"]))
                log.info("job %s: reported before the restart, dropped", t["id"])
                continue
            if not job.get("started"):
                continue
            if job["phase"] == "work":
                self._finish(t, "interrupted", "the server restarted while it ran")
            else:
                job["started"] = ""
                self.tasks.save_job(t)

    def tick(self) -> None:
        """Start what can start now. Called by the scheduler's loop."""
        now = now_iso()
        working = sum(1 for phase, _ in self._running.values() if phase == "work")
        for t in self.tasks.jobs():
            tid = t["id"]
            if tid in self._running or (t.get("next_at") or "") > now:
                continue
            phase = t["job"]["phase"]
            if phase == "work" and t["job"].get("tool"):
                continue                # its process runs, _watch follows it
            if phase == "work":
                if working >= MAX_RUNNING:
                    continue
                working += 1
                self._start(tid, phase, self._work(t))
            elif self._report_ready(t):
                self._start(tid, phase, self._report(t))

    def _start(self, tid: str, phase: str, coro) -> None:
        task = asyncio.create_task(coro)
        self._running[tid] = (phase, task)

        def done(finished: asyncio.Task) -> None:
            self._running.pop(tid, None)
            if not finished.cancelled() and finished.exception():
                log.error("job %s: %s failed", tid, phase, exc_info=finished.exception())
            self.tasks.kick()
        task.add_done_callback(done)

    async def aclose(self) -> None:
        """Shutdown: the turns die with the process and are reported as
        interrupted at the next start (recover)."""
        for tid, (_, task) in list(self._running.items()):
            task.cancel()
            await self.live.stop(job_session_id(tid))
        self._running.clear()
        # The processes die too: one left behind would outlive the server
        # with no one to report it.
        watching = list(self._processes.values())
        for task in watching:
            task.cancel()
        await asyncio.gather(*watching, return_exceptions=True)
        self._processes.clear()

    def running(self) -> list[dict]:
        """The jobs not yet reported, each with the session it reports to."""
        out = []
        for t in self.tasks.jobs():
            job = t["job"]
            out.append({"id": t["id"], "agent_id": t["agent_id"], "prompt": t["prompt"],
                        "tool": job.get("tool", ""), "reply_to": job["reply_to"],
                        "phase": job["phase"], "turns": job["turns"],
                        "outcome": job["outcome"], "created_at": t.get("created_at", ""),
                        "session_id": job_session_id(t["id"]),
                        "active": self.live.is_active(job_session_id(t["id"]))})
        return out

    # ----------------------------------------------------------------- work
    async def _work(self, t: dict) -> None:
        tid, job, worker = t["id"], t["job"], t["agent_id"]
        sid = job_session_id(tid)
        data = self.stores.agents.get(worker)
        if data is None or not data.get("enabled", True):
            return self._finish(t, "failed", f"agent '{worker}' is not available")
        if self.live.is_active(sid):
            return                      # something else drives it: next tick
        agent = Agent(**data)
        turn = job["turns"] + 1
        last = turn >= MAX_TURNS
        try:
            executor = await AgentExecutor.create_for_agent(
                worker, self.tool_registry, self.stores,
                model_override=job["model_override"], reasoning=job["reasoning"],
                sandboxed=job["sandboxed"], delegated=True)
        except ValueError as e:
            return self._finish(t, "failed", str(e))
        executor.unattended = job["unattended"]
        executor.external = job.get("external", False)
        executor.continues = not last
        message = (t["prompt"] if turn == 1
                   else prompts.JOB_CONTINUE.format(turn=turn, total=MAX_TURNS))
        req = ChatRequest(agent_id=worker, message=message, session_id=sid, source="job")
        out: dict = {}

        async def drive(run):
            out["response"] = await run_channel_turn(req, self.named, executor,
                                                     event_sink=run.emit,
                                                     external=executor.external,
                                                     typed=False)

        job["started"] = now_iso()
        self.tasks.save_job(t)
        # The launching turn's privacy choice, inherited by the run below.
        privacy.from_job(job)
        run = self.live.start(sid, drive, agent_id=worker, kind="job")
        timeout = (agent.autonomous or AutonomousConfig()).wake_timeout_s
        timed_out = False
        try:
            await asyncio.wait_for(asyncio.shield(run.task), timeout)
        except asyncio.TimeoutError:
            timed_out = True
            await self.live.stop(sid)
            try:
                await run.task
            except (asyncio.CancelledError, Exception):
                pass
        job["started"] = ""
        job["turns"] = turn
        response = out.get("response")
        if timed_out:
            return self._finish(t, "timeout", f"turn {turn} ran over {timeout} s")
        if run.stopped:
            return self._finish(t, "stopped", "stopped by the user")
        if response is None:
            error = next((str(e.get("data")) for e in reversed(run.events)
                          if e.get("type") == "error"), "the turn failed")
            return self._finish(t, "failed", error)
        if (response.reply or "").startswith("ERROR:"):
            return self._finish(t, "failed", response.reply)
        if not executor.budget_hit:
            return self._finish(t, "done")
        if last:
            return self._finish(t, "turn_limit",
                                f"still not finished after {MAX_TURNS} turns")
        calls = _call_keys(response.trace)
        if calls and set(calls) <= set(job["last_calls"]):
            return self._finish(t, "blocked",
                                "the turn only repeated the calls of the one before")
        job["last_calls"] = calls
        t["next_at"] = now_iso()        # the next turn, as soon as a slot is free
        self.tasks.save_job(t)
        log.info("job %s: turn %d cut by %s, continuing", tid, turn, executor.budget_hit)

    def _finish(self, t: dict, outcome: str, detail: str = "") -> None:
        job = t["job"]
        job.update(outcome=outcome, detail=detail, phase="report", started="")
        t["next_at"] = now_iso()
        self.tasks.save_job(t)
        log.info("job %s: %s%s", t["id"], outcome, f" ({detail})" if detail else "")

    # --------------------------------------------------------------- report
    def _report_ready(self, t: dict) -> bool:
        """Can the caller's session take a turn now? Busy = wait, never
        interleave: the turn in progress would overwrite what this one writes."""
        job = t["job"]
        sid = job["reply_to"]
        if self.live.is_active(sid):
            return False
        if job["reply_kind"] == "web":
            return True
        if self.named.lock(sid).locked():
            return False
        if job["unattended"]:
            # An autonomous session: a report is one more wake, and waits like
            # every other while the caller is disabled.
            caller = self.stores.agents.get(job["caller_id"]) or {}
            return bool(caller.get("enabled", True))
        return True

    def _outcome_text(self, t: dict) -> tuple[str, str, dict]:
        """``(header, result, step)``: the report's first line, what the job
        returned, and the delegation step that carries it."""
        tid, job, worker = t["id"], t["job"], t["agent_id"]
        if job.get("tool"):
            return self._tool_outcome_text(t)
        sid = job_session_id(tid)
        session = self.named.get(sid, worker) if self.named.exists(sid) else {}
        messages = session.get("messages") or []
        steps = [{k: v for k, v in m.items() if k != "role"}
                 for m in messages if m.get("role") == "tool"]
        reply = next((m.get("text") or "" for m in reversed(messages)
                      if m.get("role") == "assistant"), "")
        outcome = job["outcome"]
        header = prompts.JOB_REPORT.format(outcome=_WORD.get(outcome, "FAILED"),
                                           job_id=tid, agent_id=worker)
        result = reply if outcome == "done" else "\n".join(
            part for part in (job.get("detail") or outcome, reply) if part)
        files = trace_resources({"steps": steps})
        if files:
            result += produced_files_note(worker, files, job["unattended"])
        # No ``background`` here: that flag marks the launch step, whose
        # "started" placeholder delegation_history skips; this one is the result.
        step = {"tool": "call_agent",
                "arguments": {"agent_id": worker, "message": t["prompt"]},
                "result": result, "result_preview": result[:200], "ts": now_iso(),
                "sub_trace": {"agent_id": worker, "reply": reply,
                              "iterations": job["turns"], "steps": steps,
                              "job_id": tid}}
        return header, result, step

    @staticmethod
    def _tool_outcome_text(t: dict) -> tuple[str, str, dict]:
        """``_outcome_text`` of a tool call gone to the background: its output,
        and the tool's step. The resource markers come out here as they do in a
        turn (AgentExecutor): the model reads the note, the UI the file."""
        tid, job = t["id"], t["job"]
        output, files, _ = resource_channel.extract(
            job.get("result") or "", config.workspace_dir(),
            unattended=job["unattended"])
        result = "\n".join(part for part in (job.get("detail"), output) if part)
        header = prompts.TOOL_JOB_REPORT.format(
            outcome=_WORD.get(job["outcome"], "FAILED"), job_id=tid, tool_id=job["tool"])
        step = {"tool": job["tool"], "arguments": job.get("arguments") or {},
                "result": result, "result_preview": result[:200], "ts": now_iso(),
                "resources": files}
        return header, result, step

    async def _report(self, t: dict) -> None:
        tid, job = t["id"], t["job"]
        header, result, step = self._outcome_text(t)
        try:
            executor = await AgentExecutor.create_for_agent(
                job["caller_id"], self.tool_registry, self.stores,
                model_override=job["model_override"], reasoning=job["reasoning"])
        except ValueError as e:
            log.warning("job %s: caller gone (%s), result recorded without a turn", tid, e)
            executor = None
        if executor is not None:
            executor.unattended = job["unattended"]
            executor.external = job.get("external", False)
            executor.opening_steps = [step]
            executor.history_message = header
            executor.reply_to = reply_address(job["reply_kind"], job["reply_to"],
                                              job["origin"], job["chain"] + 1)
        message = f"{header}\n{result}"
        if job["reply_kind"] == "web":
            ran = await self._report_web(t, executor, header, message, step)
        else:
            ran = await self._report_named(t, executor, header, message, step)
        if ran is None:
            return                      # the session got busy: next tick
        self.tasks.store.delete(tid)
        self.named.delete(job_session_id(tid))
        log.info("job %s: reported to %s", tid, job["reply_to"])

    def _mark_reported(self, t: dict) -> None:
        """Write "already reported" BEFORE the turn, not after: a process that
        dies mid-report would otherwise find the record again at the next start
        (recover) and send the same header to the same chat a second time."""
        job = t["job"]
        if not job.get("reported"):
            job["reported"] = True
            self.tasks.save_job(t)

    async def _report_web(self, t, executor, header, message, step) -> bool | None:
        job = t["job"]
        sid = job["reply_to"]
        session = await asyncio.to_thread(self.sessions.get, sid)
        if session is None:
            log.warning("job %s: chat %s is gone, result dropped", t["id"], sid)
            return False
        if executor is not None and self.live.is_active(sid):
            return None                 # a turn of this chat runs: next tick
        self._mark_reported(t)
        if not self.sessions.is_current(sid):
            session["unread"] = True
        if executor is None:
            await asyncio.to_thread(self._record_plain, session, t, header, step)
            await asyncio.to_thread(self.sessions.persist, session)
            return True
        # No await from here to live.start: a chat turn starting in between
        # would be overwritten (live.start does not check).
        # Same as a chat turn: a compaction of this chat would compete with
        # the report for the model, and its result would be discarded.
        cancel_compaction(sid)
        prior = [ChatMessage(**m) for m in session.get("conversation", [])]
        mark_foreign_if_auto(prior, session, job["caller_id"])
        record_user_turn(session, header, [], job["caller_id"], job=t["id"])
        drive = make_web_drive(executor, message, prior, None, session,
                               self.sessions, self.live)
        # A turn of that chat, like one the user starts: its privacy choice
        # (a temporary chat still open leaves no trace through a report either).
        privacy.from_session(session)
        run = self.live.start(sid, drive, agent_id=job["caller_id"], kind="chat")
        try:
            await run.task
        except (asyncio.CancelledError, Exception):
            pass
        return True

    async def _report_named(self, t, executor, header, message, step) -> bool | None:
        job = t["job"]
        sid = job["reply_to"]
        self._mark_reported(t)
        reply, resources = "", []
        if executor is not None:
            req = ChatRequest(agent_id=job["caller_id"], message=message, session_id=sid)
            try:
                response = await run_channel_turn(req, self.named, executor,
                                                  reply_to=executor.reply_to,
                                                  report_of=t["id"],
                                                  external=executor.external,
                                                  typed=False)
                reply, resources = response.reply, trace_resources(response.trace)
            except Exception as e:
                log.warning("job %s: report turn failed (%s), result recorded "
                            "without a turn", t["id"], e)
                executor = None
        if executor is None:
            async with self.named.lock(sid):
                session = await asyncio.to_thread(self.named.get, sid, job["caller_id"])
                self._record_plain(session, t, header, step)
                await asyncio.to_thread(self.named.save_rotating, sid, session)
            reply = f"{header}\n{step['result']}"
            resources = trace_resources({"steps": [step]})
        if job["origin"]:
            await self._deliver(job["origin"], reply, resources)
        return True

    @staticmethod
    def _record_plain(session: dict, t: dict, header: str, step: dict) -> None:
        """The report without a model turn: the caller agent is gone or its
        turn failed. The result must reach the chat anyway, so it is recorded
        as it came: the step, and its result as the answer."""
        text = f"{header}\n{step['result']}"
        record_user_turn(session, header, [], t["job"]["caller_id"], job=t["id"])
        session["messages"].append(tool_message_from_step(step))
        session["messages"].append({"role": "assistant", "text": text, "ts": now_iso()})
        session.setdefault("conversation", []).extend(
            [{"role": "user", "content": header}, {"role": "assistant", "content": text}])

    async def _deliver(self, origin: dict, text: str, resources: list[dict]) -> None:
        """Send the report's reply to the messaging chat that launched the job."""
        services = getattr(self.state, "connectors", None)
        connector = (services.manager.get_connector(origin.get("binding_id"))
                     if services is not None else None)
        if connector is None:
            log.warning("job report: binding %s not running, reply recorded only",
                        origin.get("binding_id"))
            return
        deliver = getattr(connector, "deliver_reply", None)
        try:
            if deliver is not None:
                await deliver(origin.get("chat_id"), text, resources)
            else:                       # a plugin older than background jobs
                await connector.send(origin.get("chat_id"), text)
        except Exception as e:
            log.warning("job report: delivery to %s failed: %s", origin, e)
