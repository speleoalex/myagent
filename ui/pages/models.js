/* #/models — every model the server can talk to, grouped by what it is for. */
'use strict';   // keeps the functions below local to this block
{
// A capability the server reports, as a labelled badge. Anything not listed
// (plain "completion") is not worth a badge.
const CAPABILITIES = {
    vision: ['bi-eye', 'models.capVision'],
    audio: ['bi-mic', 'models.capAudio'],
    multimodal: ['bi-images', 'models.capMultimodal'],
    tools: ['bi-wrench', 'models.capTools'],
    embedding: ['bi-diagram-2', 'models.capEmbedding'],
    thinking: ['bi-lightbulb', 'models.capThinking'],
};

// An address as the models store it and as a server is asked at.
const address = (/** @type {string} */ url) => url.trim().replace(/\/+$/, '');

/** A model a local server serves.
 *  @typedef {{ provider: string, url: string, name: string }} ServedModel */

function Models() {
    const [models, reloadModels, failed] = useApi('/models');
    const [settings, reloadSettings] = useApi('/system/settings');
    const [providers] = useApi('/models/providers');
    // What each local server is serving right now, by model id.
    const [live, setLive] = useState({});
    // What the local servers serve, to add what no model points at yet.
    const [served, setServed] = useState(/** @type {ServedModel[]} */ ([]));

    // Only local servers are asked: their served model and capabilities are
    // live (llama.cpp ignores the configured name), and asking a paid API on
    // every visit would be traffic for nothing.
    useEffect(() => {
        (models || []).filter(model => model.local).forEach(model =>
            App.api('GET', `/models/${encodeURIComponent(model.id)}/probe`).then(
                info => setLive(all => ({ ...all, [model.id]: info })), () => {}));
    }, [models]);

    // Every local provider that lists its models is asked at its default
    // address and at each address a model of it already uses. A server that
    // does not answer lists nothing.
    useEffect(() => {
        if (!models || !providers) return;
        const servers = providers.filter(provider => provider.local && provider.lists_models).flatMap(provider =>
            [...new Set([provider.default_url, ...models.filter(model => model.provider === provider.name).map(model => model.base_url)]
                .map(address))].map(url => ({ provider: provider.name, url })));
        Promise.all(servers.map(server => App.api('POST', `/models/${encodeURIComponent(server.provider)}/available`, { base_url: server.url })
            .then(names => names.map(name => ({ ...server, name })), () => [])))
            .then(lists => setServed(lists.flat()));
    }, [models, providers]);

    /** A served model some model here already reaches: by its configured
     *  name, or by what the server answered it is serving (a llama.cpp with
     *  one model serves it whatever name is configured).
     *  @param {ServedModel} found */
    const known = found => (models || []).some(model => model.provider === found.provider
        && address(model.base_url) === found.url
        && (model.model === found.name || live[model.id]?.served_model === found.name));
    /** @param {ServedModel} found */
    const add = async found => {
        const taken = id => (models || []).some(model => model.id === id);
        const id = [App.slugify(found.name), App.slugify(`${found.name} ${found.provider}`)].find(each => !taken(each));
        try {
            await App.api('POST', '/models', { id, name: found.name, kind: 'chat', provider: found.provider,
                                               model: found.name, base_url: found.url, options: {} });
            App.toast(i18n('models.added', { name: found.name }));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reloadModels();
    };

    const use = async (key, model) => {
        try {
            await App.api('PUT', '/system/settings', { ...settings, [key]: model.id });
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reloadSettings();
    };
    const remove = async model => {
        if (!await confirmDialog({ text: i18n('models.confirmDelete', { name: model.name }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/models/${encodeURIComponent(model.id)}`);
            App.toast(i18n('models.deleted'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reloadModels();
    };

    const row = model => {
        const kind = model.kind || 'chat';
        const info = live[model.id];
        const href = `#/models/edit/${encodeURIComponent(model.id)}`;
        // The setting that points at a model of this kind, if any does.
        const role = { chat: 'default_model_id', embedding: 'embedding_model_id', image: 'image_model_id' }[kind];
        const inUse = settings && settings[role] === model.id;
        // A server that does not list the configured name (a llama.cpp router)
        // will refuse the chat: say so here, not at the first message.
        const notServed = info?.reachable && info.served_model === null;
        return {
            key: model.id, href, group: kind, title: model.name,
            detail: [model.provider, (info?.reachable && info.served_model) || model.model, model.base_url].filter(Boolean).join(' · '),
            badges: html`<${Locality} cloud=${model.cloud} />
                ${inUse && html`<${Badge} tone="primary">${i18n(kind === 'chat' ? 'models.default' : 'models.inUse')}<//>`}
                ${info && !info.reachable && html`<${Badge} tone="warning">${i18n('models.offline')}<//>`}
                ${notServed && html`<${Badge} tone="danger" title=${i18n('models.modelNotServed')}>${i18n('models.notServed')}<//>`}
                ${info?.reachable && (info.capabilities || []).map(name => CAPABILITIES[name.toLowerCase()]).filter(Boolean)
                    .map(([icon, label]) => html`<${Badge} icon=${icon}>${i18n(label)}<//>`)}
                ${info?.reachable && info.context_window > 0 && html`<${Badge} tone="light" title=${i18n('models.ctxTitle')}>
                    ${i18n('models.ctxBadge', { n: formatTokens(info.context_window) })}<//>`}`,
            actions: [
                // Not offered for an embedder: changing it discards every index,
                // and Settings is where that is explained and confirmed.
                kind === 'chat' && !inUse && { label: i18n('models.setDefault'), icon: 'bi-star', onClick: () => use(role, model) },
                kind === 'image' && !inUse && { label: i18n('models.useForImages'), icon: 'bi-image', onClick: () => use(role, model) },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(model) },
            ],
        };
    };

    /** @param {ServedModel} found
     *  @returns {ListRow} */
    const servedRow = found => ({
        key: `served ${found.provider} ${found.url} ${found.name}`, group: 'served', title: found.name,
        detail: [found.provider, found.url].join(' · '),
        button: { label: i18n('models.addServed'), icon: 'bi-plus-lg', onClick: () => add(found) },
    });

    return html`<${List} icon="bi-box" title=${i18n('models.title')}
        add=${{ href: '#/models/edit', label: i18n('models.add') }}
        rows=${models === undefined ? undefined : [...(models || []).map(row), ...served.filter(found => !known(found)).map(servedRow)]}
        empty=${i18n('models.empty')} error=${failed?.message}
        groups=${[['chat', i18n('models.kindChat')], ['embedding', i18n('models.kindEmbedding')], ['image', i18n('models.kindImage')],
                  ['served', i18n('models.kindServed'), i18n('models.servedHint')]]} />`;
}

Pages.define(Models);
}
