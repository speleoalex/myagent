/* #/settings/diagnostics — is everything answering, what the server runs as,
 * and the two tools for when something is wrong: the debug trace and the
 * reset of the cached interface.
 */
'use strict';   // keeps the functions below local to this block
{
/** The debug trace. With tracing off and no file left, only the switch shows.
 *  A file still there says so and offers the delete: it is the full text of
 *  the conversations, sitting on disk. */
function DebugTrace({ s }) {
    const [debug, reload] = useApi('/system/debug');
    useEffect(() => { if (s.saves) reload(); }, [s.saves]);
    const [shown, setShown] = useState(null);
    const output = useRef();
    useEffect(() => { if (output.current) output.current.scrollTop = output.current.scrollHeight; }, [shown]);

    const enabled = debug ? debug.enabled : s.stored.debug;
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
    return html`<${Switch} label=${i18n('settings.debug')} hint=${i18n('settings.debugHint')}
                           checked=${s.draft.debug} onChange=${on => s.set('debug', on)}>
        ${files.length > 0 && html`<div class="inset mt-2 small">
            ${files.map(file => html`<div class="d-flex flex-wrap align-items-center gap-2 py-1">
                <${Badge}>${i18n('settings.debugFile.' + file.key)}<//>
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

/** Drop the cached interface and reload it from the server: the way out when
 *  an upgrade left this browser on stale files (PWA.reset). */
const ClearCache = () => PWA.supported && html`
    <button type="button" class="btn btn-outline-secondary" onClick=${() => PWA.reset()}>
        <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.installClearCache')}</button>`;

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
            ${label === 'settings.serverUser' && info.is_root && html`<${Badge} tone="warning">${i18n('settings.serverRoot')}<//>`}</dd>`)}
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
    return html`<div>
        ${health !== undefined && html`<${Check} ok=${!!health}>${i18n(health ? 'settings.apiOk' : 'settings.apiError')}<//>`}
        ${problems?.model && html`<${Check} ok=${false}>${i18n('settings.defaultModelProblem', { detail: problems.model })}<//>`}
        ${problems?.privacy && html`<${Check} ok=${false}>${i18n('settings.privacyProblem', { detail: problems.privacy })}<//>`}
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

/** The optional pieces this server can do without, and what is missing of
 *  them (server/app/engine/libraries.py): a Python package is installed by the
 *  server itself — and needs a restart, because the module that wanted it was
 *  imported without it — while a system program comes with the command whoever
 *  installed the server runs. */
function Libraries() {
    const [data, reload] = useApi('/system/libraries');
    const [busy, setBusy] = useState('');
    const [restarting, setRestarting] = useState(false);
    const timer = useRef(/** @type {any} */ (null));
    useEffect(() => () => clearTimeout(timer.current), []);
    const install = async item => {
        setBusy(item.id);
        try {
            const done = await App.api('POST', `/system/libraries/${encodeURIComponent(item.id)}/install`);
            App.toast(i18n('settings.libraryInstalled', { packages: done.packages.join(', ') }));
            await reload();
        } catch (error) {
            App.toast(error.message, 'danger');
        } finally {
            setBusy('');
        }
    };
    const restart = async () => {
        let boot;
        try {
            boot = (await App.api('GET', '/system/info')).boot_id;
            await App.api('POST', '/system/restart', { force: false });
        } catch (error) {
            return App.toast(error.message, 'danger');
        }
        setRestarting(true);
        reloadAfterRestart(boot, timer, () => setRestarting(false));
    };
    if (restarting) return html`<${Spinner} text=${i18n('settings.restarting')} />`;
    if (!data) return html`<${Spinner} />`;
    const missing = data.filter(item => !item.ready);
    return html`<div>
        <p class="form-text">${i18n('settings.librariesHint')}</p>
        ${missing.length === 0 && html`<${Check} ok=${true}>${i18n('settings.librariesAllOk')}<//>`}
        ${data.map(item => html`<div class="d-flex flex-wrap align-items-center gap-2 py-1" key=${item.id}>
            <i class=${'bi ' + (item.ready ? 'bi-check-circle text-success' : 'bi-x-circle text-danger')}
               title=${i18n(item.ready ? 'settings.librariesReady' : 'settings.librariesMissing')}></i>
            <span class="flex-grow-1">${i18n('settings.library.' + item.id)}
                <span class="small text-secondary d-block">${item.missing.join(', ')}</span></span>
            ${item.steps.map(step => step.kind === 'python'
                ? html`<button type="button" class="btn btn-sm btn-outline-secondary" key=${step.package}
                        disabled=${!!busy} onClick=${() => install(item)}>
                    <i class=${'bi ' + (busy === item.id ? 'bi-hourglass-split' : 'bi-download')}></i>
                    ${i18n('settings.libraryInstall')} ${step.label}</button>`
                : html`<code class="small text-break" key=${step.command}>${step.command}</code>`)}
        </div>`)}
        ${missing.some(item => item.steps.some(step => step.kind === 'python')) && html`
            <div class="mt-2"><button type="button" class="btn btn-sm btn-outline-secondary" onClick=${restart}>
                <i class="bi bi-arrow-repeat"></i> ${i18n('settings.libraryRestart')}</button></div>`}
    </div>`;
}

function SettingsDiagnostics() {
    const s = useSettings();
    const [info] = useApi('/system/info');
    const ready = !!s.stored && info !== undefined;
    const save = async () => { if (await s.save()) App.toast(i18n('common.saved')); };
    return html`<${SettingsPage} s=${s} ready=${ready} onSave=${save}>
        ${ready && html`
            <${Section} icon="bi-heart-pulse" title=${i18n('settings.systemStatus')}><${SystemStatus} /><//>
            <${Section} icon="bi-box-seam" title=${i18n('settings.libraries')}><${Libraries} /><//>
            <${Section} icon="bi-hdd-network" title=${i18n('settings.server')}><${ServerFacts} info=${info} /><//>
            <${Section} icon="bi-tools" title=${i18n('settings.troubleshooting')}>
                <${DebugTrace} s=${s} />
                <${ClearCache} />
            <//>`}
    <//>`;
}

Pages.define(SettingsDiagnostics);
}
