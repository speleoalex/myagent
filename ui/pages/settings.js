/* #/settings — one page, seven sections, each reachable as #/settings/<id>.
 *
 * A section shows what a new user has to touch; the rest is under "Advanced".
 * There is no Save button: a setting is written when its control changes and
 * the outcome is shown beside it. Every request sends the whole Settings
 * object, because that is what PUT /system/settings takes.
 */
'use strict';   // keeps the functions below local to this block
{
// Where the server starts from, for the "changed" count of a closed Advanced
// block. A copy of the Settings defaults in server/app/models.py: if the two
// drift apart, the only effect is a wrong count.
const DEFAULTS = {
    ollama_base_url: 'http://localhost:11434',
    llamacpp_base_url: 'http://localhost:8080',
    context_compact_at: 0.9,
};

const countChanged = (settings, keys) =>
    keys.filter(key => (settings[key] || DEFAULTS[key] || '') !== (DEFAULTS[key] || '')).length;

const Spinner = ({ text }) => html`<div><span class="spinner-border spinner-border-sm"></span> ${text}</div>`;

/** The server's settings, saved one at a time. `state[key]` is how the last
 *  save of that setting went. `settings` is undefined while loading and null
 *  when the server did not answer. */
function useSettings() {
    const [settings, setSettings] = useState();
    const [state, setState] = useState({});
    // Two saves in a row must not send each other's old value back.
    const latest = useRef();
    useEffect(() => {
        App.api('GET', '/system/settings').then(
            data => { latest.current = data; setSettings(data); },
            () => setSettings(null));
    }, []);
    const mark = (key, value) => setState(all => ({ ...all, [key]: value }));
    const save = async (key, value) => {
        const before = latest.current[key];
        latest.current = { ...latest.current, [key]: value };
        mark(key, 'saving');
        try {
            const saved = await App.api('PUT', '/system/settings', latest.current);
            // The server normalizes some values (a path with ~): show what it stored.
            latest.current = { ...latest.current, [key]: saved[key] };
            setSettings(latest.current);
            mark(key, 'saved');
            return true;
        } catch (error) {
            latest.current = { ...latest.current, [key]: before };
            mark(key, { error: error.message });
            return false;
        }
    };
    return { settings, state, save };
}

// ------------------------------------------------------------- appearance

/** Language and theme are browser preferences: they apply at once and never
 *  reach the server. */
function Appearance() {
    const languageName = code => new Intl.DisplayNames([code], { type: 'language' }).of(code);
    return html`<${Section} id="appearance" icon="bi-palette" title=${i18n('settings.appearance')}
                            advanced=${html`<${InstallApp} /><${ServerAddress} />`}>
        <div class="row g-3">
            <${Field} class="col-sm-6" label=${i18n('settings.language')}>
                <select class="form-select" value=${I18n.locale} onChange=${e => I18n.setLocale(e.target.value)}>
                    ${Object.keys(I18n.translations).map(code => html`<option value=${code}>${languageName(code)}</option>`)}
                </select>
            <//>
            <${Field} class="col-sm-6" label=${i18n('settings.theme')}>
                <select class="form-select" value=${ThemeManager.getPreference()}
                        onChange=${e => ThemeManager.setTheme(e.target.value)}>
                    <option value="auto">${i18n('settings.themeAuto')}</option>
                    <option value="light">${i18n('settings.themeLight')}</option>
                    <option value="dark">${i18n('settings.themeDark')}</option>
                </select>
            <//>
        </div>
    <//>`;
}

/** Install the UI as an app: one state at a time, never a dead button. */
function InstallApp() {
    const [, redraw] = useState(0);
    // The install prompt often arrives after the page has rendered.
    useEffect(() => {
        PWA.onchange = () => redraw(n => n + 1);
        return () => { PWA.onchange = null; };
    }, []);
    const line = PWA.installed ? i18n('settings.installDone')
        // Almost always plain http on a LAN address: the browser hides both the
        // worker and the install prompt, without saying why.
        : !PWA.supported ? i18n('settings.installInsecure')
        : PWA.deferred ? i18n('settings.installHint')
        // Safari and Firefox never offer the prompt.
        : PWA.isIos ? i18n('settings.installIos') : i18n('settings.installManual');
    return html`<div class="mb-3">
        <div class="form-label">${i18n('settings.install')}</div>
        <div class="form-text mb-2">${line}</div>
        <div class="d-flex flex-wrap gap-2">
            ${PWA.supported && !PWA.installed && PWA.deferred && html`
                <button type="button" class="btn btn-primary" onClick=${() => PWA.install()}>
                    <i class="bi bi-download"></i> ${i18n('settings.installAction')}</button>`}
            ${PWA.supported && html`
                <button type="button" class="btn btn-outline-secondary" onClick=${() => PWA.reset()}>
                    <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.installClearCache')}</button>`}
        </div>
    </div>`;
}

/** Which server this UI talks to, for a UI hosted away from the API. Applied
 *  with a button and a reload: a half-typed address must not take effect, and
 *  everything already on screen came from the old server. */
function ServerAddress() {
    const input = useRef();
    const apply = () => {
        const address = App.normalizeServerBase(input.current.value);
        if (address && !/^https?:\/\//.test(address)) {
            return App.toast(i18n('settings.serverBaseInvalid'), 'danger');
        }
        if (address) localStorage.setItem('myagent_server', address);
        else localStorage.removeItem('myagent_server');
        location.reload();
    };
    return html`<${Field} label=${i18n('settings.serverBase')} hint=${i18n('settings.serverBaseHint')}>
        <div class="input-group">
            <input type="text" class="form-control" ref=${input} value=${App.serverBase}
                   placeholder=${i18n('settings.serverBasePlaceholder')} />
            <button type="button" class="btn btn-outline-primary" onClick=${apply}>${i18n('settings.serverBaseApply')}</button>
        </div>
    <//>`;
}

// ----------------------------------------------------------------- models

function Models({ s, models }) {
    const { settings, state, save } = s;
    const [index, reloadIndex] = useApi('/index/status');
    const [percent, setPercent] = useState(Math.round((settings.context_compact_at ?? DEFAULTS.context_compact_at) * 100));

    // A config written before `kind` existed has always been a chat model.
    const ofKind = kind => models.filter(m => (m.kind || 'chat') === kind);
    const isLocal = m => m.local;
    // The same mark as the lists and the other pickers: an <option> holds text
    // only, so the badge becomes the emoji localityMark prefixes.
    const options = list => list.map(m => html`<option value=${m.id}>${localityMark(m)}${m.name} (${m.provider})</option>`);
    const pick = key => e => save(key, e.target.value || null);

    // Only a local model can embed: indexing sends the content of every
    // document to it, and the server refuses a remote one whatever is stored.
    const embedders = ofKind('embedding').filter(isLocal);
    const embedder = settings.embedding_model_id;
    // An embedder registered as "chat" before the Embedding kind existed still
    // works. It stays listed while in use, or saving would silently drop it.
    const legacy = embedder && embedder !== 'local' && !embedders.some(m => m.id === embedder)
        && models.find(m => m.id === embedder && isLocal(m));
    const changeEmbedder = async e => {
        const select = e.target;
        // Said before the save, not after hours of re-indexing.
        if (embedder && !await confirmDialog({
            text: i18n('settings.embeddingModelChanged'), action: i18n('settings.embeddingChange'), danger: true })) {
            select.value = embedder;
            return;
        }
        if (await save('embedding_model_id', select.value || null)) reloadIndex();
    };
    const images = ofKind('image');

    const advanced = html`
        <${Field} label=${i18n('settings.embeddingModel')} hint=${i18n('settings.embeddingModelHint')}
                  state=${state.embedding_model_id}>
            <select class="form-select" value=${embedder || ''} onChange=${changeEmbedder}>
                <option value="">${i18n('settings.noEmbeddingModel')}</option>
                ${index?.local_available && html`<option value="local">${i18n('settings.embeddingLocal')}</option>`}
                ${options(embedders)}
                ${legacy && html`<option value=${legacy.id}>${legacy.name} (${legacy.provider}) — ${i18n('settings.embeddingLegacyOption')}</option>`}
            </select>
        <//>
        ${legacy && html`<div class="form-text text-warning-emphasis mb-3">
            <i class="bi bi-exclamation-triangle"></i> ${i18n('settings.embeddingLegacyHint')}</div>`}
        ${index && !index.local_available && html`<div class="form-text mb-3">
            ${i18n('settings.embeddingLocalHint')} <code>server/.venv/bin/pip install fastembed</code></div>`}
        ${!embedders.length && html`<div class="form-text mb-3">
            ${i18n('settings.noEmbeddingModelHint')} <code>ollama pull embeddinggemma:300m</code></div>`}
        <${IndexStatus} index=${index} reload=${reloadIndex} />

        <${Field} label=${i18n('settings.imageModel')} state=${state.image_model_id}
                  hint=${i18n(images.length ? 'settings.imageModelHint' : 'settings.noImageModelHint')}>
            <select class="form-select" value=${settings.image_model_id || ''} onChange=${pick('image_model_id')}>
                <option value="">${i18n('settings.noImageModel')}</option>
                ${options(images)}
            </select>
        <//>

        <div class="row g-3 mb-3">
            ${[['ollama_base_url', 'settings.ollamaUrl'], ['llamacpp_base_url', 'settings.llamacppUrl']].map(([key, label]) => html`
                <${Field} class="col-sm-6" label=${i18n(label)} state=${state[key]}>
                    <input type="text" class="form-control" value=${settings[key] || DEFAULTS[key]}
                           onChange=${e => save(key, e.target.value.trim())} />
                <//>`)}
        </div>

        <${Field} label=${`${i18n('settings.contextCompact')} ${percent}%`} hint=${i18n('settings.contextCompactHint')}
                  state=${state.context_compact_at}>
            <input type="range" class="form-range d-block" min="50" max="95" step="5" value=${percent}
                   onInput=${e => setPercent(Number(e.target.value))}
                   onChange=${e => save('context_compact_at', Number(e.target.value) / 100)} />
        <//>`;

    return html`<${Section} id="models" icon="bi-box" title=${i18n('nav.models')} advanced=${advanced}
            changed=${countChanged(settings, ['embedding_model_id', 'image_model_id', ...Object.keys(DEFAULTS)])}>
        <${Field} label=${i18n('settings.defaultModel')} hint=${i18n('settings.defaultModelHint')}
                  state=${state.default_model_id}>
            <select class="form-select" value=${settings.default_model_id || ''} onChange=${pick('default_model_id')}>
                <option value="">${i18n('settings.noDefaultModel')}</option>
                ${options(ofKind('chat'))}
            </select>
        <//>
        <a href="#/models">${i18n('settings.manageModels')}</a>
    <//>`;
}

/** The semantic index, under the embedder. The indexer competes with the chat
 *  model for the same backend, so "why is the assistant slow" needs an answer
 *  and a way to stop it. With no embedder nothing is wrong and nothing is drawn. */
function IndexStatus({ index, reload }) {
    const roots = (index && index.configured && index.roots) || [];
    useInterval(reload, roots.some(r => r.state === 'running' || r.state === 'queued') ? 3000 : 0);
    if (index?.problem) {
        return html`<div class="form-text text-danger mb-3">
            <i class="bi bi-exclamation-triangle"></i> ${i18n('settings.indexProblem', { problem: index.problem })}</div>`;
    }
    if (!roots.length) return null;
    const act = async (root, action) => {
        try {
            await App.api('POST', `/index/${encodeURIComponent(root.key)}/${action}`);
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    return html`<div class="border rounded p-2 mb-3 small">
        <div class="text-secondary mb-1">${i18n('settings.indexTitle')}
            ${index.backend === 'local' && html` <span class="badge text-bg-light fw-normal">${i18n('settings.indexLocal')}</span>`}</div>
        ${roots.map(root => {
            const done = root.total > 0 && root.indexed >= root.total && root.state !== 'paused';
            return html`<div class="d-flex flex-wrap align-items-center gap-2 py-1">
                <span class="flex-grow-1 text-break">
                    ${root.state === 'running' && html`<span class="spinner-border spinner-border-sm me-1"></span>`}
                    <code>${root.root}</code> — ${done ? i18n('settings.indexDone', { chunks: root.chunks })
                        : i18n('settings.indexState.' + root.state, { n: root.indexed, total: root.total })}
                    ${root.error && html` <span class="text-danger">${root.error}</span>`}
                </span>
                ${!done && root.total > 0 && html`<progress value=${root.indexed} max=${root.total}></progress>`}
                ${root.state === 'paused' ? html`
                    <button type="button" class="btn btn-sm btn-outline-success" onClick=${() => act(root, 'start')}>
                        <i class="bi bi-play-fill"></i> ${i18n('settings.indexResume')}</button>`
                : !done && html`
                    <button type="button" class="btn btn-sm btn-outline-danger" onClick=${() => act(root, 'stop')}>
                        <i class="bi bi-stop-fill"></i> ${i18n('settings.indexStop')}</button>`}
            </div>`;
        })}
    </div>`;
}

// ----------------------------------------------------------------- access

/** The API key. Redrawn from the server's answer after every action, so what
 *  is shown is what the gate enforces now. Shown in clear on purpose: the
 *  point of looking at it is to carry it to another device, and whoever sees
 *  this page already got past the gate with it. */
function Access() {
    const [key, reload, error] = useApi('/system/api-key');
    const own = useRef();
    if (key === undefined) return null;

    // On success the key is adopted in THIS browser too: the next request
    // already goes through the new gate.
    const write = async payload => {
        try {
            const saved = payload
                ? await App.api('PUT', '/system/api-key', payload)
                : await App.api('DELETE', '/system/api-key');
            App.apiKey = saved.key || null;
            if (saved.key) localStorage.setItem('myagent_api_key', saved.key);
            else localStorage.removeItem('myagent_api_key');
            App.toast(i18n(saved.key ? 'settings.apiKeySaved' : 'settings.apiKeyRemoved'));
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        reload();
    };
    const rotate = async () => {
        // A new key locks out every other device that stored the old one.
        if (await confirmDialog({ text: i18n('settings.apiKeyRotateConfirm'), action: i18n('settings.apiKeyRotate') })) {
            write({ generate: true });
        }
    };
    const remove = async () => {
        if (await confirmDialog({ text: i18n('settings.apiKeyRemoveConfirm'), action: i18n('settings.apiKeyRemove'), danger: true })) {
            write(null);
        }
    };

    const title = i18n('settings.apiKey');
    if (!key) {
        return html`<${Section} id="access" icon="bi-key" title=${title}>
            <div class="text-secondary">${error.message}</div><//>`;
    }
    if (!key.editable) {
        return html`<${Section} id="access" icon="bi-key" title=${title}>
            <p><i class="bi bi-lock"></i> ${i18n('settings.apiKeyEnv', { env: key.env_var })}</p>
            <${CopyField} value=${key.key} />
        <//>`;
    }
    const advanced = html`
        <div class="form-text mb-3">${i18n('settings.apiKeyHint')}</div>
        <div class="input-group mb-3">
            <input type="text" class="form-control font-monospace" ref=${own} aria-label=${title} />
            <button type="button" class="btn btn-outline-secondary"
                    onClick=${() => write({ key: own.current.value.trim() })}>${i18n('settings.apiKeySaveOwn')}</button>
        </div>
        ${key.configured && html`<div class="d-flex flex-wrap gap-2">
            <button type="button" class="btn btn-outline-secondary" onClick=${rotate}>
                <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.apiKeyRotate')}</button>
            <button type="button" class="btn btn-outline-danger" onClick=${remove}>${i18n('settings.apiKeyRemove')}</button>
        </div>`}`;
    return html`<${Section} id="access" icon="bi-key" title=${title} advanced=${advanced}>
        ${key.configured ? html`
            <p><i class="bi bi-shield-check text-success"></i> ${i18n('settings.apiKeyOn')}</p>
            <${CopyField} value=${key.key} />
            <div class="form-label mt-3">${i18n('settings.apiKeyLink')}</div>
            <${CopyField} value=${`${location.origin}${location.pathname}?api_key=${encodeURIComponent(key.key)}`} />`
        : html`
            <p><i class="bi bi-shield-exclamation text-warning"></i> ${i18n('settings.apiKeyOff')}</p>
            <button type="button" class="btn btn-primary" onClick=${() => write({ generate: true })}>
                <i class="bi bi-shield-lock"></i> ${i18n('settings.apiKeyGenerate')}</button>`}
    <//>`;
}

// ------------------------------------------------------------ this server

function ThisServer({ s, info }) {
    const { settings, state, save } = s;
    // The navbar is what the name and the color are for: refresh it at once.
    const saveIdentity = async (key, value) => { if (await save(key, value)) App.loadInstance(); };
    // Pinned by MYAGENT_WORKSPACE: read-only, like the API key.
    const pinned = !!info?.workspace_pinned;
    const browse = async () => {
        const path = await App.pickFolder(settings.workspace_dir || '');
        if (path !== null) save('workspace_dir', path);
    };

    // A color input always holds a value, hence the switch: off = none stored.
    const color = settings.instance_color || '';
    const advanced = html`
        <${Switch} label=${i18n('settings.instanceColorOn')} state=${state.instance_color} checked=${!!color}
                   onChange=${on => saveIdentity('instance_color', on ? '#0d6efd' : '')}>
            ${color && html`<input type="color" class="form-control form-control-color mt-2" value=${color}
                                   aria-label=${i18n('settings.instanceColor')}
                                   onChange=${e => saveIdentity('instance_color', e.target.value)} />`}
        <//>
        <${Switch} label=${i18n('settings.aiMarking')} hint=${i18n('settings.aiMarkingHint')}
                   state=${state.ai_marking} checked=${settings.ai_marking}
                   onChange=${on => save('ai_marking', on)} />`;

    return html`<${Section} id="server" icon="bi-hdd-network" title=${i18n('settings.thisServer')}
            advanced=${advanced} changed=${countChanged(settings, ['instance_color', 'ai_marking'])}>
        <${Field} label=${i18n('settings.instanceName')} hint=${i18n('settings.identityHint')} state=${state.instance_name}>
            <input type="text" class="form-control" maxlength="40" value=${settings.instance_name || ''}
                   placeholder=${info?.hostname || i18n('settings.instanceNamePlaceholder')}
                   onChange=${e => saveIdentity('instance_name', e.target.value.trim())} />
        <//>
        <${Field} label=${i18n('settings.workspace')} state=${state.workspace_dir}
                  hint=${i18n(pinned ? 'settings.workspacePinned' : 'settings.workspaceHint')}>
            <div class="input-group">
                <input type="text" class="form-control" readonly=${pinned}
                       value=${(pinned ? info.workspace_dir : settings.workspace_dir) || ''}
                       placeholder=${info?.workspace_default || ''}
                       onChange=${e => save('workspace_dir', e.target.value.trim())} />
                <button type="button" class="btn btn-outline-secondary" disabled=${pinned} onClick=${browse}>
                    <i class="bi bi-folder2-open"></i> ${i18n('settings.workspaceBrowse')}</button>
            </div>
        <//>
        <${Field} label=${i18n('settings.timezone')} hint=${i18n('settings.timezoneHint')} state=${state.timezone}>
            <input type="text" class="form-control" list="timezones" value=${settings.timezone || ''}
                   placeholder=${info?.timezone_name || i18n('settings.timezonePlaceholder')}
                   onChange=${e => save('timezone', e.target.value.trim())} />
            <datalist id="timezones" dangerouslySetInnerHTML=${{ __html: App.timezoneOptions() }}></datalist>
        <//>
    <//>`;
}

// ---------------------------------------------------- updates and plugins

/** Checked on demand only: a check is a git fetch. */
function Updates() {
    const [view, setView] = useState({ phase: 'idle' });
    const timer = useRef();
    useEffect(() => () => clearTimeout(timer.current), []);

    // The update restarts this very server, so requests fail for a while: that
    // is progress, not an error. Done = the update unit is gone. A new pid then
    // means it installed; the same pid means it stopped before installing.
    const follow = pid => {
        setView({ phase: 'running' });
        const started = Date.now();
        const tick = async () => {
            if (Date.now() - started > 15 * 60 * 1000) return setView({ phase: 'timeout' });
            let update = null, info = null;
            try {
                update = await App.api('GET', '/system/update?check=false');
                info = await App.api('GET', '/system/info');
            } catch (error) { /* restarting */ }
            if (!update || update.state === 'running') {
                timer.current = setTimeout(tick, 3000);
            } else if (pid !== null && info && info.pid !== pid) {
                App.toast(i18n('settings.updateDone'));
                timer.current = setTimeout(() => location.reload(), 1500);
            } else {
                setView({ phase: 'stopped', log: update.last_log || '' });
            }
        };
        timer.current = setTimeout(tick, 3000);
    };
    const check = async () => {
        setView({ phase: 'checking' });
        try {
            const update = await App.api('GET', '/system/update');
            if (update.state === 'running') follow(null);
            else setView({ phase: 'checked', update });
        } catch (error) {
            setView({ phase: 'failed', error: error.message });
        }
    };
    const install = async () => {
        if (!await confirmDialog({ text: i18n('settings.updateConfirm'), action: i18n('settings.updateInstall') })) return;
        let pid = null;
        try { pid = (await App.api('GET', '/system/info')).pid; } catch (error) { /* follow anyway */ }
        try {
            await App.api('POST', '/system/update');
        } catch (error) {
            App.toast(error.message, 'danger');
            return check();
        }
        follow(pid);
    };

    const { phase, update } = view;
    if (phase === 'checking') return html`<${Spinner} text=${i18n('settings.updateChecking')} />`;
    if (phase === 'running') return html`<${Spinner} text=${i18n('settings.updateRunning')} />`;
    const icon = { up_to_date: 'bi-check-circle text-success', available: 'bi-arrow-up-circle text-primary',
                   blocked: 'bi-exclamation-triangle text-warning', error: 'bi-x-circle text-danger' };
    return html`
        ${phase === 'failed' && html`<p class="text-danger">${view.error}</p>`}
        ${phase === 'timeout' && html`<p class="text-warning">${i18n('settings.updateTimeout')}</p>`}
        ${phase === 'stopped' && html`<p class="text-warning">${i18n('settings.updateNotInstalled')}</p>
            <pre class="update-output small">${view.log}</pre>`}
        ${phase === 'checked' && html`
            <p><i class=${'bi ' + (icon[update.state] || 'bi-dash-circle text-secondary')}></i> ${i18n('settings.updateState.' + update.state)}</p>
            ${update.state === 'available' && !update.can_install && html`<p class="small">
                ${i18n('settings.updateBlocker.' + update.install_blocker)} ${i18n('settings.updateRunManually')}<br />
                <code>${update.command}</code></p>`}
            ${update.output && html`<details class="small mb-2"><summary>${i18n('settings.updateDetails')}</summary>
                <pre class="update-output">${update.output}</pre></details>`}`}
        <div class="d-flex flex-wrap gap-2">
            ${phase === 'checked' && update.state === 'available' && update.can_install && html`
                <button type="button" class="btn btn-primary" onClick=${install}>
                    <i class="bi bi-download"></i> ${i18n('settings.updateInstall')}</button>`}
            <button type="button" class="btn btn-outline-primary" onClick=${check}>
                <i class="bi bi-arrow-repeat"></i> ${i18n('settings.updateCheck')}</button>
        </div>`;
}

/** Installed plugins, the catalog and the restart that makes a change take
 *  effect. Nothing about a plugin is kept in the page: every action ends by
 *  asking the server again. */
function Plugins() {
    const [data, reload, error] = useApi('/plugins');
    const [stamp, setStamp] = useState(0);
    const [restart, setRestart] = useState('');
    const timer = useRef();
    const job = data?.job || {};
    const busy = job.state === 'running';
    useInterval(reload, busy ? 2000 : 0);
    useEffect(() => () => clearTimeout(timer.current), []);

    if (data === undefined) return null;
    if (!data) return html`<p class="text-danger">${error.message}</p>`;

    const change = async (confirmKey, action, danger, method, id, step = '') => {
        if (!await confirmDialog({ text: i18n(confirmKey, { name: id }), action: i18n(action), danger })) return;
        try {
            await App.api(method, `/plugins/${encodeURIComponent(id)}${step}`);
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        reload();
        setStamp(stamp + 1);
    };
    const restartServer = async () => {
        const runs = data.active_runs;
        if (!await confirmDialog({
            text: runs ? i18n('settings.restartConfirmBusy', { n: runs }) : i18n('settings.restartConfirm'),
            action: i18n('settings.pluginRestart'), danger: !!runs })) return;
        let boot;
        try {
            boot = (await App.api('GET', '/system/info')).boot_id;
            await App.api('POST', '/system/restart', { force: !!runs });
        } catch (failure) {
            return App.toast(failure.message, 'danger');
        }
        setRestart('waiting');
        reloadAfterRestart(boot, timer, () => setRestart('timeout'));
    };
    if (restart === 'waiting') return html`<${Spinner} text=${i18n('settings.restarting')} />`;

    const detail = plugin => [plugin.id, plugin.version && `v${plugin.version}`, plugin.source?.repo
        && `${plugin.source.repo}@${(plugin.source.commit || plugin.source.ref || '').slice(0, 12)}`].filter(Boolean).join(' · ');
    const button = (label, icon, style, onClick) => html`
        <button type="button" class=${'btn btn-sm ' + style} disabled=${busy} onClick=${onClick}>
            <i class=${'bi ' + icon}></i> ${i18n(label)}</button>`;
    const uninstallButton = id => button('settings.pluginUninstall', 'bi-trash', 'btn-outline-danger',
        () => change('settings.pluginConfirm.uninstall', 'settings.pluginUninstall', true, 'DELETE', id));
    const installed = [
        ...data.plugins.map(plugin => html`
            <${PackageRow} title=${localText(plugin.name) || plugin.id} detail=${detail(plugin)} error=${!plugin.loaded && plugin.error}
                    badge=${plugin.removed ? ['bg-secondary', 'settings.pluginRemoved']
                        : plugin.loaded ? ['bg-success', 'settings.pluginActive'] : ['bg-danger', 'settings.pluginBroken']}>
                ${!plugin.removed && plugin.can_rollback && button('settings.pluginRollback', 'bi-arrow-counterclockwise', 'btn-outline-secondary',
                    () => change('settings.pluginConfirm.rollback', 'settings.pluginRollback', false, 'POST', plugin.id, '/rollback'))}
                ${!plugin.removed && uninstallButton(plugin.id)}
            <//>`),
        ...data.pending.map(plugin => html`
            <${PackageRow} title=${localText(plugin.name) || plugin.id} detail=${detail(plugin)}
                    badge=${['bg-warning text-dark', 'settings.pluginPending']}>${uninstallButton(plugin.id)}<//>`),
    ];

    return html`
        ${restart === 'timeout' && html`<p class="text-warning">${i18n('settings.restartTimeout')}</p>`}
        ${data.restart_needed && html`<div class="alert alert-warning">
            ${i18n(data.can_restart ? 'settings.pluginRestartNeeded' : 'settings.pluginRestartManual')}</div>`}

        ${installed.length ? html`<div class="list-group mb-3">${installed}</div>`
            : html`<p class="text-secondary">${i18n('settings.pluginsNone')}</p>`}

        <${Catalog} path="/plugins" job=${job} reload=${reload} stamp=${stamp} empty="settings.pluginCatalogEmpty"
                repoHint="settings.pluginFromRepoHint" repoConfirm="settings.pluginConfirm.repo">
            ${data.can_restart && html`
                <button type="button" class=${'btn ' + (data.restart_needed ? 'btn-warning' : 'btn-outline-secondary')} onClick=${restartServer}>
                    <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.restart')}</button>`}
        <//>`;
}

// --------------------------------------------------------- restore points

const RESTORE_PARTS = ['code', 'tools', 'skills', 'config'];

/** "manual", "turn:<agent>", "before-restore:<point>": why a point exists. */
function restoreReason(reason) {
    const colon = reason.indexOf(':');
    const kind = colon < 0 ? reason : reason.slice(0, colon);
    return i18n('settings.restoreReason.' + kind, { id: colon < 0 ? '' : reason.slice(colon + 1) });
}

/** The restore points (app/restore_points.py): take one, put parts of one
 *  back, delete one. The configuration starts unticked: putting it back also
 *  undoes the tasks and settings changed since. */
function RestorePoints() {
    const [data, reload, error] = useApi('/restore');
    const [label, setLabel] = useState('');
    const [open, setOpen] = useState(null);     // id of the point whose parts are shown
    const [parts, setParts] = useState([]);
    const [busy, setBusy] = useState('');       // '' | working | restarting | timeout
    const timer = useRef();
    useEffect(() => () => clearTimeout(timer.current), []);

    if (data === undefined) return null;
    if (!data) return html`<p class="text-danger">${error.message}</p>`;
    if (busy === 'restarting') return html`<${Spinner} text=${i18n('settings.restarting')} />`;
    const working = busy === 'working';
    const partName = part => i18n('settings.restorePart.' + part);

    const create = async () => {
        setBusy('working');
        try {
            const result = await App.api('POST', '/restore', { label });
            App.toast(i18n(result.created ? 'settings.restoreCreated' : 'settings.restoreUnchanged'));
            setLabel('');
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        setBusy('');
        reload();
    };
    const choose = point => {
        setOpen(open === point.id ? null : point.id);
        setParts(point.restorable.filter(part => part !== 'config'));
    };
    const restore = async point => {
        const restart = parts.some(part => data.restart_parts.includes(part));
        const runs = restart ? data.active_runs : 0;
        const text = [i18n('settings.restoreConfirm', { parts: parts.map(partName).join(', '),
                                                        when: formatWhen(point.created_at) }),
            restart && i18n(data.can_restart ? 'settings.restoreConfirmRestart' : 'settings.restoreConfirmManual'),
            runs && i18n('settings.restoreConfirmBusy', { n: runs })].filter(Boolean).join(' ');
        if (!await confirmDialog({ text, action: i18n('settings.restoreRestore'), danger: true })) return;
        setBusy('working');
        try {
            const boot = (await App.api('GET', '/system/info')).boot_id;
            const result = await App.api('POST', `/restore/${encodeURIComponent(point.id)}/restore`,
                                         { parts, force: !!runs });
            if (result.restarting) {
                setBusy('restarting');
                return reloadAfterRestart(boot, timer, () => setBusy('timeout'));
            }
            App.toast(i18n(result.restart_needed ? 'settings.restoreRestartManual' : 'settings.restoreDone',
                           { id: result.safety_point }));
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        setBusy('');
        setOpen(null);
        reload();
    };
    const remove = async point => {
        if (!await confirmDialog({ text: i18n('settings.restoreDeleteConfirm', { when: formatWhen(point.created_at) }),
                                   action: i18n('settings.restoreDelete'), danger: true })) return;
        try {
            await App.api('DELETE', `/restore/${encodeURIComponent(point.id)}`);
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        reload();
    };
    const detail = point => [point.label,
        ...RESTORE_PARTS.filter(part => point.parts[part]?.files)
            .map(part => `${partName(part)} ${i18n('settings.restoreFiles', { n: point.parts[part].files })}`),
        formatBytes(point.size)].filter(Boolean).join(' · ');
    const tick = (part, on) => setParts(on ? [...parts, part] : parts.filter(other => other !== part));
    const choice = point => html`<div class="list-group-item" key=${point.id + '-parts'}>
        ${point.restorable.map(part => html`<div class="form-check" key=${part}>
            <input class="form-check-input" type="checkbox" id=${'restore-' + part}
                   checked=${parts.includes(part)} onChange=${e => tick(part, e.target.checked)} />
            <label class="form-check-label" for=${'restore-' + part}>${partName(part)}
                <span class="form-text">: ${i18n('settings.restorePartHint.' + part)}</span></label>
        </div>`)}
        ${point.parts.code && !point.restorable.includes('code')
            && html`<div class="form-text">${i18n('settings.restoreOlderCode')}</div>`}
        <button type="button" class="btn btn-sm btn-danger mt-2" disabled=${!parts.length || working}
                onClick=${() => restore(point)}>
            <i class="bi bi-arrow-counterclockwise"></i> ${i18n('settings.restoreRestore')}</button>
    </div>`;

    return html`
        <div class="form-text mb-2">${i18n('settings.restoreHint')}</div>
        ${data.code_blocker && html`<p class="small text-secondary">${i18n('settings.restoreCodeBlocker.' + data.code_blocker)}</p>`}
        ${busy === 'timeout' && html`<p class="text-warning">${i18n('settings.restartTimeout')}</p>`}
        ${data.last_rollback && html`<p class="small text-warning-emphasis"><i class="bi bi-arrow-counterclockwise"></i>
            ${i18n('settings.restoreLastRollback', { when: formatWhen(data.last_rollback.at), id: data.last_rollback.point,
                                                     cause: i18n('settings.rollbackCause.' + data.last_rollback.cause) })}</p>`}
        <div class="input-group mb-3">
            <input type="text" class="form-control" maxlength="80" value=${label}
                   placeholder=${i18n('settings.restoreLabel')} aria-label=${i18n('settings.restoreLabel')}
                   onInput=${e => setLabel(e.target.value)} />
            <button type="button" class="btn btn-outline-primary" disabled=${working} onClick=${create}>
                <i class="bi bi-bookmark-plus"></i> ${i18n('settings.restoreCreate')}</button>
        </div>
        ${data.points.length ? html`<div class="list-group">${data.points.map(point => [html`
            <${PackageRow} key=${point.id} title=${`${formatWhen(point.created_at)} · ${restoreReason(point.reason)}`}
                    detail=${detail(point)}>
                <button type="button" class="btn btn-sm btn-outline-primary"
                        disabled=${!point.restorable.length || working} onClick=${() => choose(point)}>
                    <i class="bi bi-arrow-counterclockwise"></i> ${i18n('settings.restoreRestore')}…</button>
                <button type="button" class="btn btn-sm btn-outline-danger" disabled=${working}
                        aria-label=${i18n('settings.restoreDelete')} title=${i18n('settings.restoreDelete')}
                        onClick=${() => remove(point)}><i class="bi bi-trash"></i></button>
            <//>`, open === point.id && choice(point)])}</div>`
            : html`<p class="text-secondary">${i18n('settings.restoreNone')}</p>`}`;
}

// ------------------------------------------------------------ diagnostics

/** The debug trace. With tracing off and no file left, only the switch shows.
 *  A file still there says so and offers the delete: it is the full text of
 *  the conversations, sitting on disk. */
function DebugTrace({ s }) {
    const [debug, reload] = useApi('/system/debug');
    const [shown, setShown] = useState(null);
    const output = useRef();
    useEffect(() => { if (output.current) output.current.scrollTop = output.current.scrollHeight; }, [shown]);

    const enabled = debug ? debug.enabled : s.settings.debug;
    const files = (debug?.files || []).filter(file => enabled || file.size);
    const view = async key => {
        if (shown?.key === key) return setShown(null);
        try {
            const log = await App.api('GET', `/system/debug/log/${encodeURIComponent(key)}?tail=400`);
            setShown({ key, text: log.lines.join('\n') || i18n('settings.debugEmpty') });
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const clear = async key => {
        if (!await confirmDialog({ text: i18n('settings.debugConfirmClear'), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/system/debug/log/${encodeURIComponent(key)}`);
            App.toast(i18n('settings.debugCleared'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        setShown(null);
        reload();
    };
    return html`<${Switch} label=${i18n('settings.debug')} hint=${i18n('settings.debugHint')} state=${s.state.debug}
                           checked=${enabled} onChange=${async on => { await s.save('debug', on); reload(); }}>
        ${files.length > 0 && html`<div class="border rounded p-2 mt-2 small">
            ${files.map(file => html`<div class="d-flex flex-wrap align-items-center gap-2 py-1">
                <span class="badge text-bg-secondary">${i18n('settings.debugFile.' + file.key)}</span>
                <code class="flex-grow-1 text-break">${file.path}</code>
                <span class="text-secondary">${formatBytes(file.size)}</span>
                <button type="button" class="btn btn-sm btn-outline-secondary" onClick=${() => view(file.key)}>
                    <i class="bi bi-eye"></i> ${i18n('settings.debugView')}</button>
                <button type="button" class="btn btn-sm btn-outline-danger" onClick=${() => clear(file.key)}
                        aria-label=${i18n('common.delete')}><i class="bi bi-trash"></i></button>
            </div>`)}
            ${shown && html`<pre class="update-output mt-2 mb-0" ref=${output}>${shown.text}</pre>`}
        </div>`}
    <//>`;
}

/** Which account the process runs as and which directories it really uses. */
function ServerFacts({ info }) {
    if (!info) return html`<p class="text-secondary">${i18n('settings.serverUnavailable')}</p>`;
    const facts = [
        ['settings.serverUser', info.uid != null ? `${info.user} (uid ${info.uid})` : info.user],
        ['settings.serverHost', info.hostname],
        ['settings.serverHome', info.home_dir],
        ['settings.serverCode', info.app_dir],
        ['settings.serverProcess', `pid ${info.pid} · Python ${info.python} · ${info.platform}`],
    ];
    return html`<dl class="server-info">
        ${facts.map(([label, value]) => html`<dt>${i18n(label)}</dt><dd><code>${value}</code>
            ${label === 'settings.serverUser' && info.is_root && html` <span class="badge text-bg-warning">${i18n('settings.serverRoot')}</span>`}</dd>`)}
    </dl>`;
}

function Check({ ok, children }) {
    const icon = ok === true ? 'bi-check-circle text-success' : ok === false ? 'bi-x-circle text-danger' : 'bi-dash-circle text-secondary';
    return html`<div><i class=${'bi ' + icon}></i> ${children}</div>`;
}

/** Is everything this server depends on answering? `undefined` = still asking. */
function SystemStatus() {
    const [health] = useApi('/system/health');
    const [ollama] = useApi('/models/ollama/available');
    const [llamacpp] = useApi('/models/llamacpp/status');
    const [plugins] = useApi('/plugins');
    // What an agent's self-check is told is wrong (engine/health.py): only
    // the problems, so nothing shows here when all is well.
    const [problems] = useApi('/system/problems');
    return html`<div class="mb-3">
        ${health !== undefined && html`<${Check} ok=${!!health}>${i18n(health ? 'settings.apiOk' : 'settings.apiError')}<//>`}
        ${problems?.model && html`<${Check} ok=${false}>${i18n('settings.defaultModelProblem', { detail: problems.model })}<//>`}
        ${problems?.tools.map(tool => html`<${Check} ok=${false}>
            ${i18n('settings.toolFailing', { tool: tool.tool, count: tool.count })}
            <div class="small text-secondary text-break ms-4">${tool.error}</div><//>`)}
        ${ollama !== undefined && html`<${Check} ok=${!!ollama}>
            ${ollama ? i18n('settings.ollamaModels', { count: ollama.length }) : i18n('settings.ollamaUnreachable')}<//>`}
        ${llamacpp === null && html`<${Check} ok=${false}>${i18n('settings.llamacppUnreachable')}<//>`}
        ${llamacpp && !llamacpp.instances.length && html`<${Check}>${i18n('settings.llamacppNone')}<//>`}
        ${llamacpp && llamacpp.instances.map(instance => {
            const label = instance.name ? `${instance.name} (${instance.base_url})` : instance.base_url;
            const ok = instance.status === 'ok';
            return html`<${Check} ok=${ok}>${i18n(ok ? 'settings.llamacppOkNamed' : 'settings.llamacppUnreachableNamed', { label })}<//>`;
        })}
        ${plugins && plugins.plugins.map(plugin => html`<${Check} ok=${plugin.loaded}>
            ${i18n('settings.plugins')} ${plugin.id}: ${i18n(plugin.loaded ? 'settings.pluginActive' : 'settings.pluginBroken')}<//>`)}
    </div>`;
}

// ------------------------------------------------------------------- page

function Settings({ args }) {
    const s = useSettings();
    const [models] = useApi('/models');
    const [info] = useApi('/system/info');
    const [target] = args;
    const loaded = !!s.settings && models !== undefined && info !== undefined;
    useEffect(() => {
        if (loaded && target) document.getElementById(target)?.scrollIntoView();
    }, [loaded, target]);

    if (s.settings === null) return html`<p class="text-danger">${i18n('settings.loadFailed')}</p>`;
    if (!loaded) return html`<${Spinner} text=${i18n('common.loading')} />`;
    return html`<div class="page-narrow">
        <h3><i class="bi bi-sliders"></i> ${i18n('settings.title')}</h3>
        <${Appearance} />
        <${Models} s=${s} models=${models || []} />
        <${Access} />
        <${ThisServer} s=${s} info=${info} />
        <${Section} id="updates" icon="bi-arrow-repeat" title=${i18n('settings.updatesAndPlugins')}>
            <${Updates} />
            <h6 class="mt-4">${i18n('settings.plugins')}</h6>
            <div class="form-text mb-2">${i18n('settings.pluginsHint')}</div>
            <${Plugins} />
        <//>
        <${Section} id="restore" icon="bi-clock-history" title=${i18n('settings.restorePoints')}>
            <${RestorePoints} />
        <//>
        <${Section} id="diagnostics" icon="bi-activity" title=${i18n('settings.diagnostics')} closed open=${target === 'diagnostics'}>
            <${DebugTrace} s=${s} />
            <h6>${i18n('settings.server')}</h6>
            <${ServerFacts} info=${info} />
            <h6>${i18n('settings.systemStatus')}</h6>
            <${SystemStatus} />
        <//>
    </div>`;
}

Pages.define(Settings);
}
