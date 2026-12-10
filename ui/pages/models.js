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

const badge = (style, text, title) => html` <span class=${'badge fw-normal ' + style} title=${title}>${text}</span>`;

function Models() {
    const [models, reloadModels] = useApi('/models');
    const [settings, reloadSettings] = useApi('/system/settings');
    // What each local server is serving right now, by model id.
    const [live, setLive] = useState({});

    // Only local providers are asked: their served model and capabilities are
    // live (llama.cpp ignores the configured name), and asking a paid API on
    // every visit would be traffic for nothing.
    useEffect(() => {
        (models || []).filter(model => model.provider === 'ollama' || model.provider === 'llamacpp').forEach(model =>
            App.api('GET', `/models/${encodeURIComponent(model.id)}/probe`).then(
                info => setLive(all => ({ ...all, [model.id]: info })), () => {}));
    }, [models]);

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
        // A llama.cpp router that does not list the configured name will refuse
        // the chat: say so here, not at the first message.
        const notServed = info?.reachable && model.provider === 'llamacpp' && info.served_model === null;
        return {
            key: model.id, href, group: kind, title: model.name,
            detail: [model.provider, (info?.reachable && info.served_model) || model.model, model.base_url].filter(Boolean).join(' · '),
            badges: html`<${Locality} cloud=${model.cloud} />
                ${inUse && badge('text-bg-primary', i18n(kind === 'chat' ? 'models.default' : 'models.inUse'))}
                ${info && !info.reachable && badge('text-bg-warning', i18n('models.offline'))}
                ${notServed && badge('text-bg-danger', i18n('models.notServed'), i18n('models.modelNotServed'))}
                ${info?.reachable && (info.capabilities || []).map(name => CAPABILITIES[name.toLowerCase()]).filter(Boolean)
                    .map(([icon, label]) => html` <span class="badge fw-normal text-bg-secondary"><i class=${'bi ' + icon}></i> ${i18n(label)}</span>`)}
                ${info?.reachable && info.context_window > 0 && badge('text-bg-light border',
                    i18n('models.ctxBadge', { n: formatTokens(info.context_window) }), i18n('models.ctxTitle'))}`,
            actions: [
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                // Not offered for an embedder: changing it discards every index,
                // and Settings is where that is explained and confirmed.
                kind === 'chat' && !inUse && { label: i18n('models.setDefault'), icon: 'bi-star', onClick: () => use(role, model) },
                kind === 'image' && !inUse && { label: i18n('models.useForImages'), icon: 'bi-image', onClick: () => use(role, model) },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(model) },
            ],
        };
    };

    return html`<${List} icon="bi-box" title=${i18n('models.title')}
        add=${{ href: '#/models/edit', label: i18n('models.add') }}
        rows=${models === undefined ? undefined : (models || []).map(row)} empty=${i18n('models.empty')}
        groups=${[['chat', i18n('models.kindChat')], ['embedding', i18n('models.kindEmbedding')], ['image', i18n('models.kindImage')]]} />`;
}

Pages.define(Models);
}
