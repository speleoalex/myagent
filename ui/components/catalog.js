/** What every use of the server's package installer shows (plugins, channels,
 *  add-ons): a row per package, and the catalog with its install job. */

/** A package's name or description: a string, or one string per language.
 *  @param {string | Record<string, string>} [value]
 *  @returns {string} */
const localText = value => (typeof value === 'string' ? value : value?.[I18n.locale] || value?.en) || '';

/** A button of a package row, disabled while an install is running.
 *  @param {boolean} busy @param {string} label @param {string} icon @param {string} style
 *  @param {() => void} onClick */
const packageButton = (busy, label, icon, style, onClick) => html`
    <button type="button" class=${'btn btn-sm ' + style} disabled=${busy} onClick=${onClick}>
        <i class=${'bi ' + icon}></i> ${i18n(label)}</button>`;

/** The control every package row repeats: ask (`confirmKey`, the question;
 *  `action`, the button of the dialog), then call `<base>/<id><step>`. `base`
 *  is `/plugins` or `/addons`; `reload` re-reads the page and `changed` tells
 *  the catalog that a package moved.
 *  @param {{ base: string, reload: () => void, changed?: () => void }} control
 *  @returns {(confirmKey: string, action: string, danger: boolean, method: string,
 *             id: string, step?: string) => Promise<boolean>} */
const packageControl = ({ base, reload, changed }) => (confirmKey, action, danger, method, id, step = '') =>
    confirmThen({
        text: i18n(confirmKey, { name: id }), action: i18n(action), danger,
        call: () => App.api(method, `${base}/${encodeURIComponent(id)}${step}`),
        reload, after: changed });

/** The packages of one kind, or `empty` when there are none.
 *  @param {{ rows: Child[], empty: Child }} props */
const PackageList = ({ rows, empty }) => rows.length ? html`<div class="list-group mb-3">${rows}</div>`
    : html`<p class="text-secondary">${empty}</p>`;

/** One package: `badge` is [tone, i18n key], `icon` a small image URL,
 *  `children` its buttons.
 *  @param {{ title: string, detail?: Child, badge?: [Tone, string] | Falsy, error?: string, icon?: string, children?: Child }} props */
function PackageRow({ title, detail, badge, error, icon, children }) {
    return html`<div class="list-group-item">
        <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center">
            <div>${icon && html`<img class="package-icon me-1" src=${icon} alt="" width="20" height="20" />`}<strong>${title}</strong>${badge && html`<${Badge} tone=${badge[0]}>${i18n(badge[1])}<//>`}
                <div class="small text-secondary text-break">${detail}</div></div>
            <div class="d-flex flex-wrap gap-2">${children}</div>
        </div>
        ${error && html`<pre class="update-output small text-danger mb-0 mt-2">${error}</pre>`}
    </div>`;
}

/** The install job, the catalog (asked for on demand: it is a request to
 *  GitHub) and installing from any repository. `path` answers GET
 *  {path}/catalog and POST {path}/install; `job` is the installer's one job as
 *  the page reads it, `reload` makes the page read its state again, and a new
 *  `stamp` says the page changed what is installed. `empty`, `repoHint` and
 *  `repoConfirm` are the texts of this kind of package; `children` are drawn
 *  beside the catalog button.
 *  @param {{ path: string, job: { state: string, target?: string, log?: string }, reload: () => void, stamp?: unknown,
 *            empty: string, repoHint: string, repoConfirm: string, children?: Child }} props */
function Catalog({ path, job, reload, stamp, empty, repoHint, repoConfirm, children }) {
    const [catalog, setCatalog] = useState(null);
    const [repo, setRepo] = useState({ repo: '', ref: '', subdir: '' });
    const seen = useRef();
    const busy = job.state === 'running';

    const load = async () => {
        try {
            setCatalog(await App.api('GET', path + '/catalog'));
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
    };
    // The "installed" marks go stale when the job ends and when the page
    // removes something.
    useEffect(() => {
        if (seen.current === 'running' && !busy) {
            if (job.state === 'done') App.toast(i18n('settings.pluginInstallDone'));
            if (catalog) load();
        }
        seen.current = job.state;
    }, [job.state]);
    useEffect(() => { if (catalog) load(); }, [stamp]);

    const install = async body => {
        try {
            await App.api('POST', path + '/install', body);
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        reload();
    };
    // Asked every time, with the repository spelled out: this runs that
    // repository's code on the server.
    const installFromRepo = async () => {
        const source = { repo: repo.repo.trim(), ref: repo.ref.trim(), subdir: repo.subdir.trim() };
        if (source.repo && await confirmDialog({ text: i18n(repoConfirm, { repo: source.repo }),
                                                 action: i18n('settings.pluginInstall'), danger: true })) {
            install(source);
        }
    };
    const installButton = (label, icon, entry) => html`
        <button type="button" class="btn btn-sm btn-primary" disabled=${busy} onClick=${() => install({ id: entry.id })}>
            <i class=${'bi ' + icon}></i> ${i18n(label)}</button>`;

    return html`
        ${busy && html`<${Spinner} text=${i18n('settings.pluginInstalling', { name: job.target })} />`}
        ${job.state === 'error' && html`<p class="text-danger mb-1">${i18n('settings.pluginInstallFailed', { name: job.target })}</p>`}
        ${(busy || job.state === 'error') && html`<pre class="update-output small">${job.log}</pre>`}

        ${catalog && html`
            <h6>${i18n('settings.pluginCatalog')}</h6>
            ${catalog.origin === 'bundled' && html`<div class="form-text mb-2">${i18n('settings.pluginCatalogOffline')}</div>`}
            <${PackageList} empty=${i18n(empty)} rows=${catalog.entries.map(entry => html`
                <${PackageRow} key=${entry.id} title=${localText(entry.name)}
                        detail=${localText(entry.description) + (entry.version ? ` · v${entry.version}` : '')}
                        badge=${entry.installed && !entry.update_available && ['secondary', 'settings.pluginInstalled']}>
                    ${!entry.installed ? installButton('settings.pluginInstall', 'bi-download', entry)
                        : entry.update_available && installButton('settings.pluginUpdate', 'bi-arrow-up-circle', entry)}
                <//>`)} />`}

        <div class="d-flex flex-wrap gap-2 mb-3">
            <button type="button" class="btn btn-outline-primary" onClick=${load}>
                <i class=${'bi ' + (catalog ? 'bi-arrow-repeat' : 'bi-list-ul')}></i> ${i18n(catalog ? 'settings.pluginCatalogRefresh' : 'settings.pluginCatalogShow')}</button>
            ${children}
        </div>

        <details class="advanced">
            <summary>${i18n('settings.pluginFromRepo')}</summary>
            <div class="form-text mb-2">${i18n(repoHint)}</div>
            <div class="row g-2">
                ${[['repo', 'settings.pluginRepo', 'col-md-5'], ['ref', 'settings.pluginRef', 'col-md-3'],
                   ['subdir', 'settings.pluginSubdir', 'col-md-4']].map(([key, label, cls]) => html`
                    <div class=${cls}><input type="text" class="form-control" placeholder=${i18n(label)} aria-label=${i18n(label)}
                        value=${repo[key]} onInput=${e => setRepo({ ...repo, [key]: e.target.value })} /></div>`)}
            </div>
            <button type="button" class="btn btn-outline-danger mt-2" disabled=${busy} onClick=${installFromRepo}>
                <i class="bi bi-download"></i> ${i18n('settings.pluginInstall')}</button>
        </details>`;
}
