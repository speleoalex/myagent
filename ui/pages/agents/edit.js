/* #/agents/edit/<id> edits an agent, #/agents/edit creates one, and
 * #/agents/edit?from=<id> starts from a copy of another.
 *
 * An agent has a page per question, like #/settings: General (what it is),
 * then tools, memory, delegation, messages and autonomy under its address.
 * The pills, the heading and the fields that hold no draft are
 * components/agent-page.js. The pages are this one component, which reads
 * the tab off `args`: moving among them keeps the draft (FormPage `home`),
 * and one Save writes the whole agent. A new agent has General only: the
 * tabs live under an id it does not have yet, and a reserved word in the
 * address could be an agent's id too.
 *
 * Some tools are not picked from the list, because a switch of this form
 * stands for them: memory (memory/*), delegation (call_agent with
 * recall_delegation, which reads what call_agent fills). Others are picked in
 * the tab where they mean something: messaging, autonomy, self-management.
 * activate_tools is added by the server itself and is never offered. What the
 * form stores, and its sliders, are lib/agent-form.js.
 */
'use strict';   // keeps the functions below local to this block
{
// Below this many tool calls per turn an agent with tasks is warned: the chat-sized
// default cuts a scheduled job short (one wake of cerca-lavoro used 45).
const LIVE_MIN_TOOL_CALLS = 10;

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

/** Why a shipped name or description reads in English here and translated
 *  everywhere else (I18n.native): the field holds what the model reads. */
const nativeHint = text => {
    const shown = I18n.native(text);
    return shown !== text && i18n('agents.nativeTextHint', { text: shown });
};

function AgentEdit({ args, query }) {
    const [id, ...rest] = args;
    const tab = rest.join('/');
    const from = !id && query.from;
    const [data, setData] = useState();
    const [form, setForm] = useState();
    const [room, setRoom] = useState(null);
    // What Save does besides the agent itself, null = nothing. The picture:
    // a data: URI to upload, '' to remove the stored one. The self-check task
    // on or off.
    const [pending, setPending] = useState(null);
    const [autonomous, setAutonomous] = useState(null);
    const [version, stay] = useStay();
    const set = patch => setForm(current => ({ ...current, ...(typeof patch === 'function' ? patch(current) : patch) }));
    const setAuto = patch => set(current => ({ auto: { ...current.auto, ...patch } }));
    const base = '#/agents/edit' + (id ? '/' + encodeURIComponent(id) : '');
    const here = tab ? base + '/' + tab : base;
    // A tab the agent does not have shows General, and the address says so.
    const known = !id || agentTabs(id).some(([href]) => href === here);
    useEffect(() => { if (!known) location.replace(base); }, [here]);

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
            const loaded = agentToForm(agent, tools);
            loaded.max_iterations = formToAgent(loaded).max_iterations;
            setData({ stored: agent, baseline: JSON.stringify(formToAgent(loaded)), models, tools, agents, status, mcpStatus, tasks, skills, sandbox,
                      // A copy has no picture: the server keeps it under the original's id.
                      avatar: stored?.avatar || '',
                      modified: native.some(entry => entry.id === id && entry.modified),
                      reach: Array.isArray(reach) ? reach : null, contacts: Array.isArray(contacts) ? contacts : [],
                      devices: Array.isArray(devices) ? devices : null });
            setForm(loaded);
        }, () => {
            App.toast(i18n('agents.notFound'), 'danger');
            location.hash = '#/agents';
        });
    }, [id, from, version]);

    // What the model leaves to the messages with these tools: the shares are
    // percentages of it. Asked again only when the model or the tools change.
    const payload = form && formToAgent(form);
    const roomKey = payload ? payload.model_id + '|' + [...payload.tools].sort().join(',') : '';
    useEffect(() => {
        if (!payload) return;
        let current = true;
        App.api('POST', '/agents/context-preview', { model_id: payload.model_id, tools: payload.tools })
            .then(answer => current && setRoom(answer), () => current && setRoom(null));
        return () => { current = false; };
    }, [roomKey]);
    if (!form) return html`<${FormPage} loading />`;

    const { stored, models, tools, agents, mcpStatus, skills, sandbox, reach, contacts, devices } = data;
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/agents';
    };
    const autonomousStored = data.tasks.some(task => task.kind === 'introspection' && task.enabled);
    const autonomousNow = autonomous ?? autonomousStored;
    const save = async () => {
        // The name is asked on General: saved from another tab, an emptied
        // one would reach the server without anybody seeing the field.
        if (!payload.name) {
            App.toast(i18n('agents.nameRequired'), 'danger');
            location.hash = base;
            return;
        }
        const path = `/agents/${encodeURIComponent(payload.id)}`;
        try {
            if (id) await App.api('PUT', path, payload);
            else await App.api('POST', '/agents', payload);
        } catch (error) {
            return App.toast(error.message, 'danger');
        }
        // The agent is stored. What follows says its own failure and does not
        // keep the form on a new agent, where a second Save would create
        // another.
        const also = (call, text) => call.catch(error => App.toast(text(error.message), 'danger'));
        if (pending !== null) {
            await also(pending ? App.api('PUT', path + '/avatar', { data: pending }) : App.api('DELETE', path + '/avatar'),
                       error => i18n('agents.avatarNotSaved', { error }));
        }
        if (autonomousNow !== autonomousStored) {
            await also(App.api('PUT', `/autonomy/${encodeURIComponent(payload.id)}/introspection`, { enabled: autonomousNow }), error => error);
        }
        setPending(null);
        setAutonomous(null);
        App.toast(i18n('agents.saved'));
        // A new agent goes on to its tools, the tab that comes next.
        stay(id ? here : `#/agents/edit/${encodeURIComponent(payload.id)}/tools`);
    };
    const pickAvatar = async event => {
        const file = event.target.files?.[0];
        event.target.value = '';  // the same file picked twice must fire again
        if (!file) return;
        try {
            setPending(await squarePng(file));
        } catch {
            App.toast(i18n('agents.avatarBadType'), 'danger');
        }
    };
    // The picture the form shows: the one picked, or the stored one unless
    // it was removed. Its address takes the id from the same load as the
    // stamp: right after a move to another agent, `id` is already the new one.
    const avatar = pending === null ? data.avatar : '';
    const confirmed = (text, action, danger) => confirmDialog({ text, action, danger });
    const remove = async () => await confirmed(i18n('agents.confirmDelete', { name: stored.name }), i18n('common.delete'), true)
        && App.api('DELETE', `/agents/${encodeURIComponent(id)}`).then(() => { App.toast(i18n('agents.deleted')); leave(); },
                                                                       error => App.toast(error.message, 'danger'));
    const reset = async () => await confirmed(i18n('agents.confirmReset'), i18n('agents.reset'))
        && App.api('POST', `/agents/native/${encodeURIComponent(id)}/import`, { overwrite: true })
            .then(() => { App.toast(i18n('agents.reimported')); stay(here); }, error => App.toast(error.message, 'danger'));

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
    /** A warning's way to the tab of the field that fixes it: the draft stays.
     *  @param {string} slug @param {string} label */
    const fixIn = (slug, label) => html` <a href=${base + '/' + slug} class="text-nowrap">${i18n(label)}<i class="bi bi-arrow-right-short ms-1"></i></a>`;

    // The memory tools come with the switch; saying so when the switch gives
    // them to an agent that had none.
    const memoryIds = byCategory('memory').map(tool => tool.id);
    const hadMemory = (stored.tools || []).some(grant => grant === 'memory/*' || memoryIds.includes(grant));
    const otherAgents = agents.filter(other => other.id !== form.id && other.id !== id);
    const messaging = byCategory('messaging');
    const notify = messaging.some(tool => tool.id === 'notify_user');
    const autonomyTools = byCategory('autonomy');
    const selfTools = byCategory('self_management');
    // Live is having an enabled task (TaskStore.is_live), as saved.
    const live = autonomousNow || data.tasks.some(task => task.enabled && task.kind !== 'introspection');
    const shown = form.picked.filter(grant => !tools.some(tool => tool.id === grant && BOXED.includes(tool.category)));
    const nameOf = grant => tools.find(tool => tool.id === grant)?.name || grant;
    const usable = new Set(usableSkills(skills).map(skill => skill.id));
    const pinned = form.skills || [];

    // notify_to stays free text: a group chat is not in the address book
    // (its id is negative), so names are offered, not imposed.
    // Picking someone to call means delegating.
    const pickCallable = (agentId, on) => set(current => ({
        callableList: on ? [...current.callableList, agentId] : current.callableList.filter(other => other !== agentId),
        delegate: current.delegate || on,
    }));

    // How many values each closed Advanced block holds away from where a new
    // agent starts, so a closed block still says it holds something.
    const changed = (...flags) => flags.filter(Boolean).length;
    const generalChanged = changed(form.enabled === false, form.temperature !== specs.temperature.dflt,
                                   typeof form.response_temperature === 'number', form.date_in_prompt);
    const toolsChanged = changed(form.lazy_tools, form.lazy_tools && form.sticky_tools_share !== specs.sticky_tools_share.dflt,
                                 form.max_tool_calls !== specs.max_tool_calls.dflt, form.max_iterations !== specs.max_iterations.dflt,
                                 ...selfTools.map(tool => has(tool.id)));
    const autoChanged = Object.keys(AUTO_DEFAULTS).filter(key => key !== 'notify_to' && form.auto[key] !== AUTO_DEFAULTS[key]).length;

    // One per pill of agentTabs: only the one shown is drawn.
    const tabs = {
        '': () => html`
            ${from && html`<div class="alert alert-info mt-3 mb-0 small"><i class="bi bi-copy"></i> ${i18n('agents.cloneHint', { source: from })}</div>`}
            <${Section} changed=${generalChanged} advanced=${html`
                    <${Field} label=${i18n('common.id')} hint=${i18n('agents.idAuto')}>
                        <input type="text" class="form-control" value=${form.id} readonly=${!!id} required pattern="[a-z0-9_\\-]+"
                               title=${i18n('agents.idHint')} onInput=${e => set({ id: e.target.value })} />
                    <//>
                    <${Switch} label=${i18n('agents.enabled')} hint=${i18n('agents.enabledHint')}
                               checked=${form.enabled !== false} onChange=${enabled => set({ enabled })} />
                    ${slider('temperature')}${slider('response_temperature')}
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
                    </div>`}`}>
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
                <${Field} label=${i18n('agents.systemPrompt')}>
                    <textarea class="form-control system-prompt-textarea" rows="8" value=${form.system_prompt}
                              onInput=${e => set({ system_prompt: e.target.value })}></textarea>
                <//>
            <//>
            ${!id && html`<p class="form-text"><i class="bi bi-info-circle"></i> ${i18n('agents.configureAfterCreate')}</p>`}`,

        tools: () => html`
            <${Section} icon="bi-tools" title=${i18n('agents.tools')} changed=${toolsChanged} advanced=${html`
                    <${Switch} label=${i18n('agents.lazyTools')} hint=${i18n('agents.lazyToolsHelp')} checked=${form.lazy_tools}
                               onChange=${lazy_tools => set({ lazy_tools })} />
                    ${form.lazy_tools && slider('sticky_tools_share')}
                    ${slider('max_tool_calls')}${slider('max_iterations')}
                    ${selfTools.length > 0 && html`
                        <div class="form-label">${i18n('agents.selfTools')}</div>
                        <div class="form-text mt-0 mb-2">${i18n('agents.selfToolsHint')}</div>
                        <${BoxedTools} tools=${selfTools} picked=${form.picked} onChange=${setPicked} />`}`}>
                <${Picked} labels=${shown.map(grant => html`<${Badge}>${nameOf(grant)}<//>`)}
                           empty=${i18n('agents.noToolsPicked')} choose=${i18n('agents.chooseTools')}>
                    <${ToolPicker} tools=${tools} mcpStatus=${mcpStatus} picked=${form.picked} onChange=${setPicked} />
                <//>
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
            <${Section} icon="bi-journal-code" title=${i18n('agents.skills')}>
                <div class="form-text mt-0 mb-2">${i18n('agents.skillsHelp')}</div>
                <${Picked} labels=${pinned.map(skillId => html`<${Badge} tone=${usable.has(skillId) ? 'secondary' : 'danger'}>${skillId}<//>`)}
                           empty=${i18n('agents.noSkillsPicked')} choose=${i18n('agents.chooseSkills')}>
                    <${SkillPicker} skills=${skills} pinned=${pinned} onChange=${skillIds => set({ skills: skillIds })} />
                <//>
            <//>
            <${Capability} icon="bi-folder2-open" label=${i18n('agents.folder')} hint=${i18n('agents.folderHint')}
                           on=${form.folderOn} onToggle=${folderOn => set({ folderOn })}>
                <div class="input-group">
                    <input type="text" class="form-control" value=${form.folderPath} placeholder=${i18n('agents.folderPlaceholder')}
                           aria-label=${i18n('agents.folder')} onInput=${e => set({ folderPath: e.target.value })} />
                    <button type="button" class="btn btn-outline-secondary" onClick=${async () => {
                            const path = await pickPath({ start: form.folderPath.trim() });
                            if (path !== null) set({ folderPath: path });
                        }}><i class="bi bi-folder2-open"></i> ${i18n('settings.workspaceBrowse')}</button>
                </div>
                ${form.folderPath.trim() && html`<div class="form-text">
                    <a href=${'#/files?path=' + encodeURIComponent(form.folderPath.trim())}>
                        <i class="bi bi-folder2-open"></i> ${i18n('agents.openInFiles')}</a></div>`}
                ${stored.folder_missing && form.folderPath === (stored.folder?.path || '') && html`<div class="form-text text-danger-emphasis">
                    <i class="bi bi-exclamation-triangle"></i> ${i18n('agents.folderMissing')}</div>`}
            <//>`,

        memory: () => html`
            <${Capability} icon="bi-journal-text" label=${i18n('agents.memoryEnabled')} hint=${i18n('agents.memoryHelp')}
                           on=${form.memory_enabled} onToggle=${memory_enabled => set({ memory_enabled })}
                           changed=${['memory_threshold', 'memory_share'].filter(key => form[key] !== specs[key].dflt).length}
                           advanced=${form.memory_enabled && html`${slider('memory_threshold')}${slider('memory_share')}`}>
                <div class=${'form-text ' + (hadMemory ? '' : 'text-warning-emphasis')}>
                    <i class=${'bi ' + (hadMemory ? 'bi-magic' : 'bi-exclamation-triangle')}></i>
                    ${i18n(hadMemory ? 'agents.memoryToolsDerived' : 'agents.memoryToolsAdded', { tools: memoryIds.join(', ') })}</div>
            <//>
            <${Section} icon="bi-chat-left-text" title=${i18n('agents.historyTitle')}>${slider('history_share')}<//>`,

        delegation: () => html`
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
            <//>`,

        messages: () => html`
            <${Section}>${messaging.length ? html`
                <div class="form-text mt-0 mb-2">${i18n('agents.messagingToolsHint')}</div>
                <${BoxedTools} tools=${messaging} picked=${form.picked} onChange=${setPicked} />
                ${has('notify_user') && html`
                    <${Field} label=${i18n('agents.autoTo')} hint=${html`${i18n('agents.autoNotifyHint')} <a href="#/connectors">${i18n('agents.autoBindingManage')}</a>`}>
                        <input type="text" class="form-control" list="notify-to-options" autocomplete="off" value=${form.auto.notify_to}
                               onInput=${e => setAuto({ notify_to: e.target.value })} />
                        <datalist id="notify-to-options">${contacts.map(contact => html`<option value=${contact.name || contact.id} />`)}</datalist>
                    <//>
                    ${!reach && html`<div class="form-text text-warning-emphasis">${i18n('agents.connectorsUnavailable')}</div>`}
                    <${ReachTable} rows=${reach || []} agentId=${id} />
                    <${Warn} when=${live && !form.auto.notify_to.trim() && !contacts.length}>${i18n('agents.liveNoTarget')}<//>`}`
                : html`<p class="text-secondary mb-0">${i18n('agents.messagingNone')}</p>`}
            <//>`,

        autonomy: () => html`
            <${Section} changed=${autoChanged}
                        advanced=${html`${autoSlider('max_wakes_per_hour')}${autoSlider('max_consecutive_errors')}${autoSlider('wake_timeout_s')}`}>
                <${AgentTasks} id=${id} tasks=${data.tasks} autonomous=${autonomousNow} onToggle=${setAutonomous} />
                <${Warn} when=${live && notify && !has('notify_user')}>${i18n('agents.liveNoNotify')}${fixIn('messages', 'agents.messagingTools')}<//>
                <${Warn} when=${live && form.max_tool_calls < LIVE_MIN_TOOL_CALLS}>
                    ${i18n('agents.liveSmallBudget', { n: LIVE_MIN_TOOL_CALLS })}${fixIn('tools', 'agents.tools')}<//>
                <${WakeNow} id=${id} initial=${data.status[id]} />
                ${autonomyTools.length > 0 && html`
                    <div class="form-label">${i18n('agents.autoTools')}</div>
                    <div class="form-text mt-0 mb-2">${i18n('agents.autoToolsHint')}</div>
                    <${BoxedTools} tools=${autonomyTools} picked=${form.picked} onChange=${setPicked} />
                    <${Switch} label=${i18n('agents.scheduleOthers')} hint=${i18n('agents.scheduleOthersHelp')}
                               checked=${form.schedule_others} onChange=${schedule_others => set({ schedule_others })} />
                    <${Warn} when=${form.schedule_others && !has('manage_tasks') && !has('autonomy_control')}>${i18n('agents.scheduleOthersNoTools')}<//>`}
            <//>`,
    };

    const name = id ? App.agentName(stored) : i18n(from ? 'agents.cloneTitle' : 'agents.newTitle');
    return html`<${FormPage} title=${html`<${AgentTitle} name=${name} src=${pending || App.avatarUrl({ id: stored.id, avatar })} onPick=${pickAvatar} />`}
            back="#/agents" home=${id && base} onSave=${save}
            dirty=${JSON.stringify(payload) !== data.baseline || pending !== null || autonomousNow !== autonomousStored}
            saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            aside=${id && stored.enabled !== false && html`<a href=${'#/chat/' + encodeURIComponent(id)} class="btn btn-outline-primary">
                <i class="bi bi-chat-dots"></i> ${i18n('agents.chat')}</a>`}
            actions=${[
                { label: i18n('agents.preview'), icon: 'bi-diagram-3',
                  onClick: () => showAgentPreview({ ...payload, id: payload.id || i18n('agents.previewNewId'), name: payload.name || payload.id }, agents, tools) },
                (pending || avatar) && { label: i18n('agents.avatarRemove'), icon: 'bi-image', onClick: () => setPending(data.avatar ? '' : null) },
                id && { label: i18n('agents.clone'), icon: 'bi-copy', onClick: () => { location.hash = '#/agents/edit?from=' + encodeURIComponent(id); } },
                id && { label: i18n('agents.exportPackage'), icon: 'bi-box-arrow-up', onClick: () => exportAgent(id) },
                data.modified && { label: i18n('agents.reset'), icon: 'bi-arrow-counterclockwise', onClick: reset },
                id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove },
            ]}>
        ${id && html`<div class="mt-3"><${Tabs} items=${agentTabs(id)} /></div>`}
        ${(known && tabs[tab] || tabs[''])()}
    <//>`;
}

Pages.define(AgentEdit);
}
