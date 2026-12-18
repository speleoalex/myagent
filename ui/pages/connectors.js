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
    // A plugin that is not installed is not in the list at all.
    useEffect(() => { App.plugin('connectors').then(found => setInfo(found || null), () => setInfo(null)); }, []);
    if (info === undefined) return html`<${Spinner} />`;
    if (info?.loaded) return children;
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
const STATES = { running: ['success', 'connectors.stateRunning'], error: ['danger', 'connectors.stateError'],
                 paused: ['danger', 'connectors.statePaused'], starting: ['warning', 'connectors.stateStarting'] };

/** The channel types here, and installing more: a channel is a folder the
 *  plugin finds, installed ones live in the user's layer, no restart. */
function ChannelTypes() {
    const [state, setState] = useState(null);
    const [stamp, setStamp] = useState(0);
    const load = async () => {
        try {
            const [status, job] = await Promise.all([App.api('GET', '/connectors/status'), App.api('GET', '/connectors/channels/job')]);
            (status.channels || []).forEach(channel => I18n.extend(channel.i18n));
            setState({ channels: status.channels || [], job });
        } catch (error) {
            setState({ error: error.message });
        }
    };
    useEffect(() => { load(); }, []);
    const busy = state?.job?.state === 'running';
    useInterval(load, busy ? 2000 : 0);
    if (!state) return html`<${Spinner} />`;
    if (state.error) return html`<p class="text-danger">${state.error}</p>`;

    const uninstall = async type => {
        if (!await confirmDialog({ text: i18n('connectors.channelUninstallConfirm', { name: type }), action: i18n('settings.pluginUninstall'), danger: true })) return;
        try {
            await App.api('DELETE', `/connectors/channels/${encodeURIComponent(type)}`);
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        load();
        setStamp(stamp + 1);
    };
    return html`
        <${PackageList} rows=${state.channels.map(channel => html`
            <${PackageRow} key=${channel.type} title=${html`<i class=${'bi ' + (channel.icon || 'bi-plug')}></i> ${channel.label}`}
                    detail=${[channel.type, channel.version && `v${channel.version}`, i18n('connectors.layer.' + channel.layer)].filter(Boolean).join(' · ')}
                    error=${!channel.loaded && channel.error}>
                ${channel.layer === 'user' && html`<button type="button" class="btn btn-sm btn-outline-danger" disabled=${busy}
                    onClick=${() => uninstall(channel.type)}><i class="bi bi-trash"></i> ${i18n('settings.pluginUninstall')}</button>`}
            <//>`)} />
        <${Catalog} path="/connectors/channels" job=${state.job} reload=${load} stamp=${stamp} empty="connectors.catalogEmpty"
                repoHint="connectors.fromRepoHint" repoConfirm="settings.pluginConfirm.repo" />`;
}

function Bindings() {
    const [bindings, reload, failed] = useApi('/connectors/bindings');
    // What a row says depends on its channel: a device has no access mode,
    // one that only offers tools has no messages.
    const [types, setTypes] = useState();
    useEffect(() => { fetchChannelTypes().then(setTypes); }, []);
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
        const [tone, label] = STATES[state] || ['secondary', state === 'disabled' ? 'mcp.stateDisabled' : 'connectors.stateStopped'];
        const href = `#/connectors/edit/${encodeURIComponent(binding.id)}`;
        const { status, ...stored } = binding;
        const channel = types.find(type => type.type === binding.type) || {};
        return {
            key: binding.id, href, title: binding.name || binding.id,
            detail: [binding.id, binding.type, binding.agent_id, channel.device?.agents && binding.agents.join(', '), !channel.device && binding.access_mode,
                     channel.inbound !== false && i18n('connectors.messageCount', { n: status?.messages ?? 0 }),
                     (state === 'error' || state === 'paused') && status?.detail].filter(Boolean).join(' · '),
            badges: html`<${Badge} tone=${tone}>${i18n(label)}<//>`,
            actions: [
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
        <${List} tabs=${CONNECTORS_TABS} add=${{ href: '#/connectors/edit', label: i18n('connectors.new') }}
                 rows=${bindings === undefined || !types ? undefined : (bindings || []).map(row)} empty=${i18n('connectors.emptyHint')}
                 error=${failed && i18n('connectors.loadError', { msg: failed.message })} hint=${i18n('connectors.hint')} />
        <${Section} closed icon="bi-box-seam" title=${i18n('connectors.typesTitle')}><${ChannelTypes} /><//>`;
}

Pages.define(() => html`<${ConnectorsGate}><${Bindings} /><//>`);
}
