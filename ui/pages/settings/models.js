/* #/settings/models — which model does what: the default one that answers,
 * the embedder of the semantic search, the image model, and where the local
 * backends are.
 */
'use strict';   // keeps the functions below local to this block
{
// Where the server starts from, for the "changed" count of the Advanced block.
// A copy of the Settings defaults in server/app/models.py: if the two drift
// apart, the only effect is a wrong count.
const DEFAULTS = {
    ollama_base_url: 'http://localhost:11434',
    llamacpp_base_url: 'http://localhost:8080',
    context_compact_at: 0.9,
};

function Models({ s, models }) {
    const settings = s.draft;
    const [index, reloadIndex] = useApi('/index/status');
    // A new embedder starts a new index.
    useEffect(() => { if (s.saves) reloadIndex(); }, [s.saves]);
    const percent = Math.round((settings.context_compact_at ?? DEFAULTS.context_compact_at) * 100);

    // A config written before `kind` existed has always been a chat model.
    const ofKind = kind => models.filter(m => (m.kind || 'chat') === kind);
    const isLocal = m => m.local;
    // The same mark as the lists and the other pickers: an <option> holds text
    // only, so the badge becomes the emoji localityMark prefixes.
    const options = list => list.map(m => html`<option value=${m.id}>${localityMark(m)}${m.name} (${m.provider})</option>`);
    const pick = key => e => s.set(key, e.target.value || null);

    // Only a local model can embed: indexing sends the content of every
    // document to it, and the server refuses a remote one whatever is stored.
    const embedders = ofKind('embedding').filter(isLocal);
    const embedder = settings.embedding_model_id;
    // An embedder registered as "chat" before the Embedding kind existed still
    // works. It stays listed while in use, or saving would silently drop it.
    const legacy = embedder && embedder !== 'local' && !embedders.some(m => m.id === embedder)
        && models.find(m => m.id === embedder && isLocal(m));
    const images = ofKind('image');

    const advanced = html`
        <${Field} label=${i18n('settings.embeddingModel')} hint=${i18n('settings.embeddingModelHint')}>
            <select class="form-select" value=${embedder || ''} onChange=${pick('embedding_model_id')}>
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

        <${Field} label=${i18n('settings.imageModel')}
                  hint=${i18n(images.length ? 'settings.imageModelHint' : 'settings.noImageModelHint')}>
            <select class="form-select" value=${settings.image_model_id || ''} onChange=${pick('image_model_id')}>
                <option value="">${i18n('settings.noImageModel')}</option>
                ${options(images)}
            </select>
        <//>

        <div class="row g-3 mb-3">
            ${[['ollama_base_url', 'settings.ollamaUrl'], ['llamacpp_base_url', 'settings.llamacppUrl']].map(([key, label]) => html`
                <${Field} class="col-sm-6" label=${i18n(label)}>
                    <input type="text" class="form-control" value=${settings[key] ?? DEFAULTS[key]}
                           onInput=${e => s.set(key, e.target.value)} />
                <//>`)}
        </div>

        <${Field} label=${`${i18n('settings.contextCompact')} ${percent}%`} hint=${i18n('settings.contextCompactHint')}>
            <input type="range" class="form-range d-block" min="50" max="95" step="5" value=${percent}
                   onInput=${e => s.set('context_compact_at', Number(e.target.value) / 100)} />
        <//>`;

    return html`<${Section} advanced=${advanced}
            changed=${countChanged(settings, ['embedding_model_id', 'image_model_id', ...Object.keys(DEFAULTS)], DEFAULTS)}>
        <${Field} label=${i18n('settings.defaultModel')} hint=${i18n('settings.defaultModelHint')}>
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

function SettingsModels() {
    const s = useSettings();
    const [models] = useApi('/models');
    const ready = !!s.stored && models !== undefined;
    const save = async () => {
        // Said before the save, not after hours of re-indexing.
        if (s.draft.embedding_model_id !== s.stored.embedding_model_id && s.stored.embedding_model_id && !await confirmDialog({
            text: i18n('settings.embeddingModelChanged'), action: i18n('settings.embeddingChange'), danger: true })) return;
        if (await s.save()) App.toast(i18n('common.saved'));
    };
    return html`<${SettingsPage} tab="#/settings/models" s=${s} ready=${ready} onSave=${save}>
        ${ready && html`<${Models} s=${s} models=${models || []} />`}
    <//>`;
}

Pages.define(SettingsModels);
}
