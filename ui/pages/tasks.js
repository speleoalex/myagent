/* #/tasks — what the agents do on their own, and when. */
'use strict';   // keeps the functions below local to this block
{
function Tasks() {
    const [tasks, reload, failed] = useApi('/tasks');
    const [agents] = useApi('/agents');
    // A run started here, or by the scheduler, is followed until it ends.
    useInterval(reload, (tasks || []).some(task => task.running_since) ? 4000 : 0);

    const request = async (method, path, body) => {
        try {
            return await App.api(method, path, body);
        } catch (error) {
            App.toast(error.message, 'danger');
        } finally {
            reload();
        }
    };
    const runNow = async task => {
        const answer = await request('POST', `/tasks/${encodeURIComponent(task.id)}/run`);
        if (!answer) return;
        const key = !answer.agent_enabled ? 'tasks.runAgentDisabled' : answer.started === false ? 'tasks.runAfterCurrent' : 'tasks.runQueued';
        App.toast(i18n(key), key === 'tasks.runQueued' ? 'success' : 'warning');
    };
    const remove = async task => {
        if (await confirmDialog({ text: i18n('tasks.confirmDelete', { prompt: taskTitle(task) }), action: i18n('common.delete'), danger: true })) {
            await request('DELETE', `/tasks/${encodeURIComponent(task.id)}`);
        }
    };

    const byId = Object.fromEntries((agents || []).map(agent => [agent.id, agent]));
    const row = task => {
        const agent = byId[task.agent_id];
        // A disabled agent can hold tasks; nothing will run them.
        const asleep = agent && agent.enabled === false;
        const href = `#/tasks/edit/${encodeURIComponent(task.id)}`;
        // The list is a timetable: the next run is a column of its own, a
        // paused task says so in its place. A one-shot already run has none.
        const next = task.enabled && whenParts(task.next_at);
        return {
            key: task.id, href, title: taskTitle(task),
            lead: html`<span class=${'task-when' + (next && !asleep ? '' : ' task-when-off')}>
                ${next ? html`<strong>${next.time}</strong><span>${next.day}</span>`
                    : task.enabled ? html`<strong>—</strong>`
                    : html`<strong><i class="bi bi-pause-fill"></i></strong><span>${i18n('tasks.disabled')}</span>`}</span>`,
            detail: [agent ? App.agentName(agent) : task.agent_id, describeSchedule(task)].filter(Boolean).join(' · '),
            badges: html`
                ${asleep && html`<${Badge} tone="warning" title=${i18n('tasks.agentDisabledHint')}>${i18n('tasks.agentDisabled')}<//>`}
                <${RunResult} result=${task.last_result} when=${task.last_run} reply=${task.last_reply}
                              running=${task.running_since} />`,
            actions: [
                { label: i18n('tasks.runNow'), icon: 'bi-play', onClick: () => runNow(task) },
                { label: i18n(task.enabled ? 'common.disable' : 'common.enable'), icon: task.enabled ? 'bi-pause' : 'bi-check-lg',
                  onClick: () => request('PUT', `/tasks/${encodeURIComponent(task.id)}`, { ...task, enabled: !task.enabled }) },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(task) },
            ],
        };
    };

    return html`<${List} oneLine icon="bi-alarm" title=${i18n('tasks.title')} add=${{ href: '#/tasks/edit', label: i18n('tasks.add') }}
        rows=${tasks === undefined ? undefined : (tasks || []).map(row)} empty=${i18n('tasks.empty')} error=${failed?.message}
        hint=${i18n('tasks.intro')} />`;
}

Pages.define(Tasks);
}
