/* The pieces of an agent's pages. Both pages share the heading and the pill
 * row: the form (pages/agents/edit.js) is the first six pills, one component
 * that keeps its draft across them; the last is what the agent remembers
 * (pages/agents/memory.js), a page of its own. The rest are the form's own
 * fields that hold no draft (pickers, the reach table, Wake now): here so the
 * page keeps only its state and its tabs.
 */

/** The pills of an agent. The form reads its tab off these addresses, so a
 *  pill added here is a tab the form must draw.
 *  @param {string} id
 *  @returns {TabItem[]} */
function agentTabs(id) {
    const base = '#/agents/edit/' + encodeURIComponent(id);
    return [
        [base, 'agents.tabGeneral', 'bi-person-vcard'],
        [base + '/tools', 'agents.tools', 'bi-tools'],
        [base + '/memory', 'agents.memory', 'bi-journal-text'],
        [base + '/delegation', 'agents.tabDelegation', 'bi-diagram-3'],
        [base + '/messages', 'agents.messagingTools', 'bi-send'],
        [base + '/autonomy', 'agents.tabAutonomy', 'bi-alarm'],
        ['#/agents/memory/' + encodeURIComponent(id), 'agents.tabRemembers', 'bi-archive'],
    ];
}

/** An agent's picture and name, the heading of its pages. With `onPick` the
 *  picture is also the button that changes it: a file input inside it.
 *  @param {{ name: string, src: string, onPick?: (event: Event) => void }} props */
function AgentTitle({ name, src, onPick }) {
    const picture = html`<img class="agent-avatar agent-avatar-lg" src=${src} alt="" />`;
    return html`<span class="d-flex align-items-center gap-3">
        ${onPick ? html`<label class="agent-avatar-pick" title=${i18n('agents.avatarHint')}>
            ${picture}<i class="bi bi-camera"></i>
            <input type="file" class="visually-hidden" accept="image/*" aria-label=${i18n('agents.avatarChange')} onChange=${onPick} />
        </label>` : picture}
        <span class="text-break">${name}</span>
    </span>`;
}

// A label from i18n, else the tool's own name: a tool added to a box later
// has no translation yet.
const toolText = (prefix, tool, fallback) => {
    const key = `${prefix}.${tool.id}`;
    return i18n(key) === key ? fallback || '' : i18n(key);
};

const Warn = ({ when, children }) => when ? html`<div class="form-text text-warning-emphasis">
    <i class="bi bi-exclamation-triangle"></i> ${children}</div>` : null;

/** A capability: one line with its switch, and its fields once it is on. */
function Capability({ icon, label, hint, on, onToggle, children, advanced, changed }) {
    return html`<${Section} advanced=${advanced} changed=${changed}>
        <label class="form-check form-switch mb-0">
            <input class="form-check-input" type="checkbox" checked=${on} onChange=${e => onToggle(e.target.checked)} />
            <span class="form-check-label h5"><i class=${'bi ' + icon}></i> ${label}</span>
        </label>
        <div class="form-text mb-2">${hint}</div>
        ${on && children}
    <//>`;
}

/** The tools of the list, by folder and by MCP server. A group's "all"
 *  grants `group/*` and supersedes its single tools. A grant whose tool no
 *  longer exists stays listed and ticked, so saving cannot drop it unseen. */
function ToolPicker({ tools, mcpStatus, picked, onChange }) {
    const has = grant => picked.includes(grant);
    const toggle = (grant, on, members = []) => onChange(on ? [...picked.filter(id => !members.includes(id)), grant]
                                                             : picked.filter(id => id !== grant));
    /** @param {string} grant
     *  @param {Child} label
     *  @param {{ members?: string[], disabled?: boolean, cls?: string }} [how] */
    const check = (grant, label, { members, disabled, cls = '' } = {}) => html`<label class=${'form-check ' + cls} key=${grant}>
        <input class="form-check-input" type="checkbox" checked=${has(grant)} disabled=${disabled}
               onChange=${e => toggle(grant, e.target.checked, members)} />
        <span class="form-check-label">${label}</span>
    </label>`;
    const local = tools.filter(tool => tool.source !== 'mcp');
    const offered = local.filter(tool => !HIDDEN_IDS.includes(tool.id) && !['memory', ...BOXED].includes(tool.category));
    const groups = {};
    offered.filter(tool => tool.category).forEach(tool => (groups['cat:' + tool.category] ||= []).push(tool));
    Object.keys(mcpStatus || {}).forEach(server => { groups['mcp:' + server] ||= []; });
    tools.filter(tool => tool.source === 'mcp').forEach(tool => (groups['mcp:' + tool.mcp.server] ||= []).push(tool));
    const wildcard = key => key.startsWith('mcp:') ? key + '/*' : key.slice(4) + '/*';
    const known = new Set([...tools.map(tool => tool.id), ...local.filter(tool => tool.category).map(tool => tool.category + '/*'),
                           ...Object.keys(groups).map(wildcard)]);
    const orphans = picked.filter(grant => !known.has(grant));
    return html`
        ${offered.filter(tool => !tool.category).map(tool => check(tool.id, html`<strong>${tool.name}</strong> <small class="text-secondary">(${tool.id})</small>`))}
        ${Object.keys(groups).sort().map(key => {
            const all = wildcard(key);
            const members = groups[key].map(tool => tool.id);
            const state = (mcpStatus || {})[key.slice(4)]?.state;
            return html`<div class="tool-group" key=${key}>
                ${check(all, html`<i class=${'bi ' + (key.startsWith('mcp:') ? 'bi-plugin' : 'bi-folder2-open')}></i> <strong>${key.slice(4)}</strong>
                    <small class="text-secondary"> ${i18n(key.startsWith('mcp:') ? 'agents.mcpAllTools' : 'agents.catAllTools')}</small>
                    ${state === 'error' && html`<${Badge} tone="danger" title=${mcpStatus[key.slice(4)].last_error}>${i18n('mcp.stateError')}<//>`}
                    ${state === 'disabled' && html`<${Badge}>${i18n('mcp.stateDisabled')}<//>`}`, { members })}
                ${members.length > 10 && html`<div class="form-text text-warning-emphasis ms-4">${i18n('agents.mcpManyTools', { n: members.length })}</div>`}
                ${!members.length && html`<div class="form-text ms-4">${i18n('agents.mcpNoTools')}</div>`}
                ${groups[key].map(tool => check(tool.id, html`${tool.name} <small class="text-secondary">(${tool.id})</small>`,
                                                { disabled: has(all), cls: 'ms-4' }))}
            </div>`;
        })}
        ${orphans.length > 0 && html`<div class="tool-group"><div class="form-text">${i18n('agents.toolsMissing')}</div>
            ${orphans.map(grant => check(grant, html`<span class="text-secondary">${grant}</span>`))}</div>`}`;
}

/** The tools of one box (messaging, autonomy, self-management), one switch each. */
function BoxedTools({ tools, picked, onChange }) {
    return tools.map(tool => html`<${Switch} key=${tool.id} label=${toolText('agents.toolLabel', tool, tool.name)}
        hint=${toolText('agents.toolHint', tool, tool.description)} checked=${picked.includes(tool.id)}
        onChange=${on => onChange(on ? [...picked, tool.id] : picked.filter(id => id !== tool.id))} />`);
}

/** Who the agent's messages reach, and through which bot: computed by the
 *  connectors plugin with the code a real send runs. The reply goes to the
 *  bot's agent, which may be another one: hence "answered by". */
function ReachTable({ rows, agentId }) {
    if (!rows.length) return null;
    return html`<div class="small text-secondary mt-3 mb-1">${i18n('agents.reachTitle')}</div>
        <div class="table-responsive"><table class="table table-sm small mb-1">
            <thead><tr><th>${i18n('agents.reachContact')}</th><th>${i18n('agents.reachBot')}</th><th>${i18n('agents.reachAnswers')}</th></tr></thead>
            <tbody>${rows.map(row => html`<tr><td>${row.contact}</td>${row.bot_id
                ? html`<td>${row.bot_name} <span class="text-secondary">(${row.channel})</span></td>
                       <td class=${row.answered_by && row.answered_by !== agentId ? 'text-warning-emphasis' : ''}>${row.answered_by || '—'}</td>`
                : html`<td colspan="2" class="text-warning-emphasis"><i class="bi bi-exclamation-triangle"></i>
                       ${row.undecided.length ? i18n('agents.reachUndecided', { bots: row.undecided.join(', ') }) : i18n('agents.reachNoBot')}</td>`}</tr>`)}
            </tbody>
        </table></div>
        <div class="form-text">${i18n('agents.reachHint')}</div>`;
}

/** The Device channels that give the agent their tools. The grant is made in
 *  the channel; shown here so the agent's page says all it can use. Nothing
 *  without the connectors plugin. */
function DeviceChannels({ devices }) {
    if (!devices) return null;
    return html`<div class="form-text mb-3"><i class="bi bi-motherboard"></i> ${devices.length
        ? html`${i18n('agents.deviceChannels')} ${devices.map((device, index) => html`${index ? ', ' : ''}<a href=${`#/connectors/edit/${encodeURIComponent(device.id)}`}>${device.name}</a>${device.enabled ? '' : ` (${i18n('mcp.stateDisabled')})`}`)}.`
        : i18n('agents.deviceChannelsNone')} <a href="#/connectors">${i18n('agents.deviceChannelsManage')}</a></div>`;
}

/** "Wake now", and how the last wake went. Works with Live off: it is how an
 *  agent is tried before it is let run by itself. */
function WakeNow({ id, initial }) {
    const [status, setStatus] = useState(initial);
    const [running, setRunning] = useState(false);
    const alive = useRef(true);
    useEffect(() => () => { alive.current = false; }, []);
    const wake = async () => {
        setRunning(true);
        try {
            await App.api('POST', `/autonomy/${encodeURIComponent(id)}/wake`);
            App.toast(i18n('agents.wakeTriggered'));
        } catch (error) {
            setRunning(false);
            return App.toast(error.message, 'danger');
        }
        // The turn runs in the background: ask until it is over.
        const started = Date.now();
        const poll = async () => {
            if (!alive.current) return;
            const now = await App.api('GET', '/autonomy/status').then(all => all[id], () => null);
            if ((now && now.state !== 'running') || Date.now() - started > 15 * 60 * 1000) {
                setStatus(now);
                return setRunning(false);
            }
            setTimeout(poll, 3000);
        };
        setTimeout(poll, 2000);
    };
    const line = running ? i18n('agents.wakeRunning') : status ? [agentStateLabel(status.state), ...wakeSummary(status)].join(' · ') : '';
    return html`<div class="mb-3">
        <div class="d-flex flex-wrap gap-2 align-items-center">
            <button type="button" class="btn btn-outline-primary" disabled=${running} onClick=${wake}>
                <i class="bi bi-lightning-charge"></i> ${i18n('agents.wakeNow')}</button>
            <span class="small text-secondary">${line}</span>
        </div>
        <div class="form-text">${i18n('agents.wakeNowHint')}</div>
    </div>`;
}

/** The agent's tasks, and the "Autonomous" switch: its self-check task. It is
 *  a task and not a field of the agent, so the form writes it after the agent
 *  (PUT /autonomy/{id}/introspection), on Save like everything else. */
function AgentTasks({ id, tasks, autonomous, onToggle }) {
    return html`<div class="mb-3">
        <${Switch} label=${i18n('agents.autonomous')} hint=${i18n('agents.autonomousHelp')} checked=${autonomous} onChange=${onToggle} />
        ${tasks.map(task => html`<div class=${'d-flex flex-wrap gap-2 small' + (task.enabled ? '' : ' opacity-50')} key=${task.id}>
            <a href=${'#/tasks/edit/' + encodeURIComponent(task.id)}>${taskTitle(task)}</a>
            <span class="text-secondary">${describeSchedule(task)}</span>
            <span class="text-secondary ms-auto">${task.enabled ? formatWhen(task.next_at) : i18n('tasks.disabled')}</span>
        </div>`)}
        <${Warn} when=${!tasks.length}>${i18n('agents.tasksEmpty')}<//>
        <div class="form-text">${i18n('agents.tasksHint')}</div>
        <div class="d-flex gap-2 mt-2">
            <a href=${'#/tasks/edit?agent=' + encodeURIComponent(id)} class="btn btn-outline-primary"><i class="bi bi-plus-lg"></i> ${i18n('agents.tasksAdd')}</a>
            <a href="#/tasks" class="btn btn-outline-secondary">${i18n('agents.tasksManage')}</a>
        </div>
    </div>`;
}

/** The skills an agent can have pinned: the others are only listed while
 *  pinned, flagged.
 *  @param {any[]} skills */
const usableSkills = skills => skills.filter(skill => skill.enabled && skill.valid);

/** Pinned skills (Agent.skills). A pinned id that no longer resolves stays,
 *  ticked, so it goes away only when unticked; one too large to pin, or that
 *  only the user starts, can be unpinned but not pinned. */
function SkillPicker({ skills, pinned, onChange }) {
    const usable = usableSkills(skills);
    const known = new Set(usable.map(skill => skill.id));
    const toggle = (id, on) => onChange(on ? [...pinned, id] : pinned.filter(other => other !== id));
    const box = (id, label, hint, disabled) => html`<label class="form-check" key=${id}>
        <input class="form-check-input" type="checkbox" checked=${pinned.includes(id)} disabled=${disabled}
               onChange=${e => toggle(id, e.target.checked)} />
        <span class="form-check-label">${label}</span>${hint && html`<div class="form-text mt-0">${hint}</div>`}
    </label>`;
    if (!usable.length && !pinned.length) return html`<div class="text-secondary small">${i18n('agents.noSkills')}</div>`;
    return html`
        ${usable.map(skill => box(skill.id, html`<strong>${skill.id}</strong>
            ${skill.origin === 'custom' && html`<${Badge}>${i18n('agents.skillUser')}<//>`}
            ${!skill.pinnable && html`<${Badge} tone="warning">${i18n(skill.model_invocable ? 'agents.skillTooLarge' : 'skills.userOnly')}<//>`}`,
            skill.description + (skill.tools.length ? ' · ' + i18n('agents.skillNeedsTools', { tools: skill.tools.join(', ') }) : ''),
            !skill.pinnable && !pinned.includes(skill.id)))}
        ${pinned.filter(id => !known.has(id)).map(id => box(id, html`<span class="text-secondary">${id}</span>
            <${Badge} tone="danger">${i18n('agents.skillNotFound')}<//>`))}`;
}

/** What is picked, as labels, and the whole list behind a button: the tools
 *  and the pinned skills, two lists that run long.
 *  @param {{ labels: Child[], empty: string, choose: string, children?: Child }} props */
function Picked({ labels, empty, choose, children }) {
    return html`<div class="mb-3">
        <div class="d-flex flex-wrap gap-1 mb-2">
            ${labels.length ? labels : html`<span class="text-secondary small">${empty}</span>`}
        </div>
        <details class="tool-picker">
            <summary class="btn btn-outline-secondary">${choose}</summary>
            <div class="inset mt-2">${children}</div>
        </details>
    </div>`;
}
