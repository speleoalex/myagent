/* #/tasks/edit/<id> edits a task; #/tasks/edit adds one, and
 * #/tasks/edit?agent=<id> adds one for that agent. */
'use strict';   // keeps the functions below local to this block
{
const MODES = [['once', 'tasks.modeOnce'], ['minutes', 'tasks.modeMinutes'], ['hours', 'tasks.modeHours'],
               ['daily', 'tasks.modeDaily'], ['weekly', 'tasks.modeWeekly'], ['cron', 'tasks.modeCron']];
const WEEK = [1, 2, 3, 4, 5, 6, 0];

/** The controls of every mode at once, so switching mode and back keeps what
 *  was typed. Filled from the stored task where its mode says so. */
function scheduleControls(task) {
    const { mode, values } = readSchedule(task);
    const time = ['daily', 'weekly'].includes(mode) ? clockTime(values.hh, values.mm) : '09:00';
    return {
        mode, at: (task.at || '').slice(0, 16), cron: task.cron || '', time,
        minutes: mode === 'minutes' ? values.n : 20,
        hours: mode === 'hours' ? values.n : 6, minute: mode === 'hours' ? values.m : 0,
        days: mode === 'weekly' ? values.days : [1],
    };
}

/** The controls as { cron, at }, or { error }. */
function scheduleOf(controls) {
    const [hh, mm] = controls.time.split(':').map(Number);
    switch (controls.mode) {
        case 'once': return { cron: '', at: controls.at };
        case 'cron': return controls.cron.trim() ? { cron: controls.cron.trim(), at: '' } : { error: i18n('tasks.errNoCron') };
        case 'minutes': return { cron: SCHEDULE_PRESETS.minutes.build({ n: controls.minutes || 20 }), at: '' };
        case 'hours': return { cron: SCHEDULE_PRESETS.hours.build({ n: controls.hours || 6, m: controls.minute || 0 }), at: '' };
        case 'daily': return { cron: SCHEDULE_PRESETS.daily.build({ hh, mm }), at: '' };
        default:
            if (!controls.days.length) return { error: i18n('tasks.errNoDays') };
            return { cron: SCHEDULE_PRESETS.weekly.build({ hh, mm, days: [...controls.days].sort() }), at: '' };
    }
}

/** When the schedule will run, from the server's own cron implementation, so
 *  the preview cannot disagree with the scheduler. Asked 300 ms after the last
 *  keystroke: mid-edit every state is invalid. */
function NextRuns({ schedule }) {
    const [answer, setAnswer] = useState(null);
    const cron = schedule.cron;
    useEffect(() => {
        setAnswer(null);
        // Only the field count is checked here: cron semantics stay on the server.
        if (!cron || cron.split(/\s+/).length !== 5) return;
        const timer = setTimeout(() => App.api('GET', `/tasks/preview?cron=${encodeURIComponent(cron)}`)
            .then(result => setAnswer(result), error => setAnswer({ error: error.message })), 300);
        return () => clearTimeout(timer);
    }, [cron]);
    if (schedule.error) return html`<span class="text-danger">${schedule.error}</span>`;
    if (!cron) {
        return schedule.at ? html`${i18n('tasks.willRun')} <strong>${formatWhen(schedule.at)}</strong>`
            : html`<span class="text-secondary">${i18n('tasks.willRunNow')}</span>`;
    }
    if (cron.split(/\s+/).length !== 5) return html`<span class="text-secondary">${i18n('tasks.cronIncomplete')}</span>`;
    if (!answer) return null;
    if (answer.error) return html`<span class="text-danger">${answer.error}</span>`;
    // One line: htm drops whitespace that holds a newline, and the times
    // would stick to the label.
    return html`${i18n('tasks.nextRuns')}: ${answer.next.map((when, index) => html`${index > 0 && ', '}<strong>${formatWhen(when)}</strong>`)}
        <code class="ms-2 text-secondary">${cron}</code>`;
}

function ScheduleField({ controls, set }) {
    const number = (key, min, max) => html`<input type="number" class="form-control" min=${min} max=${max}
        value=${controls[key]} onInput=${e => set({ [key]: parseInt(e.target.value, 10) || 0 })} />`;
    const time = html`<input type="time" class="form-control" value=${controls.time} onInput=${e => set({ time: e.target.value })} />`;
    const toggleDay = day => set({ days: controls.days.includes(day) ? controls.days.filter(d => d !== day) : [...controls.days, day] });
    return html`
        <${Field} label=${i18n('tasks.fieldWhen')}>
            <select class="form-select" value=${controls.mode} onChange=${e => set({ mode: e.target.value })}>
                ${MODES.map(([mode, label]) => html`<option value=${mode}>${i18n(label)}</option>`)}
            </select>
        <//>
        <div class="mb-3">
            ${controls.mode === 'once' && html`
                <input type="datetime-local" class="form-control" value=${controls.at} aria-label=${i18n('tasks.fieldWhen')}
                       onInput=${e => set({ at: e.target.value })} />
                <div class="form-text">${i18n('tasks.onceHelp')}</div>`}
            ${controls.mode === 'minutes' && html`<div class="input-group">
                <span class="input-group-text">${i18n('tasks.every')}</span>${number('minutes', 1, 59)}
                <span class="input-group-text">${i18n('tasks.minutes')}</span></div>`}
            ${controls.mode === 'hours' && html`<div class="input-group">
                <span class="input-group-text">${i18n('tasks.every')}</span>${number('hours', 1, 23)}
                <span class="input-group-text">${i18n('tasks.hoursAtMin')}</span>${number('minute', 0, 59)}</div>`}
            ${controls.mode === 'daily' && time}
            ${controls.mode === 'weekly' && html`
                <div class="d-flex flex-wrap gap-1 mb-2">
                    ${WEEK.map(day => html`<button type="button" aria-pressed=${controls.days.includes(day)}
                        class=${'btn ' + (controls.days.includes(day) ? 'btn-primary' : 'btn-outline-secondary')}
                        onClick=${() => toggleDay(day)}>${i18n(`tasks.day.${day}`)}</button>`)}
                </div>
                ${time}`}
            ${controls.mode === 'cron' && html`
                <input type="text" class="form-control font-monospace" value=${controls.cron} aria-label="cron"
                       placeholder="*/20 * * * *" onInput=${e => set({ cron: e.target.value })} />
                <div class="form-text">${i18n('tasks.cronHelp')}</div>`}
            <div class="small mt-2"><${NextRuns} schedule=${scheduleOf(controls)} /></div>
        </div>`;
}

/** The task's past runs, newest first: the last outcome alone cannot say
 *  whether a recurring task is reliable. */
function Runs({ id }) {
    const [runs, , error] = useApi(`/tasks/${encodeURIComponent(id)}/runs`);
    const wait = pending(runs, error);
    if (wait) return wait;
    if (!runs.length) return html`<p class="text-secondary">${i18n('tasks.runsEmpty')}</p>`;
    // Down a rail, each dot in its outcome's colour: the column of dots is
    // the reliability at a glance.
    return html`<ol class="task-runs small">${runs.map(run => {
        const text = run.error || run.reply || '';
        return html`<li class="task-run" style=${`--run-tone: var(--bs-${RUN_TONES[run.result] || 'secondary'})`}>
            <div class="d-flex flex-wrap gap-2 align-items-center">
                <strong>${formatWhen(run.started)}</strong>
                <${RunResult} result=${run.result} when=${run.started} reply=${text} />
                <span class="text-secondary">${formatDuration(run.duration_s || 0)} · ${i18n('tasks.runsTools', { n: run.tool_calls || 0 })}</span>
                ${run.manual && html`<span class="text-secondary">${i18n('tasks.runManual')}</span>`}
            </div>
            ${run.budget_hit && html`<div class="text-warning-emphasis">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('tasks.budgetHit', { limit: run.budget_hit })}</div>`}
            ${text && html`<div class=${'task-run-text' + (run.error ? ' task-run-error' : '')}>${text}</div>`}
        </li>`;
    })}</ol>`;
}

/** The tool run before the agent is woken (Task.check): one of the agent's
 *  own tools and not an internal one, as the server requires. One it no
 *  longer holds stays listed, so the form never drops it unseen. */
function CheckField({ task, agent, set }) {
    const [tools] = useApi('/tools');
    const grants = agent?.tools || [];
    const usable = (tools || []).filter(tool => !tool.internal
        && (grants.includes(tool.id) || (tool.category && grants.includes(tool.category + '/*'))));
    const current = task.checkTool;
    return html`
        <${Field} label=${i18n('tasks.fieldCheck')} hint=${i18n('tasks.checkHelp')}>
            <select class="form-select" value=${current} onChange=${e => set({ checkTool: e.target.value })}>
                <option value="">${i18n('tasks.checkNone')}</option>
                ${current && !usable.some(tool => tool.id === current) && html`<option value=${current}>${current}</option>`}
                ${usable.map(tool => html`<option value=${tool.id}>${tool.name} (${tool.id})</option>`)}
            </select>
        <//>
        ${current && html`<${Field} label=${i18n('tasks.checkArgs')}>
            <input type="text" class="form-control font-monospace" value=${task.checkArgs} placeholder='{"action": "watch"}'
                   onInput=${e => set({ checkArgs: e.target.value })} />
        <//>`}`;
}

/** The form's check controls as the Task.check the server stores, or { error }. */
function checkOf(task) {
    if (!task.checkTool) return { check: null };
    let args = {};
    try {
        args = task.checkArgs.trim() ? JSON.parse(task.checkArgs) : {};
    } catch {
        return { error: i18n('tasks.errCheckArgs') };
    }
    if (!args || typeof args !== 'object' || Array.isArray(args)) return { error: i18n('tasks.errCheckArgs') };
    return { check: { tool: task.checkTool, args } };
}

function TaskEdit({ args, query }) {
    const [id] = args;
    const [agents] = useApi('/agents');
    const [stored, setStored] = useState();
    const [task, setTask] = useState();
    const [version, stay] = useStay();
    // The skills the prompt may start with /, as the chat's "+" lists them
    // but with nothing lent: a task runs with its agent's own tools.
    const [inject] = useApi(task?.agent_id ? `/chat/inject?lend=false&agent_id=${encodeURIComponent(task.agent_id)}` : null);
    const promptField = useRef();
    const set = patch => setTask(current => ({ ...current, ...patch }));
    const setControls = patch => setTask(current => ({ ...current, controls: { ...current.controls, ...patch } }));
    useLoadedForm({
        id, version, back: '#/tasks',
        load: () => id ? App.api('GET', `/tasks/${encodeURIComponent(id)}`) : { id: '', agent_id: query.agent || '' },
        open: data => {
            const loaded = { agent_id: '', prompt: '', enabled: true, history_runs: 0, source: 'user', ...data };
            loaded.controls = scheduleControls(loaded);
            loaded.checkTool = loaded.check?.tool || '';
            loaded.checkArgs = Object.keys(loaded.check?.args || {}).length ? JSON.stringify(loaded.check.args) : '';
            setStored(loaded);
            setTask(loaded);
        } });
    if (!task || agents === undefined) return html`<${FormPage} loading />`;

    const agent = (agents || []).find(a => a.id === task.agent_id);
    // The agent's self-check: its prompt may stay empty (the default is then
    // asked), and it stays with its agent, which has at most one.
    const selfCheck = task.kind === 'introspection';
    const save = async () => {
        const schedule = scheduleOf(task.controls);
        if (schedule.error) return App.toast(schedule.error, 'danger');
        const check = checkOf(task);
        if (check.error) return App.toast(check.error, 'danger');
        const { controls, checkTool, checkArgs, ...data } = task;
        Object.assign(data, schedule, check, { prompt: task.prompt.trim() });
        try {
            // A new task gets its id from the server.
            const saved = id ? await App.api('PUT', `/tasks/${encodeURIComponent(id)}`, data) : await App.api('POST', '/tasks', data);
            App.toast(i18n('tasks.saved'));
            stay('#/tasks/edit/' + encodeURIComponent(saved.id));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const remove = async () => {
        if (!await confirmDialog({ text: i18n('tasks.confirmDelete', { prompt: taskTitle(stored) }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/tasks/${encodeURIComponent(id)}`);
            App.toast(i18n('tasks.deleted'));
            Pages.unsaved = false;
            location.hash = '#/tasks';
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };

    const advanced = html`<${Field} label=${i18n('tasks.fieldHistory')} hint=${i18n('tasks.historyHelp')}>
        <div class="input-group" style="max-width:16rem">
            <input type="number" class="form-control" min="0" max="10" value=${task.history_runs}
                   onInput=${e => set({ history_runs: Math.max(0, parseInt(e.target.value, 10) || 0) })} />
            <span class="input-group-text">${i18n('tasks.historyUnit')}</span>
        </div>
    <//>
    ${!selfCheck && html`<${CheckField} task=${task} agent=${agent} set=${set} />`}`;
    const promptHelp = selfCheck ? 'tasks.selfCheckPromptHelp' : task.checkTool ? 'tasks.checkPromptHelp' : 'tasks.promptHelp';
    const agentName = agentId => App.agentName((agents || []).find(a => a.id === agentId) || { id: agentId });
    // While the first word is typed after `/`, the matching skills; once one
    // is named, why this task's agent could not run it. The self-check keeps
    // its agent, so it gets neither.
    const typed = !selfCheck && inject && /^\/(\S*)$/.exec(task.prompt);
    const offered = typed ? matchSkills(inject.skills, typed[1]) : [];
    const named = !selfCheck && !offered.length && /^\/(\S+)/.exec(task.prompt);
    const blocked = named && (inject?.skills || []).find(skill => skill.id === named[1].toLowerCase().replace(/_/g, '-')
        && (skill.runs_on || skill.missing.length));
    const pickSkill = async skill => {
        set({ prompt: `/${skill.id} `, ...(skill.runs_on && { agent_id: skill.runs_on }) });
        const path = skill.argument_path ? await pickPathText(skill.argument_path) : null;
        if (path !== null) set({ prompt: `/${skill.id} ${path} ` });
        promptField.current?.focus();
    };
    return html`<${FormPage} title=${selfCheck ? i18n('tasks.selfCheck') : i18n(id ? 'tasks.editTitle' : 'tasks.newTitle')} back="#/tasks"
            dirty=${JSON.stringify(task) !== JSON.stringify(stored)} onSave=${save}
            saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
        <${Section} advanced=${advanced} changed=${(task.history_runs ? 1 : 0) + (task.checkTool ? 1 : 0)}>
            <${Field} label=${i18n('tasks.fieldAgent')}
                      hint=${agent && agent.enabled === false && html`<span class="text-warning-emphasis">
                          <i class="bi bi-exclamation-triangle"></i> ${i18n('tasks.agentDisabledHint')}</span>`}>
                <select class="form-select" value=${task.agent_id} required disabled=${selfCheck} onChange=${e => set({ agent_id: e.target.value })}>
                    <option value="">${i18n('tasks.pickAgent')}</option>
                    ${(agents || []).map(a => html`<option value=${a.id}>${App.agentName(a)}</option>`)}
                </select>
            <//>
            <${Field} label=${i18n('tasks.fieldPrompt')} hint=${i18n(promptHelp)}>
                <textarea ref=${promptField} class="form-control" rows=${selfCheck ? 5 : 3} required=${!selfCheck && !task.checkTool}
                          value=${task.prompt} placeholder=${selfCheck ? task.default_prompt : i18n('tasks.promptPlaceholder')}
                          onInput=${e => set({ prompt: e.target.value })}></textarea>
                ${offered.length > 0 && html`<div class="dropdown-menu show position-static inject-menu w-100 mt-1">
                    <${SkillList} skills=${offered} name=${agentName} onPick=${pickSkill} /></div>`}
                ${blocked && html`<div class="form-text text-warning-emphasis">
                    <i class="bi bi-exclamation-triangle"></i> ${blocked.runs_on ? i18n('tasks.skillOtherAgent', { id: blocked.id, agent: agentName(blocked.runs_on) })
                                      : i18n('tasks.skillMissing', { id: blocked.id, tools: blocked.missing.join(', ') })}</div>`}
            <//>
            <${ScheduleField} controls=${task.controls} set=${setControls} />
            <${Switch} label=${i18n('tasks.fieldEnabled')} checked=${task.enabled} onChange=${on => set({ enabled: on })} />
        <//>
        ${id && html`<${Section} icon="bi-clock-history" title=${i18n('tasks.runsTitle')}><${Runs} id=${id} /><//>`}
    <//>`;
}

Pages.define(TaskEdit);
}
