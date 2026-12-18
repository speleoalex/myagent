/* #/settings/restore — the restore points (app/restore_points.py). */
'use strict';   // keeps the functions below local to this block
{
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

Pages.define(() => html`<${SettingsPage} tab="#/settings/restore">
    <${Section}><${RestorePoints} /><//>
<//>`);
}
