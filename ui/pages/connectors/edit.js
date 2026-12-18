/* #/connectors/edit/<id> edits a channel; #/connectors/edit adds one.
 *
 * Numbered steps, in the order a bot is set up: which channel, its
 * credentials, which agent answers (or, for a device that only offers tools,
 * which agents use them), who may write, what it says. Everything
 * that differs between channels (labels, hints, the guide, extra settings,
 * the device box) comes from the channel's manifest: this file names no
 * channel type.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_BINDING = {
    id: '', name: '', type: '', enabled: true, agent_id: '', agents: [], token: '', url: '', access_mode: 'allowlist',
    allowed_ids: [], allowed_usernames: [], password: '', session_prefix: '', welcome: '', help_text: '',
    disclose_ai: true, ai_disclosure: '', settings: {},
};

// Every setting the channel declares, with its stored value or its default.
const settingsFor = (channel, values = {}) => Object.fromEntries((channel.settings || []).map(field =>
    [field.key, values[field.key] ?? field.default ?? (field.type === 'checkbox' ? false : '')]));
// A field with `when: {key: value or [values]}` shows only while every listed
// setting holds one of them. Hidden fields are still saved: IMAP -> POP3 ->
// IMAP keeps the folder.
const visible = (field, settings) => !field.when || Object.entries(field.when).every(([key, want]) =>
    [].concat(want).map(String).includes(String(settings[key])));
// The first required setting that is shown and empty.
const missingSetting = (channel, settings) => (channel.settings || []).find(field =>
    field.required && field.type !== 'checkbox' && visible(field, settings) && !String(settings[field.key]).trim());
const tokensOf = text => text.split(',').map(token => token.trim()).filter(Boolean);
const sameHandle = (a, b) => a.toLowerCase().replace(/^@/, '') === b.toLowerCase().replace(/^@/, '');

/** The form as the server stores it. Identifiers stay strings end to end:
 *  a phone number keeps its "+", a Telegram id may outgrow 2^53. */
function toBinding(form, channel) {
    const { allowed, ...binding } = form;
    const tokens = tokensOf(allowed);
    const settings = {};
    for (const field of channel.settings || []) {
        const value = form.settings[field.key];
        settings[field.key] = field.type === 'checkbox' ? !!value
            : field.type === 'number' ? (Number.isFinite(parseInt(value, 10)) ? parseInt(value, 10) : field.default ?? 0)
            : String(value).trim();
    }
    return {
        ...binding, id: form.id.trim(), name: form.name.trim(), token: form.token.trim(), url: form.url.trim(),
        password: form.password.trim(), session_prefix: form.session_prefix.trim(), settings,
        // Only a channel that grants its tools per agent keeps a list.
        agents: channel.device?.agents ? form.agents : [],
        allowed_ids: tokens.filter(token => /^[+-]?\d+$/.test(token)),
        allowed_usernames: tokens.filter(token => !/^[+-]?\d+$/.test(token)).map(token => token.replace(/^@/, '').toLowerCase()),
    };
}

const TestResult = ({ result }) => !result ? null : result.error
    ? html`<div class="alert alert-danger mt-2 mb-0">${result.error}</div>`
    : html`<div class="alert alert-success mt-2 mb-0">${
        result.bot ? i18n('connectors.testOk', { bot: result.bot, name: result.name || '' })
        : result.account ? i18n('connectors.testOkAccount', { name: result.account, detail: result.detail || '' })
        : i18n('connectors.testOkDevice', { name: result.name || '?' })}</div>`;

/** Settings that live on the device itself (the voice satellite), for the
 *  values only found by trial, like the silence threshold of that room. The
 *  device's own file stays the source of truth; the controls are what the
 *  device reports, so one that grows a knob grows a control here. */
function DeviceBox({ savedId, spec, url }) {
    const [device, setDevice] = useState();
    const [patch, setPatch] = useState({});
    const [applied, setApplied] = useState(null);
    const [newVoice, setNewVoice] = useState('');
    const path = `/connectors/bindings/${encodeURIComponent(savedId)}/device`;
    const load = () => App.api('GET', path).then(answer => { setDevice(answer); setPatch({}); }, error => setDevice({ error: error.message }));
    useEffect(() => { if (savedId) load(); }, [savedId]);
    // A voice is tens of MB: the device downloads it in the background.
    useInterval(load, device?.voice_install?.state === 'downloading' ? 2500 : 0);
    const title = html`<div class="form-label">${i18n('connectors.deviceTitle')}</div>`;
    // Reached with the stored token, which a new channel does not have yet.
    if (!savedId) return html`<div class="border rounded p-3 mb-3">${title}<div class="form-text">${i18n('connectors.deviceSaveFirst')}</div></div>`;
    if (!device) return html`<div class="border rounded p-3 mb-3">${title}<span class="spinner-border spinner-border-sm"></span> ${i18n('connectors.deviceLoading')}</div>`;
    const retry = html`<button type="button" class="btn btn-outline-secondary" onClick=${load} title=${i18n('connectors.deviceRetry')}
                               aria-label=${i18n('connectors.deviceRetry')}><i class="bi bi-arrow-clockwise"></i></button>`;
    // Off, moved, asleep: normal for a device, a state with a retry.
    if (device.error) return html`<div class="border rounded p-3 mb-3">${title}<div class="alert alert-warning">${device.error}</div>${retry}</div>`;

    const info = device.device || {};
    const install = device.voice_install || {};
    const stem = name => String(name || '').split('/').pop().replace(/\.onnx$/, '');
    const value = key => patch[key] ?? device[key];
    const audio = { ...device.audio, ...patch.audio };
    // A knob the device added later has no translation: its own name then.
    const audioLabel = key => i18n('connectors.audio.' + key).startsWith('connectors.') ? key : i18n('connectors.audio.' + key);
    const apply = async () => {
        try {
            const answer = await App.api('PUT', path, patch);
            setDevice(answer);
            setPatch({});
            setApplied(answer.changed?.length ? i18n('connectors.deviceSaved', { fields: answer.changed.join(', ') }) : i18n('connectors.deviceUnchanged'));
        } catch (error) {
            setApplied({ error: error.message });
        }
    };
    const installVoice = async () => {
        try {
            const answer = await App.api('POST', `${path}/voices`, { name: newVoice.trim(), use: true });
            setDevice({ ...device, voice_install: answer.voice_install || {} });
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const installText = install.state === 'downloading' ? i18n('connectors.deviceDownloading', { name: install.name || '' })
        : install.state === 'error' ? install.error || 'error'
        : install.state === 'done' ? i18n('connectors.deviceDownloaded', { name: install.name || '' }) : i18n('connectors.deviceInstallHint');
    // Language and voice suggestions: the same lists as satellite/ui.html,
    // which cannot import them (the device page works with no server).
    return html`<div class="border rounded p-3 mb-3">
        <div class="d-flex flex-wrap align-items-center gap-1 mb-2">
            <span class="form-label mb-0 me-1">${i18n('connectors.deviceTitle')}</span>
            <span class=${'badge ' + (info.mic ? 'text-bg-success' : 'text-bg-secondary')}>${i18n(info.mic ? 'connectors.deviceMic' : 'connectors.deviceNoMic')}</span>
            <span class=${'badge ' + (info.tts ? 'text-bg-success' : 'text-bg-warning')}>${i18n(info.tts ? 'connectors.deviceTts' : 'connectors.deviceNoTts')}</span>
            <span class="ms-auto"></span>
            ${url && html`<a class="btn btn-outline-secondary" href=${url} target="_blank" rel="noopener">
                <i class="bi bi-box-arrow-up-right"></i> ${i18n('connectors.deviceOpen')}</a>`}
            ${retry}
        </div>
        <div class="row g-3">
            ${'language' in device && html`<${Field} class="col-12 col-md-6" label=${i18n('connectors.deviceLanguage')} hint=${i18n('connectors.deviceLanguageHint')}>
                <input type="text" class="form-control" list="device-languages" placeholder="it" value=${value('language') || ''}
                       onInput=${e => setPatch({ ...patch, language: e.target.value.trim() })} />
                <datalist id="device-languages">${['it', 'en', 'fr', 'de', 'es', 'pt', 'nl'].map(code => html`<option value=${code} />`)}</datalist>
            <//>`}
            ${'voice' in device && html`<${Field} class="col-12 col-md-6" label=${i18n('connectors.deviceVoice')} hint=${i18n('connectors.deviceVoiceHint')}>
                <select class="form-select" value=${value('voice')} onChange=${e => setPatch({ ...patch, voice: e.target.value })}>
                    ${(info.voices || []).map(voice => html`<option value=${`voices/${voice}.onnx`}>${voice}</option>`)}
                    ${!(info.voices || []).includes(stem(device.voice)) && html`<option value=${device.voice || ''}>${device.voice || i18n('connectors.deviceNoVoice')}</option>`}
                </select>
            <//>`}
            ${Object.entries(audio).map(([key, number]) => html`<${Field} key=${key} class="col-6 col-md-3" label=${audioLabel(key)}>
                <input type="number" class="form-control" value=${number}
                       onInput=${e => Number.isFinite(Number(e.target.value)) && e.target.value !== ''
                                     && setPatch({ ...patch, audio: { ...audio, [key]: Number(e.target.value) } })} />
            <//>`)}
        </div>
        ${spec.voices && html`<${Field} label=${i18n('connectors.deviceInstallVoice')} hint=${installText}>
            <div class="input-group">
                <input type="text" class="form-control font-monospace" list="device-voices" placeholder="it_IT-paola-medium"
                       disabled=${install.state === 'downloading'} value=${newVoice} onInput=${e => setNewVoice(e.target.value)} />
                <button type="button" class="btn btn-outline-secondary" disabled=${install.state === 'downloading' || !newVoice.trim()} onClick=${installVoice}>
                    <i class="bi bi-download"></i> ${i18n('connectors.deviceInstall')}</button>
            </div>
            <datalist id="device-voices">${['it_IT-paola-medium', 'it_IT-riccardo-x_low', 'en_US-lessac-medium', 'en_GB-alba-medium',
                'fr_FR-siwis-medium', 'de_DE-thorsten-medium', 'es_ES-davefx-medium'].map(voice => html`<option value=${voice} />`)}</datalist>
        <//>`}
        <div class="d-flex flex-wrap gap-2 align-items-center">
            <button type="button" class="btn btn-primary" onClick=${apply}>${i18n('connectors.deviceApply')}</button>
            ${applied && html`<span class=${'form-text mt-0 ' + (applied.error ? 'text-danger' : '')}>${applied.error || applied}</span>`}
        </div>
        <div class="form-text">${i18n('connectors.deviceFile', { path: info.config_file || '' })}</div>
    </div>`;
}

function BindingEdit({ args }) {
    const [id] = args;
    const [data, setData] = useState();
    const [form, setForm] = useState();
    const [tests, setTests] = useState({});
    const [version, stay] = useStay();
    const set = patch => setForm(current => ({ ...current, ...patch }));

    useEffect(() => {
        Promise.all([
            id ? App.api('GET', `/connectors/bindings/${encodeURIComponent(id)}`) : null,
            fetchChannelTypes(), App.api('GET', '/agents?selectable=true').catch(() => []),
            App.api('GET', '/connectors/contacts').catch(() => []),
        ]).then(([stored, types, agents, contacts]) => {
            const binding = { ...NEW_BINDING, type: types[0]?.type || 'telegram', ...stored };
            delete binding.status;
            if (!types.length) types = [{ type: binding.type, label: binding.type }];
            const channel = types.find(type => type.type === binding.type) || {};
            const loaded = {
                ...binding, settings: settingsFor(channel, binding.settings),
                allowed: [...binding.allowed_ids, ...binding.allowed_usernames.map(name => '@' + name)].join(', '),
            };
            setData({ stored: binding, types, agents, contacts, baseline: JSON.stringify(toBinding(loaded, channel)) });
            setForm(loaded);
        }, error => {
            App.toast(error.message, 'danger');
            location.hash = '#/connectors';
        });
    }, [id, version]);
    if (!form) return html`<${ConnectorsGate}><div class="spinner-border spinner-border-sm"></div><//>`;

    const { stored, types, agents, contacts } = data;
    const channel = types.find(type => type.type === form.type) || {};
    const payload = toBinding(form, channel);
    const label = (field, fallback) => i18n(channel.labels?.[field] || fallback);
    const hint = (field, fallback) => i18n(channel.hints?.[field] || fallback);
    // A device authenticates with its token and never meets a person in the
    // chat pipeline: access modes, welcome and AI disclosure would be dead
    // controls there, and "password" would look like it protects something.
    const device = !!channel.device;
    // A device that only offers tools: nobody writes in, so no agent
    // answers; the agents that get its tools are named instead.
    const answers = channel.inbound !== false;
    const urlRequired = !!channel.url?.required;
    const sectionTests = (channel.sections || []).flatMap(section => section.tests || []);

    const chooseType = type => {
        const next = types.find(other => other.type === type) || {};
        // A stored channel's settings only make sense for its own type.
        set({ type, settings: settingsFor(next, type === stored.type ? stored.settings : {}) });
        setTests({});
    };
    const test = async check => {
        const missing = missingSetting(channel, form.settings);
        if (missing) return setTests({ ...tests, [check]: { error: i18n('connectors.settingRequired', { field: i18n(missing.label || missing.key) }) } });
        if (!payload.token) return setTests({ ...tests, [check]: { error: i18n('connectors.tokenRequired') } });
        setTests({ ...tests, [check]: null });
        try {
            const answer = await App.api('POST', '/connectors/bindings/test', { type: form.type, token: payload.token, url: payload.url, settings: payload.settings, check });
            setTests(current => ({ ...current, [check]: answer }));
            // What the far end calls itself is a fine name, while creating
            // and into an empty field only.
            if (!id && answer.name && !form.name.trim()) set({ name: answer.name, id: App.slugify(answer.name) });
        } catch (error) {
            setTests(current => ({ ...current, [check]: { error: error.message } }));
        }
    };
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/connectors';
    };
    const save = async () => {
        if (!payload.id) return App.toast(i18n('connectors.idRequired'), 'danger');
        if (answers && !payload.agent_id) return App.toast(i18n('connectors.agentRequired'), 'danger');
        if (urlRequired && !payload.url) return App.toast(i18n('connectors.urlRequired'), 'danger');
        const missing = missingSetting(channel, form.settings);
        if (missing) return App.toast(i18n('connectors.settingRequired', { field: i18n(missing.label || missing.key) }), 'danger');
        try {
            if (id) await App.api('PUT', `/connectors/bindings/${encodeURIComponent(id)}`, payload);
            else await App.api('POST', '/connectors/bindings', payload);
            App.toast(i18n('connectors.saved'));
            stay('#/connectors/edit/' + encodeURIComponent(payload.id));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const remove = async () => {
        if (!await confirmDialog({ text: i18n('connectors.confirmDelete', { name: stored.name || id }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/connectors/bindings/${encodeURIComponent(id)}`);
            App.toast(i18n('connectors.deleted'));
            leave();
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };

    const token = html`<${Field} label=${label('token', 'connectors.token')} hint=${hint('token', 'connectors.tokenHint')}
                                 class=${(channel.sections || []).length ? 'col-12 col-md-6' : 'mb-3'}>
        <${SecretField} value=${form.token} label=${label('token', 'connectors.token')} onInput=${value => set({ token: value })}>
            ${!sectionTests.length && html`<button type="button" class="btn btn-outline-secondary" onClick=${() => test('')}>
                <i class="bi bi-plug"></i> ${i18n('connectors.test')}</button>`}
        <//>
        <${TestResult} result=${tests['']} />
    <//>`;
    const setting = field => {
        if (!visible(field, form.settings)) return null;
        const value = form.settings[field.key];
        const change = next => set({ settings: { ...form.settings, [field.key]: next } });
        const text = html`${i18n(field.label || field.key)}${field.required && html` <span class="text-danger">*</span>`}`;
        if (field.type === 'checkbox') {
            return html`<div class="col-12 col-md-6" key=${field.key}><${Switch} label=${text} hint=${field.hint && i18n(field.hint)}
                checked=${!!value} onChange=${change} /></div>`;
        }
        return html`<${Field} key=${field.key} class="col-12 col-md-6" label=${text} hint=${field.hint && i18n(field.hint)}>
            ${field.type === 'select'
                ? html`<select class="form-select" value=${String(value)} onChange=${e => change(e.target.value)}>
                    ${(field.options || []).map(option => html`<option value=${String(option.value)}>${i18n(option.label || option.value)}</option>`)}</select>`
                : html`<input type=${field.type === 'number' ? 'number' : 'text'} class="form-control" min=${field.type === 'number' ? 0 : undefined}
                              value=${value} placeholder=${field.placeholder || ''} onInput=${e => change(e.target.value)} />`}
        <//>`;
    };
    // With sections, the secret sits right after the first field of the
    // first one: login, then password, the order an account is read in.
    const known = new Set((channel.sections || []).map(section => section.id));
    const groups = [...(channel.sections || []).map(section => ({ ...section, fields: (channel.settings || []).filter(field => field.section === section.id) })),
                    { id: '', fields: (channel.settings || []).filter(field => !known.has(field.section)) }].filter(group => group.fields.length);
    const tokenInSection = groups[0]?.id;
    const contactsHere = contacts.filter(contact => contact.handles?.[form.type]);
    // An agent named here and since deleted or disabled stays visible, so it
    // can be taken off.
    const toolAgents = [...agents, ...form.agents.filter(agentId => !agents.some(agent => agent.id === agentId)).map(agentId => ({ id: agentId, missing: true }))];
    const toggleAgent = (agentId, on) => set({ agents: on ? [...form.agents, agentId] : form.agents.filter(other => other !== agentId) });
    const tokens = tokensOf(form.allowed);
    const toggleContact = contact => {
        const handle = contact.handles[form.type];
        const kept = tokens.filter(token => !sameHandle(token, handle));
        set({ allowed: (kept.length === tokens.length ? [...kept, handle] : kept).join(', ') });
    };
    const links = Object.fromEntries(Object.entries(channel.guide?.links || {}).map(([name, url]) => [name, `<a href="${App.escAttr(url)}" target="_blank" rel="noopener">${App.esc(name)}</a>`]));

    return html`<${ConnectorsGate}><${FormPage} title=${id ? stored.name || id : i18n('connectors.newTitle')} back="#/connectors"
            dirty=${JSON.stringify(payload) !== data.baseline} onSave=${save} saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
        <div class="setup-steps">
            <section class="setup-step page-section">
                <h5 class="setup-step-title">${i18n('connectors.stepChannel')}</h5>
                <div class="type-cards" role="group" aria-label=${i18n('connectors.type')}>
                    ${types.map(type => html`<button type="button" class=${'btn type-card' + (type.type === form.type ? ' active' : '')}
                            aria-pressed=${type.type === form.type} onClick=${() => chooseType(type.type)}>
                        <i class=${'bi ' + (type.icon || 'bi-plug')}></i><span>${type.label || type.type}</span></button>`)}
                </div>
                ${(channel.guide?.steps || []).length > 0 && html`<details class="setup-guide mt-3" open=${!id} key=${form.type}>
                    <summary><i class="bi bi-info-circle"></i> ${i18n(channel.guide.title || 'connectors.guideTitle')}</summary>
                    <ol class="mb-0 mt-2">${channel.guide.steps.map(step => html`<li dangerouslySetInnerHTML=${{ __html: i18n(step, links) }}></li>`)}</ol>
                </details>`}
            </section>

            <section class="setup-step page-section">
                <h5 class="setup-step-title">${i18n('connectors.stepCredentials')}</h5>
                ${!tokenInSection && token}
                ${groups.map((group, index) => {
                    const cells = html`<div class="row g-3">${index === 0 && tokenInSection
                        ? [setting(group.fields[0]), token, ...group.fields.slice(1).map(setting)] : group.fields.map(setting)}</div>`;
                    if (!group.id) return html`<div class="mb-3" key="other">${cells}</div>`;
                    return html`<fieldset class="border rounded p-3 mb-3" key=${group.id}>
                        <legend class="float-none w-auto px-2 fs-6 fw-semibold mb-0">${i18n(group.label || group.id)}</legend>
                        ${cells}
                        ${(group.tests || []).length > 0 && html`<div class="mt-3 d-flex flex-wrap gap-2">
                            ${group.tests.map(check => html`<button type="button" class="btn btn-outline-secondary" onClick=${() => test(check.id)}>
                                <i class="bi bi-plug"></i> ${i18n(check.label || check.id)}</button>`)}</div>
                            ${group.tests.map(check => html`<${TestResult} result=${tests[check.id]} />`)}`}
                    </fieldset>`;
                })}
                ${channel.url && html`<${Field} label=${html`${i18n('connectors.url')}${urlRequired && html` <span class="text-danger">*</span>`}`} hint=${hint('url', 'connectors.urlHint')}>
                    <input type="text" class="form-control" value=${form.url} placeholder=${channel.url.example || ''} required=${urlRequired}
                           onInput=${e => set({ url: e.target.value })} />
                <//>`}
                ${channel.device?.config && html`<${DeviceBox} savedId=${id && stored.type === form.type ? id : ''}
                                                               spec=${channel.device} url=${form.url.trim()} />`}
            </section>

            <section class="setup-step page-section">
                <h5 class="setup-step-title">${i18n('connectors.stepAgent')}</h5>
                ${answers && html`<${Field} label=${i18n('connectors.agent')} hint=${i18n('connectors.agentHint')}>
                    <select class="form-select" value=${form.agent_id} onChange=${e => set({ agent_id: e.target.value })}>
                        <option value="">${i18n('connectors.agentNone')}</option>
                        <option value="auto">${i18n('chat.agentAuto')}</option>
                        ${agents.map(agent => html`<option value=${agent.id}>${App.agentName(agent)}</option>`)}
                        ${form.agent_id && form.agent_id !== 'auto' && !agents.some(agent => agent.id === form.agent_id)
                            && html`<option value=${form.agent_id}>${form.agent_id} — ${i18n('agents.bindingMissing')}</option>`}
                    </select>
                <//>`}
                ${channel.device?.agents && html`<div class="mb-3" role="group" aria-labelledby="tool-agents">
                    <div class="form-label" id="tool-agents">${i18n('connectors.toolAgents')}</div>
                    ${toolAgents.map(agent => html`<label class="form-check" key=${agent.id}>
                        <input class="form-check-input" type="checkbox" checked=${form.agents.includes(agent.id)}
                               onChange=${e => toggleAgent(agent.id, e.target.checked)} />
                        <span class="form-check-label">${agent.missing ? `${agent.id} — ${i18n('agents.bindingMissing')}` : App.agentName(agent)}</span>
                    </label>`)}
                    <div class="form-text">${i18n('connectors.toolAgentsHint')}</div>
                </div>`}
                <div class="row g-3">
                    <${Field} class="col-12 col-md-6" label=${i18n('common.name')} hint=${i18n('connectors.nameHint')}>
                        <input type="text" class="form-control" value=${form.name} placeholder=${i18n('connectors.namePlaceholder')}
                               onInput=${e => set({ name: e.target.value, ...(!id && { id: App.slugify(e.target.value) }) })} />
                    <//>
                    <${Field} class="col-12 col-md-6" label=${i18n('common.id')} hint=${i18n('connectors.idHint')}>
                        <input type="text" class="form-control" value=${form.id} readonly=${!!id} required pattern="[A-Za-z0-9][A-Za-z0-9._\\-]*"
                               onInput=${e => set({ id: e.target.value })} />
                    <//>
                </div>
            </section>

            ${!device && html`<section class="setup-step page-section">
                <h5 class="setup-step-title">${i18n('connectors.stepAccess')}</h5>
                <${Field} label=${i18n('connectors.access')} hint=${i18n({ password: 'connectors.accessPasswordHint', open: 'connectors.accessOpenHint' }[form.access_mode] || 'connectors.accessAllowlistHint')}>
                    <select class="form-select" value=${form.access_mode} onChange=${e => set({ access_mode: e.target.value })}>
                        <option value="allowlist">${i18n('connectors.accessAllowlist')}</option>
                        <option value="password">${i18n('connectors.accessPassword')}</option>
                        <option value="open">${i18n('connectors.accessOpen')}</option>
                    </select>
                <//>
                ${form.access_mode === 'allowlist' && html`<${Field} label=${i18n('connectors.allowed')} hint=${hint('allowed', 'connectors.allowedHint')}>
                    <input type="text" class="form-control" value=${form.allowed} onInput=${e => set({ allowed: e.target.value })} />
                <//>
                <div class="d-flex flex-wrap gap-2 mb-3">
                    ${contactsHere.length ? contactsHere.map(contact => {
                        const on = tokens.some(token => sameHandle(token, contact.handles[form.type]));
                        return html`<button type="button" class=${'btn chip-toggle ' + (on ? 'btn-primary' : 'btn-outline-secondary')} aria-pressed=${on}
                                            title=${contact.handles[form.type]} onClick=${() => toggleContact(contact)}>${contact.name || contact.id}</button>`;
                    }) : html`<div class="form-text">${i18n('connectors.allowedNoContacts')} <a href="#/connectors/contacts/edit">${i18n('connectors.contactsNew')}</a></div>`}
                </div>`}
                ${form.access_mode === 'password' && html`<${Field} label=${i18n('connectors.password')} hint=${i18n('connectors.passwordHint')}>
                    <input type="text" class="form-control" value=${form.password} onInput=${e => set({ password: e.target.value })} />
                <//>`}
            </section>

            <section class="setup-step page-section">
                <h5 class="setup-step-title">${i18n('connectors.stepMessages')}</h5>
                <${Field} label=${i18n('connectors.welcome')}>
                    <textarea class="form-control" rows="2" value=${form.welcome} onInput=${e => set({ welcome: e.target.value })}></textarea>
                <//>
                <${Field} label=${i18n('connectors.help')}>
                    <textarea class="form-control" rows="2" value=${form.help_text} onInput=${e => set({ help_text: e.target.value })}></textarea>
                <//>
                <${Switch} label=${i18n('connectors.discloseAi')} hint=${i18n('connectors.discloseAiHint')}
                           checked=${form.disclose_ai} onChange=${disclose_ai => set({ disclose_ai })} />
                <${Field} label=${i18n('connectors.aiDisclosure')} hint=${i18n('connectors.aiDisclosureHint')} class="mb-0">
                    <textarea class="form-control" rows="2" value=${form.ai_disclosure} placeholder=${i18n('connectors.aiDisclosurePlaceholder')}
                              onInput=${e => set({ ai_disclosure: e.target.value })}></textarea>
                <//>
            </section>`}
        </div>

        <${Section} advanced=${html`<${Field} label=${i18n('connectors.prefix')} hint=${i18n('connectors.prefixHint')}>
                <input type="text" class="form-control" value=${form.session_prefix} onInput=${e => set({ session_prefix: e.target.value })} />
            <//>`} changed=${form.session_prefix ? 1 : 0} open=${!!form.session_prefix}>
            <${Switch} label=${i18n('connectors.enabled')} checked=${form.enabled} onChange=${enabled => set({ enabled })} />
        <//>
    <//><//>`;
}

Pages.define(BindingEdit);
}
