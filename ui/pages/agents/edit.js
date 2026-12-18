/* #/agents/edit/<id> edits an agent, #/agents/edit creates one, and
 * #/agents/edit?from=<id> starts from a copy of another.
 *
 * One page, in the order an agent is thought out: what it is (name, model,
 * prompt), which tools it holds, then one box per capability, each with its
 * switch: off, the box is a single line. What only matters for tuning sits
 * under Advanced at the bottom.
 *
 * Some tools are not picked from the list, because a switch of this form
 * stands for them: memory (memory/*), delegation (call_agent with
 * recall_delegation, which reads what call_agent fills). Others are picked in
 * the box where they mean something: messaging, autonomy, self-management.
 * activate_tools is added by the server itself and is never offered.
 */
'use strict';   // keeps the functions below local to this block
{
// Below this many tool calls per turn an agent with tasks is warned: the chat-sized
// default cuts a scheduled job short (one wake of cerca-lavoro used 45).
const LIVE_MIN_TOOL_CALLS = 10;
const DELEGATION_TOOLS = ['call_agent', 'recall_delegation'];
const HIDDEN_IDS = [...DELEGATION_TOOLS, 'activate_tools'];
// Moved out of the list into their own box. Never stored as `group/*`: a
// wildcard grows with the folder, and a tool added to self_management later
// must not reach an agent nobody gave it to.
const BOXED = ['messaging', 'autonomy', 'self_management'];
const AUTO_DEFAULTS = { max_wakes_per_hour: 12, max_consecutive_errors: 5, wake_timeout_s: 600, notify_to: '' };
const NEW_AGENT = {
    id: '', name: '', description: '', model_id: 'default', system_prompt: '', tools: [], skills: [], folder: null,
    lazy_tools: false, sandbox: false, device_tools: false, sticky_tools_share: 10, date_in_prompt: false, time_in_prompt: false, timezone: '',
    max_iterations: 10, max_tool_calls: 5, temperature: 0.7, response_temperature: null, reasoning: null, enabled: true,
    // A new agent delegates to nobody until told to.
    callable: true, callable_agents: [], memory_enabled: false, memory_threshold: 4000, memory_share: 15,
    history_share: 35, schedule_others: false, background_jobs: false, autonomous: null,
};

/** A picked file as a square PNG data URI, 256 px a side: one size for every
 *  avatar, and a payload the upload endpoint accepts. Centre-cropped (cover),
 *  never squashed; going through a canvas is also what turns an SVG or an
 *  exotic format into the PNG the server takes. */
async function squarePng(file, size = 256) {
    const image = await createImageBitmap(file);
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size;
    const scale = Math.max(size / image.width, size / image.height);
    const w = image.width * scale, h = image.height * scale;
    canvas.getContext('2d').drawImage(image, (size - w) / 2, (size - h) / 2, w, h);
    image.close?.();
    return canvas.toDataURL('image/png');
}

/** The stored agent as the form edits it. */
function toForm(agent, tools) {
    const ids = category => tools.filter(tool => tool.category === category).map(tool => tool.id);
    // A boxed group stored as a wildcard is opened into its tools: each of
    // them is a separate choice in its box.
    const grants = (agent.tools || []).flatMap(grant => BOXED.includes(grant.slice(0, -2)) && grant.endsWith('/*') ? ids(grant.slice(0, -2)) : [grant]);
    const memory = ['memory/*', ...ids('memory')];
    const callable = agent.callable_agents || ['*'];
    return {
        ...NEW_AGENT, ...agent,
        model_id: agent.model_id || 'default',
        picked: [...new Set(grants.filter(grant => !HIDDEN_IDS.includes(grant) && !memory.includes(grant)))],
        // Read off the grant, not off callable_agents: that list defaults to
        // ["*"] and an agent file may omit it.
        delegate: grants.includes('call_agent'),
        callableAll: callable.includes('*'), callableList: callable.filter(id => id !== '*'),
        folderOn: !!agent.folder?.path, folderPath: agent.folder?.path || '',
        auto: { ...AUTO_DEFAULTS, ...agent.autonomous },
    };
}

/** The form as the server stores it. */
function toAgent(form) {
    const { picked, delegate, callableAll, callableList, folderOn, folderPath, auto, folder_missing, skill_warnings, live, autonomous_on, ...agent } = form;
    const autoDefault = Object.keys(AUTO_DEFAULTS).every(key => auto[key] === AUTO_DEFAULTS[key]);
    const tools = [...new Set([...picked, ...(form.memory_enabled ? ['memory/*'] : []), ...(delegate ? DELEGATION_TOOLS : [])])];
    return {
        ...agent, id: form.id.trim(), name: form.name.trim(), description: form.description.trim(), timezone: form.timezone.trim(),
        tools,
        // A round usually carries one tool call: fewer rounds than calls would
        // leave part of the budget unusable, and the server refuses the pair.
        max_iterations: tools.length && form.max_iterations < form.max_tool_calls ? form.max_tool_calls : form.max_iterations,
        callable_agents: callableAll ? ['*'] : callableList,
        folder: folderOn && folderPath.trim() ? { ...form.folder, path: folderPath.trim(), index_ocr: !!form.folder?.index_ocr } : null,
        // null = every autonomy setting at its default.
        autonomous: autoDefault ? null : { ...auto, notify_to: auto.notify_to.trim() },
    };
}

// The sliders: their sentences, ends and steps.
function agentSpecs() {
    const F = rangeFormat;
    const K = 'agents.f.';
    const room = (pct, c) => c.room ? ' ' + i18n(K + 'share.room', { model: c.room.model_name, window: formatTokens(c.room.window),
                                                                     n: F.tokens(Math.floor(c.room.fit * pct / 100)) }) : '';
    return {
        max_iterations: {
            int: true, dflt: 10, min: 1, max: 50, steps: [1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 50],
            label: i18n('agents.maxIterations'), help: i18n(K + 'maxiter.help'), fmt: F.int,
            describe: (v, c) => {
                const text = i18n(K + (v <= 1 ? 'maxiter.b.one' : v <= 3 ? 'maxiter.b.low' : v <= 10 ? 'maxiter.b.mid' : 'maxiter.b.high'), { n: F.int(v) });
                if (!c.toolCount || v >= c.maxTools) return { text, warn: v <= 1 };
                return { text: text + ' ' + i18n(K + 'maxiter.b.shadowed', { n: F.int(v), m: F.int(c.maxTools) }), warn: true };
            },
        },
        max_tool_calls: {
            int: true, dflt: 5, min: 1, max: 50, steps: [1, 2, 3, 5, 8, 12, 20, 30, 50],
            label: i18n('agents.maxToolCalls'), help: i18n(K + 'maxtools.help'), fmt: F.int,
            describe: v => i18n(K + (v <= 1 ? 'maxtools.b.one' : v <= 5 ? 'maxtools.b.low' : v <= 12 ? 'maxtools.b.mid' : 'maxtools.b.high'), { n: F.int(v) }),
        },
        temperature: {
            dflt: 0.7, min: 0, max: 2, step: 0.05, label: i18n('agents.temperature'), hint: i18n('agents.temperatureHint'),
            help: i18n(K + 'temp.help'), fmt: v => F.num(v),
            describe: v => v === 0 ? i18n(K + 'temp.b.zero')
                : v > 1.2 ? { text: i18n(K + 'temp.b.wild', { v: F.num(v) }), warn: true }
                : i18n(K + (v <= 0.3 ? 'temp.b.low' : v <= 0.8 ? 'temp.b.mid' : 'temp.b.high'), { v: F.num(v) }),
        },
        // null = the temperature above, then the model's, then the provider's.
        response_temperature: {
            nullable: true, fallback: 0.4, dflt: 0.4, min: 0, max: 2, step: 0.05,
            label: i18n('agents.respTemperature'), hint: i18n('agents.respTemperatureHint'), toggle: i18n(K + 'respTemp.toggle'),
            help: i18n(K + 'respTemp.help'), fmt: v => F.num(v),
            fmtOff: c => i18n(K + 'respTemp.badgeOff', { v: F.num(c.temp) }),
            describeOff: c => ({ text: i18n(K + 'respTemp.b.off', { v: F.num(c.temp) }), muted: true }),
            // A model that calls tools as text gets this on every reply after
            // the first results; a native tool caller sees it only in the
            // final answer.
            describe: (v, c) => i18n(K + (v <= 0.3 ? 'respTemp.b.low' : v <= 0.7 ? 'respTemp.b.mid' : 'respTemp.b.high'), { v: F.num(v) })
                + (c.model ? ' ' + i18n(K + (c.model.text_tools ? 'respTemp.noteText' : 'respTemp.noteNative'), { model: c.model.name }) : ''),
        },
        memory_threshold: {
            int: true, dflt: 4000, min: 200, max: 64000, steps: [1000, 2000, 3000, 4000, 6000, 8000, 12000, 16000, 24000, 32000, 48000, 64000],
            label: i18n('agents.memoryThreshold'), help: i18n(K + 'memthreshold.help'), fmt: F.tokens,
            describe: (v, c) => {
                // The same rule as AgentExecutor.compaction_threshold.
                const quota = c.room && Math.floor(c.room.fit * c.histShare / 100);
                if (quota && quota < v) {
                    return i18n(K + 'memthreshold.b.byShare', { model: c.room.model_name, window: formatTokens(c.room.window), q: F.tokens(quota), v: F.tokens(v) });
                }
                const args = { v: F.tokens(v), half: F.tokens(Math.max(1, Math.floor(v / 2))) };
                return v > 24000 ? { text: i18n(K + 'memthreshold.b.huge', args), warn: true }
                    : i18n(K + (v <= 2000 ? 'memthreshold.b.low' : v <= 8000 ? 'memthreshold.b.mid' : 'memthreshold.b.high'), args);
            },
        },
        memory_share: {
            int: true, dflt: 15, min: 0, max: 60, step: 5, label: i18n('agents.memoryShare'), help: i18n(K + 'memshare.help'),
            fmt: v => F.int(v) + ' %',
            describe: (v, c) => v === 0 ? { text: i18n(K + 'memshare.b.zero'), warn: true } : i18n(K + 'memshare.b.on', { v: F.int(v) }) + room(v, c),
        },
        history_share: {
            int: true, dflt: 35, min: 5, max: 80, step: 5, label: i18n('agents.historyShare'), help: i18n(K + 'histshare.help'),
            fmt: v => F.int(v) + ' %',
            describe: (v, c) => {
                const sum = v + (c.memoryOn ? c.memShare : 0);
                return sum > 70 ? { text: i18n(K + 'histshare.b.crowded', { sum: F.int(sum), rest: F.int(100 - sum) }), warn: true }
                    : i18n(K + 'histshare.b.on', { v: F.int(v) }) + room(v, c);
            },
        },
        sticky_tools_share: {
            int: true, dflt: 10, min: 0, max: 50, step: 5, label: i18n('agents.stickyShare'), help: i18n(K + 'stickyshare.help'),
            fmt: v => F.int(v) + ' %',
            describe: (v, c) => v === 0 ? { text: i18n(K + 'stickyshare.b.zero'), muted: true } : i18n(K + 'stickyshare.b.on', { v: F.int(v) }) + room(v, c),
        },
        max_wakes_per_hour: {
            int: true, dflt: 12, min: 1, max: 120, steps: [1, 2, 3, 4, 6, 12, 20, 30, 60, 120], label: i18n('agents.autoMaxWakes'),
            help: i18n(K + 'maxwakes.help'), fmt: F.perHour,
            // The ceiling, i.e. the shortest interval a recurring task can keep.
            describe: v => i18n(K + 'maxwakes.b.cap', { n: F.int(v), r: F.seconds(Math.ceil(3600 / v)) }),
        },
        max_consecutive_errors: {
            // 0 would pause on the first failure, so the slider starts at 1; a
            // stored 0 is still shown, with a sentence that says so.
            int: true, dflt: 5, min: 1, max: 20, steps: [1, 2, 3, 5, 8, 10, 20], label: i18n('agents.autoMaxErrors'),
            help: i18n(K + 'maxerrors.help'), fmt: F.int,
            describe: v => v <= 0 ? { text: i18n(K + 'maxerrors.b.zero'), warn: true }
                : i18n(K + (v === 1 ? 'maxerrors.b.one' : v <= 5 ? 'maxerrors.b.mid' : 'maxerrors.b.high'), { n: F.int(v) }),
        },
        wake_timeout_s: {
            int: true, dflt: 600, min: 30, max: 3600, steps: [60, 120, 300, 600, 900, 1800, 3600], label: i18n('agents.autoTimeout'),
            help: i18n(K + 'timeout.help'), fmt: F.seconds,
            describe: (v, c) => v < 600 ? { text: i18n(K + 'timeout.b.low', { v: F.seconds(v), it: F.int(c.maxIter) }), warn: true }
                : v <= 1800 ? i18n(K + 'timeout.b.mid', { v: F.seconds(v) }) : i18n(K + 'timeout.b.high', { v: F.seconds(v), e: F.int(c.maxErrors) }),
        },
    };
}

// A label from i18n, else the tool's own name: a tool added to a box later
// has no translation yet.
const toolText = (prefix, tool, fallback) => {
    const key = `${prefix}.${tool.id}`;
    return i18n(key) === key ? fallback || '' : i18n(key);
};

/** Why a shipped name or description reads in English here and translated
 *  everywhere else (I18n.native): the field holds what the model reads. */
const nativeHint = text => {
    const shown = I18n.native(text);
    return shown !== text && i18n('agents.nativeTextHint', { text: shown });
};

const Warn = ({ when, children }) => when ? html`<div class="form-text text-warning-emphasis">
    <i class="bi bi-exclamation-triangle"></i> ${children}</div>` : null;

/** A capability: one line with its switch, and its fields once it is on.
 *  `always` is shown whether it is on or not. */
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
                    ${state === 'error' && html` <span class="badge text-bg-danger" title=${mcpStatus[key.slice(4)].last_error}>${i18n('mcp.stateError')}</span>`}
                    ${state === 'disabled' && html` <span class="badge text-bg-secondary">${i18n('mcp.stateDisabled')}</span>`}`, { members })}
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

/** The agent's tasks, and the "Autonomous" switch: its self-check task,
 *  switched at once (PUT /autonomy/{id}/introspection), not on Save, because
 *  it is a task and not a field of the agent. */
function AgentTasks({ id, tasks, onChange }) {
    if (!id) return html`<div class="form-text mb-3">${i18n('agents.tasksSaveFirst')}</div>`;
    const autonomous = tasks.some(task => task.kind === 'introspection' && task.enabled);
    const toggle = async enabled => {
        try {
            await App.api('PUT', `/autonomy/${encodeURIComponent(id)}/introspection`, { enabled });
            App.toast(i18n(enabled ? 'agents.autonomousOn' : 'agents.autonomousOff'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        onChange();
    };
    return html`<div class="mb-3">
        <${Switch} label=${i18n('agents.autonomous')} hint=${i18n('agents.autonomousHelp')} checked=${autonomous} onChange=${toggle} />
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

/** Pinned skills (Agent.skills). A pinned id that no longer resolves stays,
 *  ticked, so it goes away only when unticked; one too large to pin, or that
 *  only the user starts, can be unpinned but not pinned. */
function SkillPicker({ skills, pinned, onChange }) {
    const usable = skills.filter(skill => skill.enabled && skill.valid);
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
            ${skill.origin === 'custom' && html` <span class="badge text-bg-secondary">${i18n('agents.skillUser')}</span>`}
            ${!skill.pinnable && html` <span class="badge text-bg-warning">${i18n(skill.model_invocable
                ? 'agents.skillTooLarge' : 'skills.userOnly')}</span>`}`,
            skill.description + (skill.tools.length ? ' · ' + i18n('agents.skillNeedsTools', { tools: skill.tools.join(', ') }) : ''),
            !skill.pinnable && !pinned.includes(skill.id)))}
        ${pinned.filter(id => !known.has(id)).map(id => box(id, html`<span class="text-secondary">${id}</span>
            <span class="badge text-bg-danger">${i18n('agents.skillNotFound')}</span>`))}`;
}

function AgentEdit({ args, query }) {
    const [id] = args;
    const from = !id && query.from;
    const [data, setData] = useState();
    const [form, setForm] = useState();
    const [room, setRoom] = useState(null);
    // A picture picked before the agent exists: there is no id to upload it
    // to yet, so it waits here and goes up right after the create.
    const [pending, setPending] = useState('');
    const set = patch => setForm(current => ({ ...current, ...(typeof patch === 'function' ? patch(current) : patch) }));
    const setAuto = patch => set(current => ({ auto: { ...current.auto, ...patch } }));

    useEffect(() => {
        const get = (path, fallback) => App.api('GET', path).catch(() => fallback);
        // Asked only when the plugin is loaded: without it the routes do not
        // exist, and every form opening would log a 404.
        const connectors = path => App.plugin('connectors').then(plugin => plugin?.loaded ? App.api('GET', path) : null).catch(() => null);
        Promise.all([
            id ? App.api('GET', `/agents/${encodeURIComponent(id)}`) : null,
            get('/models', []), get('/tools', []), get('/agents', []), get('/autonomy/status', {}), get('/mcp/status', {}),
            id ? get(`/tasks?agent_id=${encodeURIComponent(id)}`, []) : [], get('/skills', []), id ? get('/agents/native', []) : [], get('/system/sandbox', null),
            connectors(`/connectors/reach?agent_id=${encodeURIComponent(id || '')}`), connectors('/connectors/contacts'),
            connectors(`/connectors/devices?agent_id=${encodeURIComponent(id || '')}`),
        ]).then(([stored, models, tools, agents, status, mcpStatus, tasks, skills, native, sandbox, reach, contacts, devices]) => {
            let agent = stored || NEW_AGENT;
            if (from) {
                // A copy starts with no name and no task: the original's tasks
                // stay with it like its memory, all keyed by the agent id.
                const source = agents.find(other => other.id === from);
                if (source) agent = { ...source, id: '', name: '' };
                else App.toast(i18n('agents.notFound'), 'danger');
            }
            const loaded = toForm(agent, tools);
            loaded.max_iterations = toAgent(loaded).max_iterations;
            setData({ stored: agent, baseline: JSON.stringify(toAgent(loaded)), models, tools, agents, status, mcpStatus, tasks, skills, sandbox,
                      avatar: agent.avatar || '',
                      modified: native.some(entry => entry.id === id && entry.modified),
                      reach: Array.isArray(reach) ? reach : null, contacts: Array.isArray(contacts) ? contacts : [],
                      devices: Array.isArray(devices) ? devices : null });
            setForm(loaded);
        }, () => {
            App.toast(i18n('agents.notFound'), 'danger');
            location.hash = '#/agents';
        });
    }, [id, from]);

    // What the model leaves to the messages with these tools: the shares are
    // percentages of it. Asked again only when the model or the tools change.
    const payload = form && toAgent(form);
    const roomKey = payload ? payload.model_id + '|' + [...payload.tools].sort().join(',') : '';
    useEffect(() => {
        if (!payload) return;
        let current = true;
        App.api('POST', '/agents/context-preview', { model_id: payload.model_id, tools: payload.tools })
            .then(answer => current && setRoom(answer), () => current && setRoom(null));
        return () => { current = false; };
    }, [roomKey]);
    if (!form) return html`<div class="spinner-border spinner-border-sm"></div>`;

    const { stored, models, tools, agents, mcpStatus, skills, sandbox, reach, contacts, devices } = data;
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/agents';
    };
    const save = async () => {
        try {
            if (id) await App.api('PUT', `/agents/${encodeURIComponent(id)}`, payload);
            else {
                await App.api('POST', '/agents', payload);
                // The agent exists now: the picture picked while it did not
                // goes up here. Its failure must not block leaving — the agent
                // was created, and a second Save would create another.
                if (pending) await App.api('PUT', `/agents/${encodeURIComponent(payload.id)}/avatar`, { data: pending })
                    .catch(error => App.toast(i18n('agents.avatarNotSaved', { error: error.message }), 'danger'));
            }
            App.toast(i18n('agents.saved'));
            leave();
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const pickAvatar = async event => {
        const file = event.target.files?.[0];
        event.target.value = '';  // the same file picked twice must fire again
        if (!file) return;
        let dataUri;
        try {
            dataUri = await squarePng(file);
        } catch {
            return App.toast(i18n('agents.avatarBadType'), 'danger');
        }
        if (!id) return setPending(dataUri);
        try {
            const saved = await App.api('PUT', `/agents/${encodeURIComponent(id)}/avatar`, { data: dataUri });
            setData(current => ({ ...current, avatar: saved.avatar }));
            App.toast(i18n('agents.avatarSaved'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const clearAvatar = async () => {
        setPending('');
        if (!id) return;
        try {
            const saved = await App.api('DELETE', `/agents/${encodeURIComponent(id)}/avatar`);
            setData(current => ({ ...current, avatar: saved.avatar }));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const confirmed = (text, action, danger) => confirmDialog({ text, action, danger });
    const remove = async () => await confirmed(i18n('agents.confirmDelete', { name: stored.name }), i18n('common.delete'), true)
        && App.api('DELETE', `/agents/${encodeURIComponent(id)}`).then(() => { App.toast(i18n('agents.deleted')); leave(); },
                                                                       error => App.toast(error.message, 'danger'));
    const reset = async () => await confirmed(i18n('agents.confirmReset'), i18n('agents.reset'))
        && App.api('POST', `/agents/native/${encodeURIComponent(id)}/import`, { overwrite: true })
            .then(() => { App.toast(i18n('agents.reimported')); leave(); }, error => App.toast(error.message, 'danger'));

    const specs = agentSpecs();
    const byCategory = category => tools.filter(tool => tool.category === category);
    const has = toolId => form.picked.includes(toolId);
    const chatModels = models.filter(model => (model.kind || 'chat') === 'chat');
    const model = models.find(other => other.id === form.model_id) || null;
    // Kept as its own option, not rewritten to the default: the reference
    // is broken, and saving should not hide that.
    const modelMissing = form.model_id !== 'default' && !chatModels.some(other => other.id === form.model_id);
    const ctx = { temp: form.temperature, maxIter: form.max_iterations, maxTools: form.max_tool_calls, toolCount: form.picked.length,
                  maxErrors: form.auto.max_consecutive_errors, memoryOn: form.memory_enabled, memShare: form.memory_share,
                  histShare: form.history_share, model, room };
    const slider = (key, value = form[key], onChange = v => set({ [key]: v })) =>
        html`<${RangeField} spec=${specs[key]} value=${value} onChange=${onChange} ctx=${ctx} />`;
    const autoSlider = key => slider(key, form.auto[key], v => setAuto({ [key]: v }));
    const setPicked = picked => set({ picked });

    // The memory tools come with the switch; saying so when the switch gives
    // them to an agent that had none.
    const memoryIds = byCategory('memory').map(tool => tool.id);
    const hadMemory = (stored.tools || []).some(grant => grant === 'memory/*' || memoryIds.includes(grant));
    const otherAgents = agents.filter(other => other.id !== form.id && other.id !== id);
    const notify = byCategory('messaging').some(tool => tool.id === 'notify_user');
    const autonomyTools = byCategory('autonomy');
    // Live is having an enabled task (TaskStore.is_live), as saved.
    const live = data.tasks.some(task => task.enabled);
    const shown = form.picked.filter(grant => !tools.some(tool => tool.id === grant && BOXED.includes(tool.category)));
    const nameOf = grant => tools.find(tool => tool.id === grant)?.name || grant;

    // notify_to stays free text: a group chat is not in the address book
    // (its id is negative), so names are offered, not imposed.
    // Picking someone to call means delegating.
    const pickCallable = (agentId, on) => set(current => ({
        callableList: on ? [...current.callableList, agentId] : current.callableList.filter(other => other !== agentId),
        delegate: current.delegate || on,
    }));

    const autonomyExtra = html`
        ${id && html`<${WakeNow} id=${id} initial=${data.status[id]} />`}
        ${autonomyTools.length > 0 && html`
            <div class="form-label">${i18n('agents.autoTools')}</div>
            <div class="form-text mt-0 mb-2">${i18n('agents.autoToolsHint')}</div>
            <${BoxedTools} tools=${autonomyTools} picked=${form.picked} onChange=${setPicked} />
            <${Switch} label=${i18n('agents.scheduleOthers')} hint=${i18n('agents.scheduleOthersHelp')}
                       checked=${form.schedule_others} onChange=${schedule_others => set({ schedule_others })} />
            <${Warn} when=${form.schedule_others && !has('manage_tasks') && !has('autonomy_control')}>${i18n('agents.scheduleOthersNoTools')}<//>`}`;

    const title = id ? stored.name || id : i18n(from ? 'agents.cloneTitle' : 'agents.newTitle');
    const autoChanged = Object.keys(AUTO_DEFAULTS).filter(key => key !== 'notify_to' && form.auto[key] !== AUTO_DEFAULTS[key]).length;
    return html`<${FormPage} title=${title} back="#/agents" dirty=${JSON.stringify(payload) !== data.baseline} onSave=${save}
            saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[
                id && { label: i18n('agents.chat'), icon: 'bi-chat-dots', onClick: () => { location.hash = '#/chat/' + encodeURIComponent(id); } },
                { label: i18n('agents.preview'), icon: 'bi-diagram-3',
                  onClick: () => showAgentPreview({ ...payload, id: payload.id || i18n('agents.previewNewId'), name: payload.name || payload.id }, agents, tools) },
                id && { label: i18n('agents.memory'), icon: 'bi-journal-text', onClick: () => { location.hash = '#/agents/memory/' + encodeURIComponent(id); } },
                id && { label: i18n('agents.clone'), icon: 'bi-copy', onClick: () => { location.hash = '#/agents/edit?from=' + encodeURIComponent(id); } },
                id && { label: i18n('agents.exportPackage'), icon: 'bi-box-arrow-up', onClick: () => exportAgent(id) },
                data.modified && { label: i18n('agents.reset'), icon: 'bi-arrow-counterclockwise', onClick: reset },
                id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove },
            ]}>
        ${from && html`<div class="alert alert-info mt-3 mb-0 small"><i class="bi bi-copy"></i> ${i18n('agents.cloneHint', { source: from })}</div>`}

        <${Section}>
            <${Field} label=${i18n('agents.avatar')} hint=${i18n('agents.avatarHint')}>
                <div class="d-flex flex-wrap align-items-center gap-2">
                    <img class="agent-avatar agent-avatar-lg" src=${pending || App.avatarUrl({ id, avatar: data.avatar })} alt="" />
                    <input type="file" class="form-control" accept="image/*" aria-label=${i18n('agents.avatar')}
                           onChange=${pickAvatar} />
                    ${(pending || data.avatar) && html`<button type="button" class="btn btn-outline-danger" onClick=${clearAvatar}>
                        <i class="bi bi-trash"></i> ${i18n('agents.avatarRemove')}</button>`}
                </div>
            <//>
            <${Field} label=${i18n('common.name')} hint=${nativeHint(form.name)}>
                <input type="text" class="form-control" value=${form.name} required
                       onInput=${e => set({ name: e.target.value, ...(!id && { id: App.slugify(e.target.value) }) })} />
            <//>
            <${Field} label=${i18n('common.description')} hint=${nativeHint(form.description)}>
                <input type="text" class="form-control" value=${form.description} onInput=${e => set({ description: e.target.value })} />
            <//>
            <${Field} label=${i18n('agents.model')}>
                <select class="form-select" value=${form.model_id} onChange=${e => set({ model_id: e.target.value })}>
                    <option value="default">${i18n('agents.defaultModel')}</option>
                    ${chatModels.map(other => html`<option value=${other.id}>${localityMark(other)}${other.name} (${other.provider})</option>`)}
                    ${modelMissing && html`<option value=${form.model_id}>${form.model_id} — ${i18n('agents.modelMissing')}</option>`}
                </select>
                <${Warn} when=${modelMissing}>${i18n('agents.modelMissingHint')}<//>
            <//>
            <${Field} label=${i18n('agents.reasoning')} hint=${i18n('agents.reasoningHelp')}>
                <select class="form-select" value=${form.reasoning === null || form.reasoning === undefined ? '' : String(form.reasoning)}
                        onChange=${e => set({ reasoning: e.target.value === '' ? null : e.target.value === 'true' })}>
                    <option value="">${i18n('agents.reasoningModel')}</option>
                    <option value="true">${i18n('agents.reasoningOn')}</option>
                    <option value="false">${i18n('agents.reasoningOff')}</option>
                </select>
            <//>
            <${Field} label=${i18n('agents.systemPrompt')} class="mb-0">
                <textarea class="form-control system-prompt-textarea" rows="8" value=${form.system_prompt}
                          onInput=${e => set({ system_prompt: e.target.value })}></textarea>
            <//>
        <//>

        <${Section} icon="bi-tools" title=${i18n('agents.tools')}>
            <div class="d-flex flex-wrap gap-1 mb-2">
                ${shown.length ? shown.map(grant => html`<span class="badge fw-normal text-bg-secondary">${nameOf(grant)}</span>`)
                               : html`<span class="text-secondary small">${i18n('agents.noToolsPicked')}</span>`}
            </div>
            <details class="tool-picker">
                <summary class="btn btn-outline-secondary">${i18n('agents.chooseTools')}</summary>
                <div class="border rounded p-2 mt-2">
                    <${ToolPicker} tools=${tools} mcpStatus=${mcpStatus} picked=${form.picked} onChange=${setPicked} />
                </div>
            </details>
            <div class="form-text mb-3"><i class="bi bi-magic"></i> ${i18n('agents.toolsManagedElsewhere')}</div>
            <${Switch} label=${i18n('agents.sandbox')} hint=${i18n('agents.sandboxHelp')} checked=${form.sandbox}
                       onChange=${on => set({ sandbox: on })}>
                <${Warn} when=${form.sandbox && sandbox && !sandbox.available}>${i18n('agents.sandboxUnavailable', { reason: sandbox?.reason })}<//>
                <${Warn} when=${form.sandbox && sandbox?.available && !sandbox.api_key}>${i18n('agents.sandboxNoKey')}<//>
            <//>
            <${Switch} label=${i18n('agents.deviceTools')} hint=${i18n('agents.deviceToolsHelp')} checked=${form.device_tools}
                       onChange=${on => set({ device_tools: on })} />
            <${DeviceChannels} devices=${devices} />
        <//>

        <${Capability} icon="bi-folder2-open" label=${i18n('agents.folder')} hint=${i18n('agents.folderHint')}
                       on=${form.folderOn} onToggle=${folderOn => set({ folderOn })}>
            <div class="input-group">
                <input type="text" class="form-control" value=${form.folderPath} placeholder=${i18n('agents.folderPlaceholder')}
                       aria-label=${i18n('agents.folder')} onInput=${e => set({ folderPath: e.target.value })} />
                <button type="button" class="btn btn-outline-secondary" onClick=${async () => {
                        const path = await App.pickFolder(form.folderPath.trim());
                        if (path !== null) set({ folderPath: path });
                    }}><i class="bi bi-folder2-open"></i> ${i18n('settings.workspaceBrowse')}</button>
            </div>
            ${stored.folder_missing && form.folderPath === (stored.folder?.path || '') && html`<div class="form-text text-danger-emphasis">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.folderMissing')}</div>`}
        <//>

        <${Capability} icon="bi-journal-text" label=${i18n('agents.memoryEnabled')} hint=${i18n('agents.memoryHelp')}
                       on=${form.memory_enabled} onToggle=${memory_enabled => set({ memory_enabled })}
                       changed=${['memory_threshold', 'memory_share'].filter(key => form[key] !== specs[key].dflt).length}
                       advanced=${form.memory_enabled && html`${slider('memory_threshold')}${slider('memory_share')}`}>
            <div class=${'form-text ' + (hadMemory ? '' : 'text-warning-emphasis')}>
                <i class=${'bi ' + (hadMemory ? 'bi-magic' : 'bi-exclamation-triangle')}></i>
                ${i18n(hadMemory ? 'agents.memoryToolsDerived' : 'agents.memoryToolsAdded', { tools: memoryIds.join(', ') })}</div>
        <//>

        <${Capability} icon="bi-diagram-3" label=${i18n('agents.canDelegate')} hint=${i18n('agents.canDelegateHelp')}
                       on=${form.delegate} onToggle=${delegate => set({ delegate })} changed=${form.callable ? 0 : 1}
                       advanced=${html`<${Switch} label=${i18n('agents.callable')} hint=${i18n('agents.callableHelp') + ' ' + i18n('agents.callableHint')}
                                                  checked=${form.callable} onChange=${callable => set({ callable })} />`}>
            <div class="form-label">${i18n('agents.callableAgents')}</div>
            <label class="form-check">
                <input class="form-check-input" type="checkbox" checked=${form.callableAll} onChange=${e => set({ callableAll: e.target.checked })} />
                <span class="form-check-label">${i18n('agents.callableAll')}</span>
            </label>
            <div class=${'ms-4 callable-list' + (form.callableAll ? ' opacity-50' : '')}>
                ${otherAgents.map(other => html`<label class="form-check" key=${other.id}>
                    <input class="form-check-input" type="checkbox" disabled=${form.callableAll}
                           checked=${form.callableAll || form.callableList.includes(other.id)} onChange=${e => pickCallable(other.id, e.target.checked)} />
                    <span class="form-check-label"><strong>${other.name}</strong> <small class="text-secondary">(${other.id})</small></span>
                </label>`)}
            </div>
            <${Warn} when=${!form.callableAll && !form.callableList.length}>${i18n('agents.delegateNoTargets')}<//>
            <${Switch} label=${i18n('agents.backgroundJobs')} hint=${i18n('agents.backgroundJobsHelp')}
                       checked=${form.background_jobs} onChange=${background_jobs => set({ background_jobs })} />
        <//>

        ${byCategory('messaging').length > 0 && html`<${Section} icon="bi-send" title=${i18n('agents.messagingTools')}>
            <div class="form-text mt-0 mb-2">${i18n('agents.messagingToolsHint')}</div>
            <${BoxedTools} tools=${byCategory('messaging')} picked=${form.picked} onChange=${setPicked} />
            ${has('notify_user') && html`
                <${Field} label=${i18n('agents.autoTo')} hint=${html`${i18n('agents.autoNotifyHint')} <a href="#/connectors">${i18n('agents.autoBindingManage')}</a>`}>
                    <input type="text" class="form-control" list="notify-to-options" autocomplete="off" value=${form.auto.notify_to}
                           onInput=${e => setAuto({ notify_to: e.target.value })} />
                    <datalist id="notify-to-options">${contacts.map(contact => html`<option value=${contact.name || contact.id} />`)}</datalist>
                <//>
                ${!reach && html`<div class="form-text text-warning-emphasis">${i18n('agents.connectorsUnavailable')}</div>`}
                <${ReachTable} rows=${reach || []} agentId=${id} />
                <${Warn} when=${live && !form.auto.notify_to.trim() && !contacts.length}>${i18n('agents.liveNoTarget')}<//>`}
        <//>`}

        <${Section} id="tasks" icon="bi-alarm" title=${i18n('agents.tasksTitle')} changed=${autoChanged}
                    advanced=${html`${autoSlider('max_wakes_per_hour')}${autoSlider('max_consecutive_errors')}${autoSlider('wake_timeout_s')}`}>
            <${AgentTasks} id=${id} tasks=${data.tasks} onChange=${() => App.api('GET', `/tasks?agent_id=${encodeURIComponent(id)}`)
                .then(tasks => setData(current => ({ ...current, tasks })), () => {})} />
            <${Warn} when=${live && notify && !has('notify_user')}>${i18n('agents.liveNoNotify')}<//>
            <${Warn} when=${live && form.max_tool_calls < LIVE_MIN_TOOL_CALLS}>${i18n('agents.liveSmallBudget', { n: LIVE_MIN_TOOL_CALLS })}<//>
            ${autonomyExtra}
        <//>

        <${Section} closed id="advanced" icon="bi-sliders" title=${i18n('common.advanced')}>
            <${Field} label=${i18n('common.id')} hint=${i18n('agents.idAuto')}>
                <input type="text" class="form-control" value=${form.id} readonly=${!!id} required pattern="[a-z0-9_\\-]+"
                       title=${i18n('agents.idHint')} onInput=${e => set({ id: e.target.value })} />
            <//>
            <${Switch} label=${i18n('agents.enabled')} hint=${i18n('agents.enabledHint')}
                       checked=${form.enabled !== false} onChange=${enabled => set({ enabled })} />
            ${slider('max_tool_calls')}${slider('max_iterations')}${slider('temperature')}${slider('response_temperature')}
            ${slider('history_share')}
            <${Switch} label=${i18n('agents.dateInPrompt')} hint=${i18n('agents.dateInPromptHelp')} checked=${form.date_in_prompt}
                       onChange=${on => set({ date_in_prompt: on, ...(!on && { time_in_prompt: false }) })} />
            ${form.date_in_prompt && html`<div class="ms-4">
                <${Switch} label=${i18n('agents.timeInPrompt')} hint=${i18n('agents.timeInPromptHelp')} checked=${form.time_in_prompt}
                           onChange=${time_in_prompt => set({ time_in_prompt })} />
                <${Field} label=${i18n('agents.timezone')} hint=${i18n('agents.timezoneHelp')}>
                    <input type="text" class="form-control" list="agent-timezones" value=${form.timezone}
                           placeholder=${i18n('agents.timezoneInherit')} onInput=${e => set({ timezone: e.target.value })} />
                    <datalist id="agent-timezones" dangerouslySetInnerHTML=${{ __html: App.timezoneOptions() }}></datalist>
                <//>
            </div>`}
            <${Switch} label=${i18n('agents.lazyTools')} hint=${i18n('agents.lazyToolsHelp')} checked=${form.lazy_tools}
                       onChange=${lazy_tools => set({ lazy_tools })} />
            ${slider('sticky_tools_share')}
            <div class="form-label">${i18n('agents.skills')}</div>
            <div class="form-text mt-0 mb-2">${i18n('agents.skillsHelp')}</div>
            <div class="mb-3"><${SkillPicker} skills=${skills} pinned=${form.skills || []} onChange=${skillIds => set({ skills: skillIds })} /></div>
            ${byCategory('self_management').length > 0 && html`
                <div class="form-label">${i18n('agents.selfTools')}</div>
                <div class="form-text mt-0 mb-2">${i18n('agents.selfToolsHint')}</div>
                <${BoxedTools} tools=${byCategory('self_management')} picked=${form.picked} onChange=${setPicked} />`}
        <//>
    <//>`;
}

Pages.define(AgentEdit);
}
