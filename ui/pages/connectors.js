/* #/connectors — the channels that reach an agent from outside: a messaging
 * bot, a mailbox, a device that calls in (the voice satellite). The word is
 * "channel", never "bot": a kitchen speaker is not one. Served by the
 * connectors plugin, so every page of this area first checks it is loaded.
 */
'use strict';

const CONNECTORS_TABS = [
    ['#/connectors', 'connectors.title', 'bi-plug'],
    ['#/connectors/contacts', 'connectors.contactsTitle', 'bi-person-lines-fill'],
];

/** The page, or why it cannot be shown. Without the plugin these routes do
 *  not exist, and an empty list would read as "you have no channels". */
function ConnectorsGate({ children }) {
    const [info, setInfo] = useState();
    useEffect(() => { App.plugin('connectors').then(setInfo, () => setInfo(null)); }, []);
    if (info === undefined) return html`<div class="spinner-border spinner-border-sm"></div>`;
    if (info?.loaded) return html`<${Tabs} items=${CONNECTORS_TABS} />${children}`;
    return html`<div class="page-narrow">
        <div class="alert alert-warning mt-3">
            <h5><i class="bi bi-plug"></i> ${i18n('connectors.unavailable')}</h5>
            <p class="mb-2">${i18n('connectors.unavailableHint')}</p>
            <a href="#/settings/updates" class="btn btn-primary"><i class="bi bi-gear"></i> ${i18n('connectors.openSettings')}</a>
        </div>
        ${info && html`<div class="alert alert-danger"><strong>${i18n('connectors.loadFailed')}</strong>
            <pre class="small font-monospace mb-0 mt-2">${info.error}</pre></div>`}
    </div>`;
}

/** The installed channel types. Each brings its own translations, merged
 *  before anything shows its labels: a channel cannot add to the core
 *  dictionaries. */
async function fetchChannelTypes() {
    const answer = await App.api('GET', '/connectors/bindings/types').catch(() => ({ types: [] }));
    (answer.types || []).forEach(type => I18n.extend(type.i18n));
    return answer.types || [];
}

// The functions below stay local to this block.
{
const STATES = { running: ['text-bg-success', 'connectors.stateRunning'], error: ['text-bg-danger', 'connectors.stateError'],
                 paused: ['text-bg-danger', 'connectors.statePaused'], starting: ['text-bg-warning', 'connectors.stateStarting'] };

/** The channel types here, and installing more: a channel is a folder the
 *  plugin finds, installed ones live in the user's layer, no restart. */
function ChannelTypes() {
    const [state, setState] = useState(null);
    const [catalog, setCatalog] = useState(null);
    const [repo, setRepo] = useState({ repo: '', ref: '', subdir: '' });
    const load = async (withCatalog = catalog !== null) => {
        try {
            const [status, job, entries] = await Promise.all([App.api('GET', '/connectors/status'), App.api('GET', '/connectors/channels/job'),
                withCatalog ? App.api('GET', '/connectors/channels/catalog') : null]);
            (status.channels || []).forEach(channel => I18n.extend(channel.i18n));
            setState({ channels: status.channels || [], job });
            if (entries) setCatalog(entries.entries);
        } catch (error) {
            setState({ error: error.message });
        }
    };
    useEffect(() => { load(false); }, []);
    const busy = state?.job?.state === 'running';
    useInterval(() => load(), busy ? 2000 : 0);
    if (!state) return html`<div class="spinner-border spinner-border-sm"></div>`;
    if (state.error) return html`<div class="text-danger">${state.error}</div>`;

    const run = async call => {
        try { await call(); } catch (error) { App.toast(error.message, 'danger'); }
        load();
    };
    const install = body => run(() => App.api('POST', '/connectors/channels/install', body));
    const text = value => value && typeof value === 'object' ? value[I18n.locale] || value.en || '' : value || '';
    const item = (key, title, detail, action, error) => html`<div class="list-row d-block" key=${key}>
        <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center">
            <div><strong>${title}</strong><div class="small text-secondary">${detail}</div></div>${action}
        </div>
        ${error && html`<pre class="small text-danger mb-0 mt-2 text-wrap">${error}</pre>`}
    </div>`;
    const button = (label, icon, onClick, cls = 'btn-primary') => html`<button type="button" class=${'btn ' + cls}
        disabled=${busy} onClick=${onClick}><i class=${'bi ' + icon}></i> ${i18n(label)}</button>`;
    const { job } = state;
    return html`
        <div class="list-rows mb-3">${state.channels.map(channel => item(channel.type,
            html`<i class=${'bi ' + (channel.icon || 'bi-plug')}></i> ${channel.label}`,
            [channel.type, channel.version && `v${channel.version}`, i18n('connectors.layer.' + channel.layer)].filter(Boolean).join(' · '),
            channel.layer === 'user' && button('settings.pluginUninstall', 'bi-trash', async () =>
                await confirmDialog({ text: i18n('connectors.channelUninstallConfirm', { name: channel.type }), action: i18n('settings.pluginUninstall'), danger: true })
                && run(() => App.api('DELETE', `/connectors/channels/${encodeURIComponent(channel.type)}`)), 'btn-outline-danger'),
            !channel.loaded && channel.error))}</div>
        ${(busy || job.state === 'error') && html`<div class=${busy ? '' : 'text-danger'}>
            ${busy && html`<span class="spinner-border spinner-border-sm"></span> `}
            ${i18n(busy ? 'settings.pluginInstalling' : 'settings.pluginInstallFailed', { name: job.target })}</div>
            <pre class="small text-wrap">${job.log}</pre>`}
        ${catalog && html`<h6>${i18n('settings.pluginCatalog')}</h6>
            ${catalog.length ? html`<div class="list-rows mb-3">${catalog.map(entry => item(entry.id, text(entry.name),
                text(entry.description) + (entry.version ? ` · v${entry.version}` : ''),
                !entry.installed ? button('settings.pluginInstall', 'bi-download', () => install({ id: entry.id }))
                    : entry.update_available ? button('settings.pluginUpdate', 'bi-arrow-up-circle', () => install({ id: entry.id }))
                    : html`<span class="badge text-bg-secondary">${i18n('settings.pluginInstalled')}</span>`))}</div>`
                : html`<p class="text-secondary">${i18n('connectors.catalogEmpty')}</p>`}`}
        <button type="button" class="btn btn-outline-primary mb-3" onClick=${() => load(true)}>
            <i class="bi bi-arrow-repeat"></i> ${i18n(catalog ? 'settings.pluginCatalogRefresh' : 'settings.pluginCatalogShow')}</button>
        <div class="form-text mb-2">${i18n('connectors.fromRepoHint')}</div>
        <div class="row g-2 mb-2">
            ${[['repo', 'owner/repository', 'settings.pluginRepo', 'col-md-5'], ['ref', 'main', 'settings.pluginRef', 'col-md-3'],
               ['subdir', i18n('settings.pluginSubdir'), 'settings.pluginSubdir', 'col-md-4']].map(([key, placeholder, label, cls]) => html`
                <div class=${cls}><input type="text" class="form-control" placeholder=${placeholder} aria-label=${i18n(label)}
                    value=${repo[key]} onInput=${e => setRepo({ ...repo, [key]: e.target.value })} /></div>`)}
        </div>
        ${button('settings.pluginInstall', 'bi-download', async () => {
            const wanted = { repo: repo.repo.trim(), ref: repo.ref.trim(), subdir: repo.subdir.trim() };
            if (wanted.repo && await confirmDialog({ text: i18n('settings.pluginConfirm.repo', { repo: wanted.repo }), action: i18n('settings.pluginInstall'), danger: true })) {
                install(wanted);
            }
        }, 'btn-outline-danger')}`;
}

function Bindings() {
    const [bindings, reload, failed] = useApi('/connectors/bindings');
    // The state of every channel changes on its own: followed while shown.
    useInterval(reload, (bindings || []).length ? 5000 : 0);
    const run = async (call, done) => {
        try {
            await call();
            App.toast(i18n(done));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    const path = binding => `/connectors/bindings/${encodeURIComponent(binding.id)}`;

    const row = binding => {
        const state = binding.enabled === false ? 'disabled' : binding.status?.state || 'stopped';
        const [style, label] = STATES[state] || ['text-bg-secondary', state === 'disabled' ? 'mcp.stateDisabled' : 'connectors.stateStopped'];
        const href = `#/connectors/edit/${encodeURIComponent(binding.id)}`;
        const { status, ...stored } = binding;
        return {
            key: binding.id, href, title: binding.name || binding.id,
            detail: [binding.id, binding.type, binding.agent_id, binding.access_mode,
                     i18n('connectors.messageCount', { n: status?.messages ?? 0 }),
                     (state === 'error' || state === 'paused') && status?.detail].filter(Boolean).join(' · '),
            badges: html` <span class=${'badge fw-normal ' + style}>${i18n(label)}</span>`,
            actions: [
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                // A paused channel stays down until asked; this asks.
                state === 'paused' && { label: i18n('connectors.resume'), icon: 'bi-play-fill',
                    onClick: () => run(() => App.api('POST', `${path(binding)}/resume`), 'connectors.resumed') },
                { label: i18n(binding.enabled === false ? 'common.enable' : 'common.disable'), icon: binding.enabled === false ? 'bi-check-lg' : 'bi-pause',
                  onClick: () => run(() => App.api('PUT', path(binding), { ...stored, enabled: binding.enabled === false }), 'connectors.saved') },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: async () =>
                    await confirmDialog({ text: i18n('connectors.confirmDelete', { name: binding.name || binding.id }), action: i18n('common.delete'), danger: true })
                    && run(() => App.api('DELETE', path(binding)), 'connectors.deleted') },
            ],
        };
    };

    return html`
        ${failed && html`<div class="alert alert-danger">${i18n('connectors.loadError', { msg: failed.message })}</div>`}
        <${List} icon="bi-plug" title=${i18n('connectors.title')} add=${{ href: '#/connectors/edit', label: i18n('connectors.new') }}
                 rows=${bindings === undefined ? undefined : (bindings || []).map(row)} empty=${failed ? '' : i18n('connectors.emptyHint')} />
        <p class="form-text mt-3">${i18n('connectors.hint')}</p>
        <${Section} closed icon="bi-box-seam" title=${i18n('connectors.typesTitle')}><${ChannelTypes} /><//>`;
}

Pages.define(() => html`<${ConnectorsGate}><${Bindings} /><//>`);
}
