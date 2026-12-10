/* #/tasks — what the agents do on their own, and when. */
'use strict';   // keeps the functions below local to this block
{
function Tasks() {
    const [tasks, reload] = useApi('/tasks');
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
        const key = !answer.live ? 'tasks.runButNotLive' : answer.started === false ? 'tasks.runAfterCurrent' : 'tasks.runQueued';
        App.toast(i18n(key), key === 'tasks.runQueued' ? 'success' : 'warning');
    };
    const remove = async task => {
        if (await confirmDialog({ text: i18n('tasks.confirmDelete', { prompt: task.prompt }), action: i18n('common.delete'), danger: true })) {
            await request('DELETE', `/tasks/${encodeURIComponent(task.id)}`);
        }
    };

    const byId = Object.fromEntries((agents || []).map(agent => [agent.id, agent]));
    const row = task => {
        const agent = byId[task.agent_id];
        // An agent that is not live can hold tasks; nothing will run them.
        const asleep = agent && !(agent.live && agent.enabled !== false);
        const href = `#/tasks/edit/${encodeURIComponent(task.id)}`;
        return {
            key: task.id, href, title: task.prompt,
            detail: [agent ? agent.name : task.agent_id, describeSchedule(task),
                     task.enabled ? `${i18n('tasks.colNext')} ${formatWhen(task.next_at)}` : ''].filter(Boolean).join(' · '),
            badges: html`
                ${!task.enabled && html` <span class="badge fw-normal text-bg-secondary">${i18n('tasks.disabled')}</span>`}
                ${asleep && html` <span class="badge fw-normal text-bg-warning" title=${i18n('tasks.agentNotLive')}>${i18n('tasks.agentAsleep')}</span>`}
                <${RunResult} result=${task.last_result} when=${task.last_run} reply=${task.last_reply}
                              shared=${task.last_wake_tasks} running=${task.running_since} />`,
            actions: [
                { label: i18n('tasks.runNow'), icon: 'bi-play', onClick: () => runNow(task) },
                { label: i18n(task.enabled ? 'common.disable' : 'common.enable'), icon: task.enabled ? 'bi-pause' : 'bi-check-lg',
                  onClick: () => request('PUT', `/tasks/${encodeURIComponent(task.id)}`, { ...task, enabled: !task.enabled }) },
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(task) },
            ],
        };
    };

    return html`
        <${List} icon="bi-alarm" title=${i18n('tasks.title')} add=${{ href: '#/tasks/edit', label: i18n('tasks.add') }}
                 rows=${tasks === undefined ? undefined : (tasks || []).map(row)} empty=${i18n('tasks.empty')} />
        <p class="form-text mt-3">${i18n('tasks.intro')}</p>`;
}

Pages.define(Tasks);
}
