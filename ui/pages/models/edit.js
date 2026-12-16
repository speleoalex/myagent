/* #/models/edit/<id> edits a model; #/models/edit adds one.
 *
 * In view: what it is for, where it lives, which model, its name. The fields
 * go in the order one fills them in: provider, address and key, then "Find
 * models" asks that server what it serves. Everything else is under Advanced.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_MODEL = {
    id: '', name: '', kind: 'chat', provider: 'ollama', model: '', base_url: 'http://localhost:11434',
    api_key: '', api_format: 'openai', supports_vision: true, supports_audio: false, supports_tools: null,
    supports_reasoning: null, reasoning: null, context_window: null, options: {},
};

// What a model of each kind may be. Chat and image share the name "openai" for
// two unrelated endpoints (/v1/chat/completions, /v1/images/generations), which
// is why the kind is stored and not guessed from the provider. An embedder is
// local only: indexing sends it the contents of the user's documents, and the
// server refuses a remote one whatever is stored.
const providersOf = kind => ({
    chat: [['ollama', 'Ollama'], ['llamacpp', 'llama.cpp'], ['openai', i18n('models.providerOpenai')],
           ['anthropic', i18n('models.providerAnthropic')], ['claude_code', i18n('models.providerClaudeCode')]],
    embedding: [['ollama', 'Ollama'], ['llamacpp', 'llama.cpp']],
    image: [['openai', i18n('models.providerImageOpenai')], ['a1111', i18n('models.providerA1111')]],
}[kind]);

// The address a provider is usually at. Split by kind because "openai" is two
// different servers: the chat API, or a local sd-server.
const DEFAULT_URLS = {
    image: { openai: 'http://127.0.0.1:8080', a1111: 'http://127.0.0.1:7860' },
    chat: { ollama: 'http://localhost:11434', llamacpp: 'http://localhost:8080', openai: 'https://api.openai.com/v1',
            anthropic: 'https://api.anthropic.com', claude_code: 'claude' },
};
const defaultUrl = (provider, kind) => DEFAULT_URLS[kind === 'image' ? 'image' : 'chat'][provider] || '';
const isDefaultUrl = url => Object.values(DEFAULT_URLS).some(urls => Object.values(urls).includes(url));

const isRemote = provider => provider === 'openai' || provider === 'anthropic';
// Whose endpoint can list what it serves. A llama.cpp router picks the model
// by this name; a plain llama-server serves one and ignores it.
const listsModels = (provider, kind) => kind !== 'image' && provider !== 'claude_code';

// The sampling and runtime options a provider accepts, mirroring the allow-list
// in llm_provider._build_payload: a remote API answers 400 to a parameter it
// does not know, so the extended local ones are only offered for local
// providers. `hint` is the effective default, shown as placeholder so an empty
// field is honest about what happens.
function optionSpecs(provider, kind) {
    if (kind === 'image') {
        return [
            { key: 'width', min: 64, int: true, hint: '512' }, { key: 'height', min: 64, int: true, hint: '512' },
            { key: 'steps', min: 1, int: true, hint: '20' }, { key: 'cfg_scale', min: 0, max: 30, hint: '7' },
            { key: 'sampler', text: true, hint: 'euler_a' },
            { key: 'negative_prompt', text: true, hint: i18n('models.optUnset') },
        ];
    }
    // An embedder samples nothing.
    if (kind === 'embedding') return [];
    // The CLI exposes no sampler: the only setting left is how long to wait.
    if (provider === 'claude_code') return [{ key: 'request_timeout', min: 5, int: true, hint: '600' }];
    const local = provider === 'ollama' || provider === 'llamacpp';
    const anthropic = provider === 'anthropic';
    return [
        { key: 'temperature', min: 0, max: 2, hint: '0.7' },
        { key: 'top_p', min: 0, max: 1, hint: '0.9' },
        // Anthropic requires max_tokens: empty falls back to the provider's 8192.
        { key: 'max_tokens', min: 0, int: true, hint: local ? '2048' : anthropic ? '8192' : i18n('models.optUnset') },
        { key: 'request_timeout', min: 5, int: true, hint: '600' },
        // The Messages API has no frequency or presence penalty.
        ...(anthropic ? [] : [{ key: 'frequency_penalty', min: -2, max: 2, hint: '0' },
                              { key: 'presence_penalty', min: -2, max: 2, hint: '0' }]),
        ...(local || anthropic ? [{ key: 'top_k', min: 0, int: true, hint: '40' }] : []),
        ...(local ? [{ key: 'min_p', min: 0, max: 1, hint: '0.05' }, { key: 'repeat_penalty', min: 0, max: 2, hint: '1.1' },
                     { key: 'repeat_last_n', min: -1, int: true, hint: '64' }] : []),
    ];
}
// Every key that has a field for SOME provider. These never stay in the JSON
// box: switching to a provider that rejects one must drop it, not carry it
// along to earn a 400.
const knownOptions = () => new Set(['ollama', 'openai'].flatMap(provider => optionSpecs(provider, 'chat'))
    .concat(optionSpecs('', 'image')).map(spec => spec.key));
const otherOptions = options => Object.fromEntries(Object.entries(options).filter(([key]) => !knownOptions().has(key)));

// temperature -> models.optTemperature, model_max -> models.ctxSourceModelMax
// The option fields have no step grid: "step" is a validation rule, and a
// stored value off the grid would make the form refuse to submit.

const camel = key => key.replace(/(^|_)([a-z])/g, (match, separator, letter) => letter.toUpperCase());

// yes / no / let the server decide, for a field that is true, false or null.
function TriState({ label, hint, value, onChange, options }) {
    return html`<${Field} label=${label} hint=${hint}>
        <select class="form-select" value=${String(value ?? null)} onChange=${e => onChange(JSON.parse(e.target.value))}>
            ${options.map(([state, text]) => html`<option value=${String(state)}>${i18n(text)}</option>`)}
        </select>
    <//>`;
}

function ModelEdit({ args }) {
    const [id] = args;
    // `stored` is the model as loaded, `model` as edited. Both carry `extra`:
    // the options with no field of their own, as the JSON text being typed.
    const [stored, setStored] = useState();
    const [model, setModel] = useState();
    const [found, setFound] = useState(null);
    const [context, setContext] = useState(null);
    const set = patch => setModel(current => ({ ...current, ...patch }));

    const detectContext = async refresh => {
        setContext('probing');
        try {
            setContext(await App.api('GET', `/models/${encodeURIComponent(id)}/probe${refresh ? '?refresh=true' : ''}`));
        } catch (error) {
            setContext('failed');
        }
    };
    useEffect(() => {
        const open = data => {
            const loaded = { ...NEW_MODEL, ...data, kind: data.kind || 'chat', options: data.options || {} };
            loaded.extra = JSON.stringify(otherOptions(loaded.options), null, 2);
            setStored(loaded);
            setModel(loaded);
            // A local server is cheap to ask, so its window is shown at once; a
            // paid provider is asked only with the button.
            if (id && loaded.kind === 'chat' && !isRemote(loaded.provider)) detectContext(false);
        };
        if (!id) return open({});
        App.api('GET', `/models/${encodeURIComponent(id)}`).then(open, () => {
            App.toast(i18n('models.notFound'), 'danger');
            location.hash = '#/models';
        });
    }, [id]);
    if (!model) return html`<div class="spinner-border spinner-border-sm"></div>`;

    const { kind, provider } = model;
    const specs = optionSpecs(provider, kind);
    // The address follows the provider only while it is still one this form
    // filled in: a hand-typed one is the thing the user cannot get back.
    const urlFor = (nextProvider, nextKind) =>
        !model.base_url.trim() || isDefaultUrl(model.base_url.trim()) ? defaultUrl(nextProvider, nextKind) : model.base_url;
    const changeKind = next => {
        const keep = providersOf(next).some(([value]) => value === provider) ? provider : providersOf(next)[0][0];
        set({ kind: next, provider: keep, base_url: urlFor(keep, next) });
        setFound(null);
    };
    const changeProvider = next => {
        // A key saved for another provider must not follow the model to the
        // CLI, which would use it instead of its own login and fail.
        set({ provider: next, base_url: urlFor(next, kind), ...(next === 'claude_code' && { api_key: '' }) });
        setFound(null);
    };
    const changeName = name => set({ name, ...(!id && { id: App.slugify(name) }) });
    const setOption = (spec, raw) => {
        const value = raw.trim() === '' ? undefined : spec.text ? raw.trim() : spec.int ? parseInt(raw, 10) : parseFloat(raw);
        const { [spec.key]: dropped, ...rest } = model.options;
        set({ options: value === undefined || Number.isNaN(value) ? rest : { ...rest, [spec.key]: value } });
    };

    const findModels = async () => {
        setFound('finding');
        try {
            // An Ollama or llama.cpp server answers the same /v1/models as a
            // remote API. The key may be the mask: the server then uses the
            // stored one, and only towards this model's own address.
            setFound(await App.api('POST', `/models/${provider === 'anthropic' ? 'anthropic' : 'openai'}/available`,
                { base_url: model.base_url.trim(), api_key: model.api_key, model_id: id || null }));
        } catch (error) {
            setFound(null);
            App.toast(`${i18n('models.remoteError')}: ${error.message}`, 'danger');
        }
    };
    const pick = name => {
        set({ model: name, ...(!model.name.trim() && { name, id: id || App.slugify(name) }) });
        setFound(null);
    };

    const save = async () => {
        let other;
        try {
            other = JSON.parse(model.extra || '{}');
        } catch (error) {
            return App.toast(i18n('models.invalidOptions'), 'danger');
        }
        const { extra, ...data } = model;
        // Only the options this provider has a field for: one typed for the
        // previous provider is dropped here.
        const fields = Object.fromEntries(specs.filter(spec => spec.key in model.options).map(spec => [spec.key, model.options[spec.key]]));
        Object.assign(data, {
            id: model.id.trim(), name: model.name.trim(), base_url: model.base_url.trim(),
            // llama.cpp needs some name on the wire; a plain server ignores it.
            model: model.model.trim() || (kind !== 'image' && provider === 'llamacpp' ? 'default' : ''),
            options: { ...otherOptions(other), ...fields },
        });
        try {
            if (id) await App.api('PUT', `/models/${encodeURIComponent(id)}`, data);
            else await App.api('POST', '/models', data);
            App.toast(i18n('models.saved'));
            Pages.unsaved = false;
            location.hash = '#/models';
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const remove = async () => {
        if (!await confirmDialog({ text: i18n('models.confirmDelete', { name: stored.name }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/models/${encodeURIComponent(id)}`);
            App.toast(i18n('models.deleted'));
            Pages.unsaved = false;
            location.hash = '#/models';
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };

    const isChat = kind === 'chat';
    const cli = provider === 'claude_code';
    const nameHint = kind === 'image' ? i18n('models.modelImageHint') : provider === 'llamacpp' ? i18n('models.modelLlamacppHint') : '';
    const namePlaceholder = i18n(cli ? 'models.modelClaudeCodePlaceholder'
        : provider === 'llamacpp' && kind !== 'image' ? 'models.modelLlamacppPlaceholder'
        : { image: 'models.modelImagePlaceholder', embedding: 'models.modelEmbedPlaceholder' }[kind] || 'models.modelPlaceholder');
    // The probe reads the stored config: after a provider switch its answer is
    // about the old one until the form is saved.
    const unsavedTarget = provider !== stored.provider || kind !== stored.kind;
    const contextLine = !id ? i18n('models.contextNewHint')
        : unsavedTarget ? i18n('models.contextSaveFirst')
        : context === 'probing' ? i18n('models.contextProbing')
        : context === 'failed' ? i18n('models.contextProbeFailed')
        : !context ? i18n('models.contextDetectHint')
        : !context.reachable ? i18n('models.serverOffline')
        : [i18n('models.contextEffective', { n: context.context_window, k: formatTokens(context.context_window), src: i18n('models.ctxSource' + camel(context.context_source)) }),
           context.n_ctx_max && i18n('models.contextMax', { k: formatTokens(context.n_ctx_max) })].filter(Boolean).join(' · ');
    const optionsHelp = kind === 'image' ? (provider === 'a1111' ? 'models.optionsA1111Help' : 'models.optionsImageOpenaiHelp')
        : cli ? 'models.optionsClaudeCodeHelp' : isRemote(provider) ? 'models.optionsRemoteHelp' : 'models.optionsLocalHelp';
    const changed = ['supports_vision', 'supports_audio', 'supports_tools', 'supports_reasoning', 'reasoning', 'context_window']
        .filter(key => isChat && model[key] !== NEW_MODEL[key]).length + Object.keys(model.options).length;

    const advanced = html`
        <${Field} label=${i18n('common.id')}>
            <input type="text" class="form-control" value=${model.id} readonly=${!!id} required pattern="[a-z0-9_\\-]+"
                   onInput=${e => set({ id: e.target.value })} />
        <//>
        ${isChat && html`
            <div class="form-label">${i18n('models.capabilities')}</div>
            ${[['supports_vision', 'models.supportsVision'], ['supports_audio', 'models.supportsAudio']].map(([key, label]) => html`
                <label class="form-check">
                    <input class="form-check-input" type="checkbox" checked=${model[key]}
                           onChange=${e => set({ [key]: e.target.checked })} />
                    <span class="form-check-label">${i18n(label)}</span>
                </label>`)}
            <div class="form-text mb-3">${i18n('models.capabilitiesHelp')}</div>
            <${TriState} label=${i18n('models.toolCalling')} hint=${i18n('models.toolCallingHelp')}
                value=${model.supports_tools} onChange=${value => set({ supports_tools: value })}
                options=${[[null, 'models.toolsAuto'], [true, 'models.toolsNative'], [false, 'models.toolsText']]} />
            <${TriState} label=${i18n('models.reasoning')} hint=${i18n('models.reasoningHelp')}
                value=${model.supports_reasoning} onChange=${value => set({ supports_reasoning: value })}
                options=${[[null, 'models.reasoningAuto'], [true, 'models.reasoningYes'], [false, 'models.reasoningNo']]} />
            <${TriState} label=${i18n('models.reasoningDefault')} hint=${i18n('models.reasoningDefaultHelp')}
                value=${model.reasoning} onChange=${value => set({ reasoning: value })}
                options=${[[null, 'models.reasoningDefaultAuto'], [true, 'models.reasoningDefaultOn'], [false, 'models.reasoningDefaultOff']]} />
            <${Field} label=${i18n('models.contextWindow')} hint=${i18n({
                    ollama: 'models.contextHelpOllama', llamacpp: 'models.contextHelpLlamacpp', openai: 'models.contextHelpRemote',
                    anthropic: 'models.contextHelpAnthropic', claude_code: 'models.contextHelpClaudeCode' }[provider])}>
                <div class="input-group">
                    <input type="number" class="form-control" min="0" step="1024" value=${model.context_window || ''}
                           placeholder=${i18n('models.contextAuto')}
                           onChange=${e => set({ context_window: parseInt(e.target.value, 10) || null })} />
                    <span class="input-group-text">${i18n('models.tokensUnit')}</span>
                    ${id && html`<button type="button" class="btn btn-outline-secondary" disabled=${unsavedTarget}
                                         onClick=${() => detectContext(true)}>
                        <i class="bi bi-arrow-clockwise"></i> ${i18n('models.contextDetect')}</button>`}
                </div>
                <div class="form-text">${contextLine}</div>
            <//>`}
        ${specs.length > 0 && html`
            <div class="form-label">${i18n('models.options')}</div>
            <div class="row g-2">
                ${specs.map(spec => html`<label class="col-6 col-md-4" key=${provider + spec.key}>
                    <span class="small">${i18n('models.opt' + camel(spec.key))}</span>
                    <input type=${spec.text ? 'text' : 'number'} class="form-control" value=${model.options[spec.key] ?? ''}
                           min=${spec.min} max=${spec.max} step=${spec.text ? undefined : spec.int ? 1 : 'any'}
                           placeholder=${spec.hint} onChange=${e => setOption(spec, e.target.value)} />
                </label>`)}
            </div>
            <div class="form-text mb-3">${i18n(optionsHelp)}</div>
            <${Field} label=${i18n('models.optionsAdvanced')} hint=${i18n('models.optionsAdvancedHelp')}>
                <textarea class="form-control font-monospace" rows="3" value=${model.extra}
                          onInput=${e => set({ extra: e.target.value })}></textarea>
            <//>`}`;

    return html`<${FormPage} title=${id ? stored.name : i18n('models.addTitle')} back="#/models"
            dirty=${JSON.stringify(model) !== JSON.stringify(stored)} onSave=${save}
            saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
        <${Section} advanced=${advanced} changed=${changed}>
            <${Field} label=${i18n('models.kind')} hint=${i18n('models.kindHelp')}>
                <select class="form-select" value=${kind} onChange=${e => changeKind(e.target.value)}>
                    <option value="chat">${i18n('models.kindChat')}</option>
                    <option value="embedding">${i18n('models.kindEmbedding')}</option>
                    <option value="image">${i18n('models.kindImage')}</option>
                </select>
            <//>
            <${Field} label=${i18n('models.provider')} hint=${cli && i18n('models.claudeCodeHelp')}>
                <select class="form-select" value=${provider} onChange=${e => changeProvider(e.target.value)}>
                    ${providersOf(kind).map(([value, label]) => html`<option value=${value}>${label}</option>`)}
                </select>
            <//>
            <${Field} label=${i18n(cli ? 'models.executable' : 'models.baseUrl')}>
                <input type="text" class="form-control" value=${model.base_url} required autocomplete="url"
                       onInput=${e => set({ base_url: e.target.value })} />
            <//>
            ${!cli && html`<${Field} label=${i18n('models.apiKey')}
                    hint=${i18n('models.apiKeyHint') + (stored.api_key ? ' ' + i18n('models.apiKeyKeep') : '')}>
                <${SecretField} value=${model.api_key} onInput=${value => set({ api_key: value })} />
            <//>`}
            <${Field} label=${i18n('models.modelName')} hint=${nameHint}>
                <div class="input-group">
                    <input type="text" class="form-control" value=${model.model} placeholder=${namePlaceholder}
                           required=${kind !== 'image' && provider !== 'llamacpp'} onInput=${e => set({ model: e.target.value })} />
                    ${listsModels(provider, kind) && html`
                        <button type="button" class="btn btn-outline-secondary" disabled=${found === 'finding'}
                                aria-expanded=${Array.isArray(found)} onClick=${() => Array.isArray(found) ? setFound(null) : findModels()}>
                            <i class="bi bi-search"></i> ${i18n('models.find')}</button>`}
                </div>
            <//>
            ${Array.isArray(found) && html`<div class="found-models mb-3">
                ${found.length === 0 && html`<div class="text-secondary p-2">${i18n('models.noneFound')}</div>`}
                ${found.map(name => html`<button type="button" class=${name === model.model ? 'active' : ''}
                                                 onClick=${() => pick(name)}>${name}</button>`)}
            </div>`}
            <${Field} label=${i18n('common.name')}>
                <input type="text" class="form-control" value=${model.name} required onInput=${e => changeName(e.target.value)} />
            <//>
        <//>
    <//>`;
}

Pages.define(ModelEdit);
}
