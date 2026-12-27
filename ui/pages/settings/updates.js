/* #/settings/updates — a newer version of the app, and the plugins. Nothing
 * here is a setting: each button acts when pressed.
 */
'use strict';   // keeps the functions below local to this block
{
/** A check is a git fetch, so it runs when the button is pressed, or once at
 *  startup (Settings -> check_updates): the page opens on the last one. */
function Updates() {
    const [view, setView] = useState(/** @type {{ phase: string, log?: string, update?: any, error?: string }} */ ({ phase: 'idle' }));
    const timer = useRef();
    useEffect(() => {
        App.api('GET', '/system/update?check=false').then(update => {
            if (update.state === 'running') follow();
            else if (update.last_check) setView({ phase: 'checked', update: { ...update, ...update.last_check } });
        }, () => { /* the button still checks */ });
        return () => clearTimeout(timer.current);
    }, []);

    // The update restarts this very server, so requests fail for a while: that
    // is progress, not an error. Done = the update is no longer running; its
    // exit code then says whether it installed. Not a new boot_id: a page
    // opened in the middle of an update never saw the old one, and took an
    // update that installed for one that stopped.
    const follow = () => {
        setView({ phase: 'running' });
        const started = Date.now();
        const tick = async () => {
            if (Date.now() - started > 30 * 60 * 1000) return setView({ phase: 'timeout' });
            let update = null;
            try {
                update = await App.api('GET', '/system/update?check=false');
            } catch (error) {
                // A 4xx is the server's own answer and waiting does not change
                // it. No answer, or a proxy's 502, is the restart.
                if (error.status >= 400 && error.status < 500) return setView({ phase: 'failed', error: error.message });
            }
            if (!update || update.state === 'running') {
                timer.current = setTimeout(tick, 3000);
            } else if (update.last_exit === 0) {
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
            if (update.state === 'running') follow();
            else setView({ phase: 'checked', update });
            // The menu's "update available" follows this check.
            App.loadInstance();
        } catch (error) {
            setView({ phase: 'failed', error: error.message });
        }
    };
    const install = async () => {
        // In place the server restarts once no answer is being generated; a
        // user unit is restarted by install.sh, answers or not.
        const confirm = update.install_way === 'in_place' ? 'settings.updateConfirmInPlace' : 'settings.updateConfirm';
        if (!await confirmDialog({ text: i18n(confirm), action: i18n('settings.updateInstall') })) return;
        try {
            await App.api('POST', '/system/update');
        } catch (error) {
            App.toast(error.message, 'danger');
            return check();
        }
        follow();
    };

    const { phase, update } = view;
    if (phase === 'checking') return html`<${Spinner} text=${i18n('settings.updateChecking')} />`;
    if (phase === 'running') return html`<${Spinner} text=${i18n('settings.updateRunning')} />`;
    const icon = { up_to_date: 'bi-check-circle text-success', available: 'bi-arrow-up-circle text-primary',
                   blocked: 'bi-exclamation-triangle text-warning', needs_root: 'bi-exclamation-triangle text-warning',
                   error: 'bi-x-circle text-danger' };
    const canInstall = phase === 'checked' && update.state === 'available' && update.install_way;
    // What to run by hand: an update this page cannot install, or one that
    // only root can (it changes the service unit).
    const byHand = phase === 'checked' && ((update.state === 'available' && !update.install_way) || update.state === 'needs_root');
    return html`
        ${phase === 'failed' && html`<p class="text-danger">${view.error}</p>`}
        ${phase === 'timeout' && html`<p class="text-warning">${i18n('settings.updateTimeout')}</p>`}
        ${phase === 'stopped' && html`<p class="text-warning">${i18n('settings.updateNotInstalled')}</p>
            <pre class="update-output small">${view.log}</pre>`}
        ${phase === 'checked' && html`
            <p><i class=${'bi ' + (icon[update.state] || 'bi-dash-circle text-secondary')}></i> ${i18n('settings.updateState.' + update.state)}
                ${update.checked_at && html` <small class="text-secondary">${i18n('settings.updateCheckedAt', { when: formatWhen(update.checked_at) })}</small>`}</p>
            ${byHand && html`<p class="small">
                ${update.install_blocker && i18n('settings.updateBlocker.' + update.install_blocker)} ${i18n('settings.updateRunManually')}<br />
                <code>${update.command}</code></p>`}
            ${update.output && html`<details class="small mb-2"><summary>${i18n('settings.updateDetails')}</summary>
                <pre class="update-output">${update.output}</pre></details>`}`}
        <div class="d-flex flex-wrap gap-2">
            ${canInstall && html`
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

    const wait = pending(data, error);
    if (wait) return wait;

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
                    badge=${plugin.removed ? ['secondary', 'settings.pluginRemoved']
                        : plugin.loaded ? ['success', 'settings.pluginActive'] : ['danger', 'settings.pluginBroken']}>
                ${!plugin.removed && plugin.can_rollback && button('settings.pluginRollback', 'bi-arrow-counterclockwise', 'btn-outline-secondary',
                    () => change('settings.pluginConfirm.rollback', 'settings.pluginRollback', false, 'POST', plugin.id, '/rollback'))}
                ${!plugin.removed && uninstallButton(plugin.id)}
            <//>`),
        ...data.pending.map(plugin => html`
            <${PackageRow} title=${localText(plugin.name) || plugin.id} detail=${detail(plugin)}
                    badge=${['warning', 'settings.pluginPending']}>${uninstallButton(plugin.id)}<//>`),
    ];

    return html`
        ${restart === 'timeout' && html`<p class="text-warning">${i18n('settings.restartTimeout')}</p>`}
        ${data.restart_needed && html`<div class="alert alert-warning">
            ${i18n(data.can_restart ? 'settings.pluginRestartNeeded' : 'settings.pluginRestartManual')}</div>`}

        <${PackageList} rows=${installed} empty=${i18n('settings.pluginsNone')} />

        <${Catalog} path="/plugins" job=${job} reload=${reload} stamp=${stamp} empty="settings.pluginCatalogEmpty"
                repoHint="settings.pluginFromRepoHint" repoConfirm="settings.pluginConfirm.repo">
            ${data.can_restart && html`
                <button type="button" class=${'btn ' + (data.restart_needed ? 'btn-warning' : 'btn-outline-secondary')} onClick=${restartServer}>
                    <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.restart')}</button>`}
        <//>`;
}

Pages.define(() => html`<${SettingsPage}>
    <${Section} icon="bi-cloud-download" title=${i18n('settings.updates')}><${Updates} /><//>
    <${Section} icon="bi-plugin" title=${i18n('settings.plugins')}>
        <div class="form-text mb-2">${i18n('settings.pluginsHint')}</div>
        <${Plugins} />
    <//>
<//>`);
}
