/* #/agents — the agents, one row each. An agent shipped with the app that is
 * not installed (deleted, or new in this version) keeps a row of its own, with
 * Import as its only action. A package from another install is brought in at
 * the bottom.
 */
'use strict';

const STATE_STYLES = { running: 'text-bg-primary', idle: 'text-bg-success', retrying: 'text-bg-warning',
                       error: 'text-bg-danger', rate_limited: 'text-bg-warning' };

/** The autonomy state in words. */
const agentStateLabel = state => {
    const key = { running: 'agents.stateRunning', idle: 'agents.stateIdle', retrying: 'agents.stateRetrying',
                  error: 'agents.stateError', rate_limited: 'agents.stateRateLimited', disabled: 'agents.stateDisabled' }[state];
    return key ? i18n(key) : state;
};

/** Last wake, next wake (or retry, during the error backoff) and how many
 *  tasks are due: the list's badge and the form's status line say the same. */
function wakeSummary(status) {
    if (!status) return [];
    // During the backoff next_wake is the due task's own time, already past:
    // retry_after is what really decides the next attempt.
    const retrying = status.retry_after && status.retry_after > new Date().toISOString().slice(0, 19);
    return [
        status.last_wake && `${i18n('agents.lastWake')}: ${status.last_wake} (${status.last_result || '—'})`,
        retrying ? `${i18n('agents.nextRetry')}: ${status.retry_after}` : status.next_wake && `${i18n('agents.nextWake')}: ${status.next_wake}`,
        status.tasks && i18n('agents.scheduledTasks', { n: status.tasks }),
    ].filter(Boolean);
}

/** Every badge the list can show, as [style, icon, label]: a row and the
 *  legend draw it from here, so the two cannot disagree. A live agent's
 *  colour follows its autonomy state. */
const AGENT_BADGES = {
    live: ['text-bg-success', 'bi-broadcast', 'agents.liveBadge'],
    autonomous: ['text-bg-info', 'bi-lightbulb', 'agents.autonomousBadge'],
    disabled: ['text-bg-secondary', '', 'agents.disabled'],
    modified: ['text-bg-warning', '', 'agents.statusModified'],
    sandbox: ['text-bg-light border', 'bi-shield-lock', 'agents.sandboxBadge'],
    folderMissing: ['text-bg-danger', 'bi-folder-x', 'agents.folderMissingBadge'],
    skillWarning: ['text-bg-danger', 'bi-journal-x', 'agents.skillWarningBadge'],
};

const agentBadge = (kind, { style, title, suffix = '' } = {}) => {
    const [base, icon, label] = AGENT_BADGES[kind];
    return html` <span class=${'badge fw-normal ' + (style || base)} title=${title}>
        ${icon && html`<i class=${'bi ' + icon}></i> `}${i18n(label)}${suffix}</span>`;
};

// The functions below stay local to this block.
{
function BadgeLegend() {
    return html`<${Section} closed icon="bi-info-circle" title=${i18n('agents.legend')}>
        <ul class="list-unstyled mb-0">${Object.keys(AGENT_BADGES).map(kind => html`
            <li class="mb-2" key=${kind}>${agentBadge(kind)} <span class="small">${i18n('agents.legend_' + kind)}</span></li>`)}
        </ul>
    <//>`;
}

function ImportPackage() {
    const [todo, setTodo] = useState(null);
    const send = async (file, overwrite) => {
        const answer = await fetch(App.apiUrl('/agents/import' + (overwrite ? '?overwrite=true' : '')), {
            method: 'POST', body: file, headers: { 'Content-Type': 'application/gzip', ...App.authHeaders() },
        });
        const text = await answer.text();
        if (answer.status === 409 && !overwrite) {
            let what = text;
            try { what = JSON.parse(text).detail.conflicts.join(', '); } catch (error) { /* the raw text then */ }
            return await confirmDialog({ text: i18n('agents.importConflict', { what }), action: i18n('agents.import') })
                ? send(file, true) : null;
        }
        if (!answer.ok) throw new Error(App.errorText(text) || `HTTP ${answer.status}`);
        return JSON.parse(text);
    };
    const pick = async event => {
        const file = event.target.files[0];
        event.target.value = '';   // the same file can be picked again after a fix
        if (!file) return;
        try {
            const result = await send(file, false);
            if (!result) return;
            App.toast(i18n('agents.imported', { id: result.agent_id }));
            // What the package could not bring: the agent will not work until
            // it is there, so it is listed and not left to be discovered.
            const missing = [
                result.missing_model && i18n('agents.importNoModel', { model: result.missing_model }),
                result.external_tools.length && i18n('agents.importMcp', { tools: result.external_tools.join(', ') }),
                (result.missing_skills || []).length && i18n('agents.importSkills', { skills: result.missing_skills.join(', ') }),
                ...Object.entries(result.missing_settings).map(([tool, keys]) => i18n('agents.importSecrets', { tool, keys: keys.join(', ') })),
            ].filter(Boolean);
            if (missing.length) setTodo({ id: result.agent_id, missing });
            else location.hash = `#/agents/edit/${encodeURIComponent(result.agent_id)}`;
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    return html`<${Section} closed icon="bi-box-arrow-in-down" title=${i18n('agents.importPackage')} open=${!!todo}>
        <p class="form-text mt-0">${i18n('agents.importHint')}</p>
        <input type="file" class="form-control" accept=".gz,.tgz,application/gzip" aria-label=${i18n('agents.importPackage')} onChange=${pick} />
        ${todo && html`<div class="alert alert-warning mt-3 mb-0">${i18n('agents.importTodo')}
            <ul class="mb-2">${todo.missing.map(line => html`<li>${line}</li>`)}</ul>
            <a href=${'#/agents/edit/' + encodeURIComponent(todo.id)}>${i18n('common.edit')}</a></div>`}
    <//>`;
}

function Agents() {
    const [agents, reloadAgents] = useApi('/agents');
    const [native, reloadNative] = useApi('/agents/native');
    const [status] = useApi('/autonomy/status');
    const reload = () => { reloadAgents(); reloadNative(); };

    const run = async (call, done) => {
        try {
            await call();
            App.toast(i18n(done));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    const put = (agent, patch, done) => run(() => App.api('PUT', `/agents/${encodeURIComponent(agent.id)}`, { ...agent, ...patch }), done);
    const importNative = (id, overwrite) => run(() => App.api('POST', `/agents/native/${encodeURIComponent(id)}/import`, { overwrite }),
                                                overwrite ? 'agents.reimported' : 'agents.imported');

    const nativeById = Object.fromEntries((native || []).map(entry => [entry.id, entry]));
    const row = agent => {
        const modified = nativeById[agent.id]?.modified;
        const state = (status || {})[agent.id]?.state || 'idle';
        const href = `#/agents/edit/${encodeURIComponent(agent.id)}`;
        const tools = (agent.tools || []).length;
        return {
            key: agent.id, href, title: App.agentName(agent), group: 'installed',
            lead: html`<img class="agent-avatar me-2" src=${App.avatarUrl(agent)} alt="" />`,
            detail: [agent.id, !agent.model_id || agent.model_id === 'default' ? i18n('agents.modelBadgeDefault') : agent.model_id,
                     tools === 1 ? i18n('agents.toolsBadgeOne') : i18n('agents.toolsBadge', { count: tools }),
                     I18n.native(agent.description)].filter(Boolean).join(' · '),
            badges: html`
                ${agent.live && agentBadge('live', { style: STATE_STYLES[state] || 'text-bg-secondary',
                    title: wakeSummary((status || {})[agent.id]).join(' · '),
                    suffix: state !== 'idle' ? ': ' + agentStateLabel(state) : '' })}
                ${agent.autonomous_on && agentBadge('autonomous')}
                ${agent.enabled === false && agentBadge('disabled')}
                ${modified && agentBadge('modified')}
                ${agent.sandbox && agentBadge('sandbox')}
                ${agent.folder_missing && agentBadge('folderMissing', { title: agent.folder.path })}
                ${(agent.skill_warnings || []).length > 0 && agentBadge('skillWarning', { title: skillWarningText(agent.skill_warnings) })}`,
            actions: [
                { label: i18n('agents.chat'), icon: 'bi-chat-dots', onClick: () => { location.hash = `#/chat/${encodeURIComponent(agent.id)}`; } },
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                { label: i18n('agents.preview'), icon: 'bi-diagram-3', onClick: () => showAgentPreview(agent, agents) },
                { label: i18n('agents.memory'), icon: 'bi-journal-text', onClick: () => { location.hash = `#/agents/memory/${encodeURIComponent(agent.id)}`; } },
                { label: i18n('agents.clone'), icon: 'bi-copy', onClick: () => { location.hash = `#/agents/edit?from=${encodeURIComponent(agent.id)}`; } },
                { label: i18n('agents.exportPackage'), icon: 'bi-box-arrow-up', onClick: () => exportAgent(agent.id) },
                { label: i18n(agent.autonomous_on ? 'agents.autonomousStop' : 'agents.autonomousStart'), icon: 'bi-lightbulb',
                  onClick: () => run(() => App.api('PUT', `/autonomy/${encodeURIComponent(agent.id)}/introspection`, { enabled: !agent.autonomous_on }),
                                     agent.autonomous_on ? 'agents.autonomousOff' : 'agents.autonomousOn') },
                { label: i18n(agent.enabled === false ? 'common.enable' : 'common.disable'), icon: agent.enabled === false ? 'bi-check-lg' : 'bi-pause',
                  onClick: () => put(agent, { enabled: agent.enabled === false }, 'agents.saved') },
                modified && { label: i18n('agents.reset'), icon: 'bi-arrow-counterclockwise', onClick: async () =>
                    await confirmDialog({ text: i18n('agents.confirmReset'), action: i18n('agents.reset') }) && importNative(agent.id, true) },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: async () =>
                    await confirmDialog({ text: i18n('agents.confirmDelete', { name: App.agentName(agent) }), action: i18n('common.delete'), danger: true })
                    && run(() => App.api('DELETE', `/agents/${encodeURIComponent(agent.id)}`), 'agents.deleted') },
            ],
        };
    };
    const missing = entry => ({
        key: 'native-' + entry.id, title: App.agentName(entry), group: 'missing',
        detail: [entry.id, entry.model_id, I18n.native(entry.description)].filter(Boolean).join(' · '),
        actions: [{ label: i18n('agents.import'), icon: 'bi-download', onClick: () => importNative(entry.id, false) }],
    });

    const absent = (native || []).filter(entry => !entry.installed);
    const rows = agents === undefined ? undefined : (agents || []).map(row).concat(absent.map(missing));
    return html`
        <${List} icon="bi-cpu" title=${i18n('agents.title')} add=${{ href: '#/agents/edit', label: i18n('agents.new') }}
                 rows=${rows} empty=${i18n('agents.empty')}
                 groups=${absent.length ? [['installed', i18n('agents.sectionInstalled')],
                                           ['missing', i18n('agents.sectionMissing'), i18n('agents.missingHint')]] : undefined} />
        <div class="mt-4"><${BadgeLegend} /></div>
        <div class="mt-3"><${ImportPackage} /></div>`;
}

Pages.define(Agents);
}

/** Why a pinned skill does not reach the agent, one sentence per skill. */
function skillWarningText(warnings) {
    return warnings.map(warning => i18n(`agents.skillWarn_${warning.reason}`,
        { id: warning.id, tools: (warning.tools || []).join(', ') })).join(' · ');
}
