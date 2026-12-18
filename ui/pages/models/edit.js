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
    api_key: '', supports_vision: true, supports_audio: false, supports_tools: null,
    supports_reasoning: null, reasoning: null, context_window: null, options: {}, masking: 'off',
};

// The chat providers come from the server (GET /models/providers: one module
// each in server/app/engine/providers), so adding one needs nothing here. The
// image generators are a separate field of names: chat and image share
// "openai" for two unrelated endpoints (/v1/chat/completions,
// /v1/images/generations), which is why the kind is stored and not guessed
// from the provider.
const IMAGE_PROVIDERS = [
    { name: 'openai', label: i18n('models.providerImageOpenai'), default_url: 'http://127.0.0.1:8080' },
    { name: 'a1111', label: i18n('models.providerA1111'), default_url: 'http://127.0.0.1:7860' },
];

const camel = key => key.replace(/(^|_)([a-z])/g, (match, separator, letter) => letter.toUpperCase());

// A text the UI may have for one provider, by name: models.provider<Name>,
// models.contextHelp<Name>... A provider without one falls back to the general
// text, so a new one needs no translation to work.
const providerText = (prefix, name, suffix = '') => {
    const key = `models.${prefix}${camel(name)}${suffix}`;
    const text = i18n(key);
    return text === key ? null : text;
};

// What a model of this kind may be. An embedder is local only: indexing sends
// it the contents of the user's documents, and the server refuses a remote one
// whatever is stored.
const providersOf = (kind, chat) => kind === 'image' ? IMAGE_PROVIDERS
    : kind === 'embedding' ? chat.filter(provider => provider.local) : chat;

// The option fields, in the order the form shows them. `hint` is the effective
// default, shown as placeholder so an empty field is honest about what
// happens. No step grid: "step" is a validation rule, and a stored value off
// the grid would make the form refuse to submit.
const OPTION_FIELDS = [
    { key: 'temperature', min: 0, max: 2, hint: '0.7' },
    { key: 'top_p', min: 0, max: 1, hint: '0.9' },
    { key: 'max_tokens', min: 0, int: true },
    { key: 'request_timeout', min: 5, int: true, hint: '600' },
    { key: 'frequency_penalty', min: -2, max: 2, hint: '0' },
    { key: 'presence_penalty', min: -2, max: 2, hint: '0' },
    { key: 'top_k', min: 0, int: true, hint: '40' },
    { key: 'min_p', min: 0, max: 1, hint: '0.05' },
    { key: 'repeat_penalty', min: 0, max: 2, hint: '1.1' },
    { key: 'repeat_last_n', min: -1, int: true, hint: '64' },
];
const IMAGE_FIELDS = [
    { key: 'width', min: 64, int: true, hint: '512' }, { key: 'height', min: 64, int: true, hint: '512' },
    { key: 'steps', min: 1, int: true, hint: '20' }, { key: 'cfg_scale', min: 0, max: 30, hint: '7' },
    { key: 'sampler', text: true, hint: 'euler_a' },
    { key: 'negative_prompt', text: true, hint: i18n('models.optUnset') },
];

// Only the options the provider accepts: an API answers 400 to a parameter it
// does not know. An embedder samples nothing.
function optionSpecs(info, kind) {
    if (kind === 'image') return IMAGE_FIELDS;
    if (kind === 'embedding' || !info) return [];
    // A provider that requires max_tokens falls back to 8192 when it is empty.
    const maxTokens = info.local ? '2048' : info.requires_max_tokens ? '8192' : i18n('models.optUnset');
    return OPTION_FIELDS.filter(spec => info.options.includes(spec.key))
        .map(spec => spec.key === 'max_tokens' ? { ...spec, hint: maxTokens } : spec);
}
// Every key that has a field for SOME provider. These never stay in the JSON
// box: switching to a provider that rejects one must drop it, not carry it
// along to earn a 400.
const KNOWN_OPTIONS = new Set([...OPTION_FIELDS, ...IMAGE_FIELDS].map(spec => spec.key));
const otherOptions = options => Object.fromEntries(Object.entries(options).filter(([key]) => !KNOWN_OPTIONS.has(key)));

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
    const [version, stay] = useStay();
    const [chatProviders] = useApi('/models/providers');
    // Labels in the UI's language where it has one, else the provider's own.
    const chat = (chatProviders || []).map(info => ({ ...info, label: providerText('provider', info.name) || info.label }));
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
        // The form needs the providers to know which window to show at once.
        if (chatProviders === undefined) return;
        const open = data => {
            const loaded = { ...NEW_MODEL, ...data, kind: data.kind || 'chat', options: data.options || {} };
            loaded.extra = JSON.stringify(otherOptions(loaded.options), null, 2);
            setStored(loaded);
            setModel(loaded);
            // A local server is cheap to ask, so its window is shown at once; a
            // paid provider is asked only with the button.
            const remote = (chatProviders || []).find(info => info.name === loaded.provider)?.remote;
            if (id && loaded.kind === 'chat' && !remote) detectContext(false);
        };
        if (!id) return open({});
        App.api('GET', `/models/${encodeURIComponent(id)}`).then(open, () => {
            App.toast(i18n('models.notFound'), 'danger');
            location.hash = '#/models';
        });
    }, [id, chatProviders, version]);
    if (!model) return html`<${FormPage} loading />`;

    const { kind, provider } = model;
    const choicesOf = nextKind => providersOf(nextKind, chat);
    // The chat provider's description; an image generator has none.
    const info = kind === 'image' ? null : chat.find(other => other.name === provider);
    const specs = optionSpecs(info, kind);
    // The address follows the provider only while it is still one this form
    // filled in: a hand-typed one is the thing the user cannot get back.
    const isDefaultUrl = url => [...IMAGE_PROVIDERS, ...chat].some(other => other.default_url === url);
    const urlFor = (nextProvider, nextKind) => !model.base_url.trim() || isDefaultUrl(model.base_url.trim())
        ? choicesOf(nextKind).find(other => other.name === nextProvider)?.default_url || '' : model.base_url;
    const changeKind = next => {
        const keep = choicesOf(next).some(other => other.name === provider) ? provider : choicesOf(next)[0]?.name;
        set({ kind: next, provider: keep, base_url: urlFor(keep, next) });
        setFound(null);
    };
    const changeProvider = next => {
        // A key saved for another provider must not follow the model to a
        // command (the CLI), which would use it instead of its own login and fail.
        const command = choicesOf(kind).find(other => other.name === next)?.command;
        set({ provider: next, base_url: urlFor(next, kind), ...(command && { api_key: '' }) });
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
            // Asked the provider's way. The key may be the mask: the server
            // then uses the stored one, and only towards this model's own address.
            setFound(await App.api('POST', `/models/${encodeURIComponent(provider)}/available`,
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
            // Some providers need a name on the wire even when it is ignored.
            model: model.model.trim() || info?.default_model || '',
            options: { ...otherOptions(other), ...fields },
        });
        try {
            if (id) await App.api('PUT', `/models/${encodeURIComponent(id)}`, data);
            else await App.api('POST', '/models', data);
            App.toast(i18n('models.saved'));
            stay('#/models/edit/' + encodeURIComponent(data.id));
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
    // base_url holds an executable: no address, no key field.
    const cli = !!info?.command;
    const nameHint = kind === 'image' ? i18n('models.modelImageHint') : providerText('model', provider, 'Hint') || '';
    const namePlaceholder = kind === 'image' ? i18n('models.modelImagePlaceholder')
        : providerText('model', provider, 'Placeholder') || i18n(kind === 'embedding' ? 'models.modelEmbedPlaceholder' : 'models.modelPlaceholder');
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
    const optionsHelp = kind === 'image' ? i18n(provider === 'a1111' ? 'models.optionsA1111Help' : 'models.optionsImageOpenaiHelp')
        : providerText('options', provider, 'Help') || i18n(info?.remote ? 'models.optionsRemoteHelp' : 'models.optionsLocalHelp');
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
            <${Field} label=${i18n('models.contextWindow')}
                    hint=${providerText('contextHelp', provider) || (info?.remote ? i18n('models.contextHelpRemote') : '')}>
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
            <div class="form-text mb-3">${optionsHelp}</div>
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
            <${Field} label=${i18n('models.provider')} hint=${kind !== 'image' && providerText('providerHelp', provider)}>
                <select class="form-select" value=${provider} onChange=${e => changeProvider(e.target.value)}>
                    ${choicesOf(kind).map(other => html`<option value=${other.name}>${other.label}</option>`)}
                </select>
            <//>
            <${Field} label=${i18n(cli ? 'models.executable' : 'models.baseUrl')}>
                <input type="text" class="form-control" value=${model.base_url} required autocomplete="url"
                       onInput=${e => set({ base_url: e.target.value })} />
            <//>
            ${!cli && html`<${Field} label=${i18n('models.apiKey')}
                    hint=${i18n('models.apiKeyHint')}>
                <${SecretField} value=${model.api_key} onInput=${value => set({ api_key: value })} />
            <//>`}
            <${Field} label=${i18n('models.modelName')} hint=${nameHint}>
                <div class="input-group">
                    <input type="text" class="form-control" value=${model.model} placeholder=${namePlaceholder}
                           required=${kind !== 'image' && !info?.default_model} onInput=${e => set({ model: e.target.value })} />
                    ${info?.lists_models && html`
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
            ${isChat && html`<${Field} label=${html`${i18n('models.masking')}${id && html`<${Locality} cloud=${stored.cloud} />`}`}
                    hint=${html`${i18n('models.maskingHint')} <a href="#/settings/privacy">${i18n('models.maskingSettings')}</a>`}>
                <select class="form-select" value=${model.masking} onChange=${e => set({ masking: e.target.value })}>
                    ${['off', 'on', 'always'].map(state => html`<option value=${state}>${i18n('models.masking_' + state)}</option>`)}
                </select>
            <//>`}
        <//>
    <//>`;
}

Pages.define(ModelEdit);
}
