"""manage_tasks and autonomy_control: an agent's scheduled tasks, and the
Autonomous switch that turns its self-check task on and off."""

from __future__ import annotations

from datetime import datetime, timedelta

from app import config as app_config, skills
from app.engine import cron as cron_parser, task_check
from app.models import INTROSPECTION, Task, TaskCheck
from app.tools.tool_args import PLACEHOLDER_ARGS


# Words a model writes for "myself" when the schema says the parameter is
# optional — same failure mode as PLACEHOLDER_ARGS, different vocabulary.
_SELF_ARGS = frozenset({"self", "myself", "own", "mine", "same", "io"})


def _target_agent(executor, agent_id) -> tuple[str, str]:
    """Which agent a scheduling call acts on: ``(agent_id, error)``.

    Empty/placeholder ⇒ the caller itself, which is the whole behaviour when
    ``Agent.schedule_others`` is off (the executor then never advertises the
    parameter). Anything else is checked against
    ``executor.scheduling_target_ids()`` — the SAME list the injected enum
    offers, so the tool can only be talked into what the schema promised. The
    error names the candidates: the reader is a model that must be able to pick
    a valid one on its next call, and an id it cannot guess is an id it will
    invent."""
    me = executor.agent.id
    wanted = str(agent_id or "").strip()
    if not wanted or wanted == me:
        return me, ""
    if wanted.lower() in PLACEHOLDER_ARGS or wanted.lower() in _SELF_ARGS:
        return me, ""
    allowed = executor.scheduling_target_ids()
    if not allowed:
        return "", (f"you may only act on yourself (agent '{me}'): scheduling for "
                    "other agents is not enabled for you. Omit agent_id.")
    if wanted not in allowed:
        return "", (f"you may not act on agent {wanted!r}. Allowed: "
                    f"{', '.join(allowed)} — or omit agent_id for yourself.")
    return wanted, ""


async def autonomy_control_handler(
    action: str = "", agent_id: str = "", executor=None, _autonomy=None,
    _tasks=None, **kwargs,
) -> str:
    """The "Autonomous" switch from the chat: ``start`` and ``stop`` switch
    the agent's self-check on and off (TaskStore.set_introspection), ``status``
    says whether it runs tasks on its own. Being live is having an enabled
    task, the self-check or any other (TaskStore.is_live). ``_autonomy`` and
    ``_tasks`` are bound at registration time, never by the model.

    With ``schedule_others`` the caller may pass ``agent_id`` and act on
    another agent instead (same gate as manage_tasks, see _target_agent); every
    line then names that agent, because "Autonomous mode: ON" read back to the
    user as being about the agent they were talking to."""
    if _autonomy is None or _tasks is None:
        return "ERROR: autonomy service not available"
    agent = getattr(executor, "agent", None)
    if agent is None:
        return "ERROR: No executor context available"
    aid, err = _target_agent(executor, agent_id)
    if err:
        return f"ERROR: {err}"
    act = (action or "").strip().lower()
    if act not in ("start", "stop", "status"):
        return f"ERROR: invalid action {action!r} (use start, stop or status)"
    subject = "Autonomous mode" if aid == agent.id else f"Agent '{aid}': autonomous mode"
    if executor.stores.agents.get(aid) is None:
        return f"ERROR: agent '{aid}' not found"
    if act != "status":
        # Never stops the wake in progress: during a self-check that is the
        # turn calling this tool.
        check = _tasks.set_introspection(aid, act == "start")
        if check is None or not check.get("enabled"):
            return f"OK: {subject} is OFF."
        return f"OK: {subject} is ON. Next self-check: {_when_summary(check)}."
    st = _autonomy.status().get(aid) or {}
    check = _tasks.introspection(aid) or {}
    on = check.get("enabled", False)
    lines = [f"{subject}: {'ON' if on else 'OFF'}"
             + (f" (self-check cron {check.get('cron')})" if on and check.get("cron") else "")]
    lines.append(f"Runs tasks on its own: {'YES' if st.get('live') else 'NO'}"
                 f" (state: {st.get('state', 'disabled')})")
    if st.get("last_wake"):
        lines.append(f"Last wake: {st['last_wake']} -> {st.get('last_result') or '?'}"
                     + (f" ({st['last_error']})" if st.get("last_error") else ""))
    if st.get("next_wake"):
        lines.append(f"Next scheduled wake: {st['next_wake']}")
    lines.append(f"Scheduled tasks: {st.get('tasks', 0)} "
                 f"({st.get('due_tasks', 0)} due now); "
                 f"wakes in the last hour: {st.get('wakes_last_hour', 0)}")
    return "\n".join(lines)


_CRON_HINT = ("Examples: '*/20 * * * *' = every 20 minutes, '0 9 * * 1' = "
              "Mondays at 09:00, '30 7 * * 1-5' = weekdays at 07:30.")

# Every rejection of an add/update opens with this. Measured twice with a small
# local model: handed a plain "ERROR: ...", it abandoned the call and told the
# user the task was scheduled — the one outcome worse than failing, because the
# user then waits for something that will never happen. The error has to say
# that NOTHING exists yet and that the fix is to call again now.
_NOT_SCHEDULED = "ERROR: nothing was scheduled (no task exists yet)."
_RETRY_NOW = ("Call manage_tasks again with the correction in THIS turn — do not "
              "tell the user it is scheduled until a call succeeds and returns a "
              "task id.")


def _when_summary(data: dict) -> str:
    """The human half of a confirmation: an ISO timestamp alone reads as
    correct even when it is a day off."""
    nxt = data.get("next_at")
    if not nxt:
        return "no future run scheduled"
    try:
        dt = datetime.fromisoformat(nxt)
    except ValueError:
        return nxt
    delta = dt - app_config.now_local()
    mins = int(delta.total_seconds() // 60)
    if mins < 60:
        rel = f"in {max(0, mins)} min"
    elif mins < 60 * 24:
        rel = f"in {mins // 60}h{mins % 60:02d}"
    else:
        rel = f"in {delta.days} days"
    return f"{dt.strftime('%a %d %b %H:%M')} ({rel})"


def _task_what(t: dict) -> str:
    """What a task does, as manage_tasks names it."""
    what = t.get("prompt", "")
    if t.get("kind") == INTROSPECTION:
        # Named, or the model takes the empty prompt for a broken task.
        what = "self-check" + (f": {what}" if what else "")
    if t.get("check"):
        what = f"[check: {task_check.describe(TaskCheck(**t['check']))}] {what}".strip()
    return what


def task_line(t: dict, due_now: bool = False) -> str:
    """One task as manage_tasks lists it and the self-check wake shows it."""
    when = f"cron {t['cron']}" if t.get("cron") else "once"
    what = _task_what(t)
    # The task the current wake was handed. Its stored `last_run` is the
    # PREVIOUS occurrence of a recurring task, and reported here as-is it reads
    # as this run's outcome: shown "last run 07:31: acted — Task completed:
    # Sent a heart image", the 17:01 wake sent the confirmation again and drew
    # nothing. Neither field is true of the run in progress, so neither is shown.
    if due_now:
        return (f"- {t['id']} | RUNNING NOW — this is the wake that must carry "
                f"it out, nothing has been done for it yet | {when} | {what}")
    # Spelled out, not raw ISO: handed "2026-08-03" the model narrated it to the
    # user as "Saturday 3 August" (it is a Monday). It cannot do calendar
    # arithmetic, so it must not be asked to.
    nxt = (_when_summary(t) if t.get("next_at")
           else ("done" if not t.get("enabled", True) else "not scheduled"))
    line = f"- {t['id']} | next: {nxt} | {when} | {what}"
    if t.get("last_run"):
        line += (f"\n    last run {t['last_run']}: {t.get('last_result') or '?'}"
                 + (f" — {t['last_reply']}" if t.get("last_reply") else ""))
    return line


async def manage_tasks_handler(
    action: str = "", prompt: str = "", cron: str = "", in_s=None, at: str = "",
    task_id: str = "", agent_id: str = "", check=None, executor=None, _tasks=None,
    **kwargs,
) -> str:
    """List/add/update/delete scheduled tasks — the caller's own by default.

    Scoped to the caller unless it holds ``schedule_others``, in which case
    ``agent_id`` selects another agent from the set the schema offered (see
    _target_agent); without the grant that parameter does not exist in the schema
    and is refused here too. ``_tasks`` is bound at registration time
    (functools.partial), never by the model.

    ``check`` (Task.check) is kept as given on update; an object with no tool
    removes it."""
    if _tasks is None:
        return "ERROR: task store not available"
    agent = getattr(executor, "agent", None)
    if agent is None:
        return "ERROR: No executor context available"
    act = (action or "").strip().lower()
    if act not in ("list", "add", "update", "delete"):
        return f"ERROR: invalid action {action!r} (use list, add, update or delete)"
    aid, err = _target_agent(executor, agent_id)
    if err:
        # add/update must fail with the "nothing was scheduled" opener like every
        # other rejection, or the model reports success it never got.
        return (f"{_NOT_SCHEDULED} {err} {_RETRY_NOW}"
                if act in ("add", "update") else f"ERROR: {err}")
    mine = aid == agent.id
    # Whose tasks these are, in the second or third person: told "your tasks" for
    # someone else's list, the model relays it to the user as its own schedule.
    owner = "Your" if mine else f"Agent '{aid}': its"
    doer = "your future self" if mine else f"agent '{aid}'"
    holder = "you have" if mine else f"agent '{aid}' has"
    # A task of a disabled agent never runs, and nothing in the chat says so.
    # From the STORE, not from executor.agent, which was loaded when the turn
    # started.
    stopped = not (executor.stores.agents.get(aid) or {}).get("enabled", True)
    off_note = ("you are disabled" if mine else f"agent '{aid}' is disabled") + \
        ", so none of these tasks will run until the user enables " + \
        ("you" if mine else "it") + " again."

    if act == "list":
        rows = _tasks.list_all(aid)
        if not rows:
            if mine:
                return ("You have no scheduled tasks. Use action 'add' with a prompt "
                        "and either in_s (one-off) or cron (recurring) to create one.")
            return (f"Agent '{aid}' has no scheduled tasks. Use action 'add' with "
                    f"agent_id '{aid}', a prompt and either in_s (one-off) or cron "
                    "(recurring) to create one.")
        head = f"{owner} scheduled tasks ({len(rows)}):"
        if stopped:
            head += f" NOTE: {off_note}"
        # Only the caller's OWN due tasks: another agent's wake is not this turn.
        due = set(getattr(executor, "due_task_ids", None) or ()) if mine else set()
        return head + "\n" + "\n".join(
            task_line(t, t.get("id") in due) for t in rows)

    # -- the task being changed must exist and belong to the target agent
    current = None
    if act in ("update", "delete"):
        if not (task_id or "").strip():
            return f"ERROR: 'task_id' is required for {act} (use action 'list' to see the ids)"
        current = _tasks.get(task_id.strip())
        # A background job is a delegation in flight, not a task: listing
        # never shows one, so an id that names one is as unknown as any other.
        if current is None or current.get("agent_id") != aid or current.get("job"):
            return (f"ERROR: {holder} no task with id {task_id!r} "
                    "(use action 'list'"
                    + ("" if mine else f" with agent_id '{aid}'") + ")")

    if act == "delete":
        _tasks.delete(current["id"])
        return f"Task {current['id']} cancelled ({_task_what(current)})."

    # -- add / update share the schedule parsing
    schedule: dict = {}
    if (cron or "").strip():
        try:
            cron_parser.parse(cron.strip())
        except ValueError as e:
            return (f"{_NOT_SCHEDULED} Invalid cron expression: {e}. "
                    f"{_CRON_HINT} {_RETRY_NOW}")
        schedule = {"cron": cron.strip(), "at": ""}
    elif (at or "").strip():
        try:
            when = datetime.fromisoformat(at.strip())
        except ValueError:
            return (f"{_NOT_SCHEDULED} 'at' must be an ISO timestamp "
                    f"(e.g. 2026-07-30T18:15), got: {at!r}. {_RETRY_NOW}")
        if when.tzinfo:
            # With an offset it names one instant: stored in the naive
            # installation clock like everything else.
            when = when.astimezone(app_config.now_in_timezone().tzinfo).replace(tzinfo=None)
        # A past 'at' is almost always a hallucinated clock: the model has no
        # reliable "now" and reuses a time it saw earlier in the conversation
        # (observed: it echoed the 16:23 from its own previous reply at 16:42).
        # Left alone the task is due on the spot, so it fires immediately
        # instead of when asked — while the reply the user reads still promises
        # the later time. Refuse, and hand back the real clock so the retry can
        # be right. The tolerance covers minute-rounding and skew.
        now = app_config.now_local()
        if when < now - timedelta(seconds=90):
            return (f"{_NOT_SCHEDULED} 'at' is in the past "
                    f"({when.isoformat(timespec='minutes')}); it is now "
                    f"{now.isoformat(timespec='seconds')}. Pass a future timestamp, "
                    f"or use in_s for a delay relative to now. {_RETRY_NOW}")
        schedule = {"at": when.isoformat(timespec="seconds"), "cron": ""}
    elif in_s is not None:
        try:
            seconds = max(0, int(in_s))
        except (TypeError, ValueError):
            return (f"{_NOT_SCHEDULED} 'in_s' must be a number of seconds, "
                    f"got: {in_s!r}. {_RETRY_NOW}")
        due = app_config.now_local() + timedelta(seconds=seconds)
        schedule = {"at": due.isoformat(timespec="seconds"), "cron": ""}
    elif act == "add":
        return (f"{_NOT_SCHEDULED} No schedule given: pass in_s (a delay in "
                f"seconds), at (an ISO timestamp) or cron (recurring). "
                f"{_CRON_HINT} {_RETRY_NOW}")

    # A skill only the user may start (disable-model-invocation) is not the
    # prompt of a task a model writes: the wake would start it for the model.
    invoked = skills.invocation(prompt or "")
    if invoked and not all(s.model_invocable for s in invoked.skills):
        return (f"{_NOT_SCHEDULED} /{invoked.skills[0].id} can be started only "
                "by the user, not by a task you schedule.")
    if act == "add":
        if not (prompt or "").strip() and not check:
            # Observed: the model put the task's NAME in task_id and left prompt
            # empty. Name the parameter it actually needs, and show the shape.
            return (f"{_NOT_SCHEDULED} The 'prompt' parameter is missing: it is "
                    f"the instruction {doer} will be given (task_id is "
                    "not a name, it identifies an EXISTING task). Example: "
                    "action='add', prompt='check the disk space', "
                    f"cron='0 9 * * 1'. {_RETRY_NOW}")
        data = {"id": _tasks.new_id(), "agent_id": aid, "prompt": (prompt or "").strip(),
                "source": "agent", **schedule}
    else:
        data = {**current, **schedule, "enabled": True}
        if (prompt or "").strip():
            data["prompt"] = prompt.strip()
    if check is not None:
        data["check"] = check

    try:
        task = Task(**data)
    except ValueError as e:
        return f"{_NOT_SCHEDULED} {e} {_RETRY_NOW}"
    refused = task_check.problem(
        task.check, (executor.stores.agents.get(aid) or {}).get("tools", []),
        executor.tool_registry)
    if refused:
        return f"{_NOT_SCHEDULED} Invalid check: {refused}. {_RETRY_NOW}"
    saved = _tasks.save(task)
    verb = "created" if act == "add" else "updated"
    out = f"Task {saved['id']} {verb}"
    if not mine:
        # Named in the confirmation, not only in the call: this line is what the
        # model repeats to the user, and "task created" for someone else's agent
        # reads as its own.
        out += f" for agent '{aid}'"
    out += f": {_task_what(saved)}\nNext run: {_when_summary(saved)}"
    if saved.get("cron"):
        out += f" (recurring, cron {saved['cron']})"
    if stopped:
        out += f"\nNOTE: {off_note}"
    return out
