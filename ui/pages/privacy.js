/* #/privacy — what is masked on its way to a model (server/app/engine/
 * privacy.py): five views of one draft, each on an address of its own under the
 * page's — what to recognise (the rules with the address book, the models that
 * find what no list names, engine/pii_detect.py), what would leave (the Try
 * box), the dictionary, the rules of the user's own, and the detectors'
 * proposals. The pill row is the title of the view, and its counts say the
 * state of the page.
 *
 * On its own menu entry, not a tab of Settings: masking is a switch you reach
 * for, not a setting you configure once. Which models mask is still each
 * model's own choice, on its page.
 */
'use strict';   // keeps the functions below local to this block
{
/** @typedef {{ text: string, kind: string }} PrivacyEntry */
/** @typedef {{ pattern: string, kind: string, check: string, ignore_case: boolean }} PrivacyRule */
/** @typedef {{ text: string, kind: string, count: number, last?: string }} PrivacySuggestion */
/** @typedef {{ id: string, card: string, secret: boolean, size: number, ready: boolean, loaded: boolean, running: boolean, done: number, error: string | null }} NerModel */

const MB = bytes => Math.round(bytes / 1e6);
const RULES = 'rules';
const LLM = 'llm';
/** What the user edits: the rest (proposals, the detectors' state) is the server's. */
const editable = d => d && ({ dictionary: d.dictionary, contacts: d.contacts, detectors: d.detectors,
                              detector_model: d.detector_model, unload_idle: d.unload_idle,
                              places: d.places, pictures: d.pictures, faces: d.faces,
                              rules: d.rules });

/** The Try box: a text or a file as a masking model would receive them.
 *  Asks the server, so it shows the dictionary and the method as saved, with
 *  the formats and the secrets, and where each placeholder comes from. */
function TryBox() {
    const [text, setText] = useState('');
    const [result, setResult] = useState(null);
    const [busy, setBusy] = useState(false);
    const file = useRef(/** @type {HTMLElement | null} */ (null));
    const run = async () => {
        setBusy(true);
        try {
            setResult(await App.api('POST', '/system/privacy/preview', { text }));
        } catch (error) {
            App.toast(error.message, 'danger');
        } finally {
            setBusy(false);
        }
    };
    // A file of any kind: the server does with it what it does with one sent in
    // a chat — a picture is covered, a document is read by its reader and the
    // text is masked. A picture is downscaled here first, like one attached to
    // a chat; anything else goes as it is, and nothing is uploaded anywhere.
    const pick = async event => {
        const chosen = event.target.files[0];
        event.target.value = '';        // the same file can be picked again
        if (!chosen) return;
        if (chosen.size > MAX_FILE) {
            App.toast(i18n('chat.fileTooLarge', { name: chosen.name }), 'danger');
            return;
        }
        try {
            // By its type or, when the browser gives none, by its name; one the
            // browser cannot draw (HEIC) goes as it is, for the server to say.
            const picture = chosen.type.startsWith('image/') || PICTURE_NAME.test(chosen.name);
            showMaskedFile(picture ? await downscale(chosen, 1280).catch(() => fileData(chosen))
                                   : await fileData(chosen), chosen.name);
        } catch (error) {
            App.toast(i18n('masked.failed', { detail: error.message }), 'danger');
        }
    };
    const sources = Object.entries(result?.sources || {});
    return html`
        <textarea class="form-control mb-2" rows="4" value=${text} placeholder=${i18n('privacy.tryPlaceholder')}
                  aria-label=${i18n('privacy.try')} onInput=${e => { setText(e.target.value); setResult(null); }}></textarea>
        <div class="d-flex flex-wrap gap-2">
            <button type="button" class="btn btn-outline-secondary" disabled=${!text.trim() || busy} onClick=${run}>
                <i class=${'bi ' + (busy ? 'bi-hourglass-split' : 'bi-eye')}></i> ${i18n('privacy.tryButton')}</button>
            <button type="button" class="btn btn-outline-secondary" onClick=${() => file.current?.click()}>
                <i class="bi bi-file-earmark"></i> ${i18n('privacy.tryFile')}</button>
            <input type="file" hidden ref=${file} onChange=${pick} />
        </div>
        ${result && html`<div class="mt-3">
            <div class="form-text mb-1">${i18n('privacy.tryResult', { n: result.count })}
                ${result.ms > 0 && ' ' + i18n('privacy.tryTime', { ms: result.ms })}</div>
            <pre class="inset mb-2 text-wrap">${result.text}</pre>
            ${sources.length > 0 && html`<div class="small">${sources.map(([placeholder, source]) =>
                html`<span class="me-2 text-nowrap" key=${placeholder}><code>${placeholder}</code>
                    <${Badge} tone="light">${i18n('privacy.source_' + source)}<//></span>`)}</div>`}
            ${result.degraded && html`<div class="form-text text-warning-emphasis">
                <i class="bi bi-exclamation-triangle"></i> ${i18n('privacy.degraded')}</div>`}
        </div>`}`;
}

/** @param {{ tone: string, text: string }} props */
const Note = ({ tone, text }) => html`<div class=${'form-text mb-1 text-' + tone + '-emphasis'}>${text}</div>`;

/** A model of the catalog as a box of the list: its size, what it finds
 *  that the others do not, its card and, ticked, its download. Scarica
 *  fetches it without ticking it (a big one, before choosing it); Elimina
 *  takes its disk back, and the server refuses while it is ticked; Libera
 *  takes back its memory, the files kept (the next call loads it again).
 *  @param {{ model: NerModel, packages: boolean, checked: boolean, onChange: (checked: boolean) => void,
 *            onDownload: (id: string) => void, onDelete: (model: NerModel) => void,
 *            onUnload: (id: string) => void }} props */
function NerBox({ model, packages, checked, onChange, onDownload, onDelete, onUnload }) {
    const state = !packages ? ['danger', i18n('privacy.nerPackages')]
        : model.running ? ['secondary', i18n('privacy.nerDownloading', { pct: Math.round(100 * model.done / model.size) })]
        : model.ready ? ['success', i18n('privacy.nerReady')]
        : model.error ? ['warning', i18n('privacy.nerError', { detail: model.error })]
        : ['warning', i18n('privacy.nerMissing')];
    const label = html`${model.id} <span class="text-secondary small text-nowrap">${i18n('privacy.nerSize', { mb: MB(model.size) })}</span>`;
    return html`<${Switch} box label=${label} checked=${checked} onChange=${onChange}>
        <div class="form-text">${model.secret && i18n('privacy.nerSecret') + ' '}
            <a href=${model.card} target="_blank" rel="noopener">${i18n('privacy.nerCard')}</a></div>
        ${(checked || model.running) && html`<${Note} tone=${state[0]} text=${state[1]} />`}
        ${model.loaded && !model.running && html`<${Note} tone="info" text=${i18n('privacy.nerLoaded')} />`}
        ${packages && !model.running && ((!model.ready || !checked) || model.loaded) && html`<div class="mt-1 mb-2">
            ${!model.ready && html`<button type="button" class="btn btn-sm btn-outline-secondary me-2"
                onClick=${() => onDownload(model.id)}><i class="bi bi-download"></i> ${i18n('privacy.nerDownload')}</button>`}
            ${model.ready && html`<button type="button" class="btn btn-sm btn-outline-secondary me-2"
                onClick=${() => onDelete(model)}><i class="bi bi-trash"></i> ${i18n('common.delete')}</button>`}
            ${model.loaded && html`<button type="button" class="btn btn-sm btn-outline-secondary"
                onClick=${() => onUnload(model.id)}><i class="bi bi-memory"></i> ${i18n('privacy.nerUnload')}</button>`}
        </div>`}
    <//>`;
}

/** The dictionary, every row edited in place and saved with the page. A row
 *  just added is shown whatever the filter, and focused, which scrolls the
 *  box to it.
 *  @param {{ entries: PrivacyEntry[], kinds: string[], onChange: (entries: PrivacyEntry[]) => void }} props */
function Dictionary({ entries, kinds, onChange }) {
    const [filter, setFilter] = useState('');
    const [added, setAdded] = useState(0);
    const box = useRef(/** @type {HTMLElement | null} */ (null));
    useEffect(() => { if (added) [...(box.current?.querySelectorAll('input') || [])].pop()?.focus(); }, [added]);
    /** @param {number} index @param {Partial<PrivacyEntry> | null} patch null removes the row */
    const change = (index, patch) => onChange(patch
        ? entries.map((entry, at) => at === index ? { ...entry, ...patch } : entry)
        : entries.filter((_, at) => at !== index));
    const add = () => { onChange([...entries, { text: '', kind: 'NAME' }]); setFilter(''); setAdded(added + 1); };
    const rows = entries.map((entry, index) => ({ entry, index }))
        .filter(({ entry }) => !entry.text || matchesFilter(entry.text, filter));
    return html`
        <div class="d-flex gap-2 mb-2">
            <${SearchBox} value=${filter} onInput=${setFilter} />
            <button type="button" class="btn btn-outline-secondary text-nowrap" onClick=${add}>
                <i class="bi bi-plus-lg"></i> ${i18n('privacy.addEntry')}</button>
        </div>
        <div class="scroll-box" ref=${box}>
            ${rows.map(({ entry, index }) => html`<div class="input-group mb-2" key=${index}>
                <input type="text" class="form-control" value=${entry.text} placeholder=${i18n('privacy.entryPlaceholder')}
                       aria-label=${i18n('privacy.dictionary')} onInput=${e => change(index, { text: e.target.value })} />
                <select class="form-select flex-grow-0 w-auto" value=${entry.kind} aria-label=${i18n('privacy.kind')}
                        onChange=${e => change(index, { kind: e.target.value })}>
                    ${kinds.map(kind => html`<option value=${kind}>${i18n('privacy.kind' + kind)}</option>`)}
                </select>
                <button type="button" class="btn btn-outline-secondary" title=${i18n('common.delete')}
                        aria-label=${i18n('common.delete')} onClick=${() => change(index, null)}><i class="bi bi-x-lg"></i></button>
            </div>`)}
            ${entries.length > 0 && !rows.length && html`<p class="text-secondary mb-2">${i18n('common.noMatch')}</p>`}
        </div>
        <div class="form-text">${i18n('privacy.dictionaryHint')}</div>`;
}

/** The rules of the user's: a regular expression, the kind of placeholder it
 *  earns, and the check that tells a value from a look-alike. The server
 *  compiles it when the page is saved, and refuses what does not compile or
 *  would match everything; what a rule finds is best seen in the Try box, which
 *  uses the rules as saved.
 *  @param {{ rules: PrivacyRule[], kinds: string[], checks: string[],
 *            onChange: (rules: PrivacyRule[]) => void }} props */
function Rules({ rules, kinds, checks, onChange }) {
    const [filter, setFilter] = useState('');
    const [added, setAdded] = useState(0);
    const box = useRef(/** @type {HTMLElement | null} */ (null));
    // The pattern of the row just added, not the checkbox beside it.
    useEffect(() => {
        if (added) [...(box.current?.querySelectorAll('input[type="text"]') || [])].pop()?.focus();
    }, [added]);
    /** @param {number} index @param {Partial<PrivacyRule> | null} patch null removes the row */
    const change = (index, patch) => onChange(patch
        ? rules.map((rule, at) => at === index ? { ...rule, ...patch } : rule)
        : rules.filter((_, at) => at !== index));
    const add = () => {
        onChange([...rules, { pattern: '', kind: 'ID', check: 'none', ignore_case: false }]);
        setFilter('');
        setAdded(added + 1);
    };
    const rows = rules.map((rule, index) => ({ rule, index }))
        .filter(({ rule }) => !rule.pattern || matchesFilter(rule.pattern, filter));
    return html`
        <div class="d-flex gap-2 mb-2">
            <${SearchBox} value=${filter} onInput=${setFilter} />
            <button type="button" class="btn btn-outline-secondary text-nowrap" onClick=${add}>
                <i class="bi bi-plus-lg"></i> ${i18n('privacy.addRule')}</button>
        </div>
        <div class="scroll-box" ref=${box}>
            ${rows.map(({ rule, index }) => html`<div class="input-group mb-2" key=${index}>
                <input type="text" class="form-control font-monospace" value=${rule.pattern}
                       placeholder=${i18n('privacy.rulePlaceholder')} aria-label=${i18n('privacy.rulePattern')}
                       onInput=${e => change(index, { pattern: e.target.value })} />
                <select class="form-select flex-grow-0 w-auto" value=${rule.kind} aria-label=${i18n('privacy.kind')}
                        onChange=${e => change(index, { kind: e.target.value })}>
                    ${kinds.map(kind => html`<option value=${kind}>${i18n('privacy.kind' + kind)}</option>`)}
                </select>
                <select class="form-select flex-grow-0 w-auto" value=${rule.check} aria-label=${i18n('privacy.ruleCheck')}
                        onChange=${e => change(index, { check: e.target.value })}>
                    ${checks.map(check => html`<option value=${check}>${check}</option>`)}
                </select>
                <label class="input-group-text" title=${i18n('privacy.ruleIgnoreCase')}>
                    <input type="checkbox" class="form-check-input mt-0 me-1" checked=${rule.ignore_case}
                           aria-label=${i18n('privacy.ruleIgnoreCase')}
                           onChange=${e => change(index, { ignore_case: e.target.checked })} />
                    <i class="bi bi-fonts" aria-hidden="true"></i>
                </label>
                <button type="button" class="btn btn-outline-secondary" title=${i18n('common.delete')}
                        aria-label=${i18n('common.delete')} onClick=${() => change(index, null)}><i class="bi bi-x-lg"></i></button>
            </div>`)}
            ${rules.length > 0 && !rows.length && html`<p class="text-secondary mb-2">${i18n('common.noMatch')}</p>`}
            ${!rules.length && html`<p class="text-secondary mb-2">${i18n('privacy.noRules')}</p>`}
        </div>
        <div class="form-text">${i18n('privacy.ruleHint')}</div>`;
}

/** The detectors' proposals: a value goes to the dictionary only when added here.
 *  @param {{ suggested: PrivacySuggestion[], onResolve: (entry: PrivacySuggestion, action: string) => void }} props */
function Suggestions({ suggested, onResolve }) {
    const [filter, setFilter] = useState('');
    const shown = suggested.filter(entry => matchesFilter(entry.text, filter));
    return html`
        <p class="form-text mt-0">${i18n('privacy.suggestionsHint')}</p>
        ${!suggested.length ? html`<p class="form-text mb-0">${i18n('privacy.noSuggestions')}</p>` : html`
            <${SearchBox} value=${filter} onInput=${setFilter} />
            ${!shown.length && html`<p class="text-secondary mt-2 mb-0">${i18n('common.noMatch')}</p>`}
            <ul class="list-group scroll-box mt-2">${shown.map(entry => html`
                <li class="list-group-item d-flex flex-wrap align-items-center gap-2" key=${entry.text}>
                    <span class="flex-grow-1 text-break">${entry.text}
                        <${Badge} tone="light">${i18n('privacy.kind' + entry.kind)}<//>
                        <span class="small text-secondary ms-1">${i18n('privacy.seen', { n: entry.count })}</span></span>
                    <button type="button" class="btn btn-sm btn-outline-primary" onClick=${() => onResolve(entry, 'add')}>
                        <i class="bi bi-plus-lg"></i> ${i18n('privacy.addEntry')}</button>
                    <button type="button" class="btn btn-sm btn-outline-secondary" onClick=${() => onResolve(entry, 'ignore')}>
                        ${i18n('privacy.ignore')}</button>
                </li>`)}</ul>`}`;
}

/** @param {{ args: string[] }} props */
function Privacy({ args }) {
    const [stored, setStored] = useState();
    const [draft, setDraft] = useState();
    const [models] = useApi('/models');
    const load = () => App.api('GET', '/system/privacy');
    useEffect(() => { load().then(data => { setStored(data); setDraft(data); }, () => setStored(null)); }, []);
    // While a model downloads: its progress, not the user's edits.
    useInterval(() => load().then(data => setStored(s => ({ ...s, ner_models: data.ner_models,
                                                           ner_packages: data.ner_packages, problem: data.problem })), () => {}),
                stored?.ner_models?.some(m => m.running) ? 2000 : 0);
    // Rows left empty are not entries: dropped on save rather than refused.
    const save = async () => {
        const dictionary = draft.dictionary.filter(entry => entry.text.trim());
        const rules = draft.rules.filter(rule => rule.pattern.trim());
        try {
            const saved = await App.api('PUT', '/system/privacy', { ...editable(draft), dictionary, rules });
            setStored(saved);
            setDraft(saved);
            App.toast(i18n('common.saved'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    /** @param {PrivacySuggestion} entry @param {string} action */
    const resolve = async (entry, action) => {
        try {
            const saved = await App.api('POST', '/system/privacy/suggestions', { text: entry.text, action });
            setStored(saved);
            setDraft(d => ({ ...d, dictionary: action === 'add'
                ? [...d.dictionary, { text: entry.text, kind: entry.kind }] : d.dictionary }));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const set = (key, value) => setDraft({ ...draft, [key]: value });
    // The models' download and deletion answer with the catalog's state only:
    // the user's edits stay as they are.
    const keep = data => setStored(s => ({ ...s, ner_models: data.ner_models,
                                           ner_packages: data.ner_packages, problem: data.problem }));
    /** @param {string} id */
    const download = async id => {
        try {
            keep(await App.api('POST', `/system/privacy/models/${id}/download`));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    /** @param {string} id */
    const unload = async id => {
        try {
            keep(await App.api('POST', `/system/privacy/models/${id}/unload`));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    /** @param {NerModel} model */
    const erase = async model => {
        if (!await confirmDialog({ text: i18n('privacy.nerDeleteConfirm', { id: model.id, mb: MB(model.size) }),
                                   action: i18n('common.delete'), danger: true })) return;
        try {
            keep(await App.api('DELETE', `/system/privacy/models/${model.id}`));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    /** Ticked boxes in the order of the page, so ticking one back is no change.
     *  @param {string} id @param {boolean} on */
    const tick = (id, on) => set('detectors', [RULES, ...stored.ner_models.map(m => m.id), LLM]
        .filter(d => d === id ? on : draft.detectors.includes(d)));
    const ticked = id => !!draft?.detectors.includes(id);
    const nerTicked = draft ? stored.ner_models.filter(m => ticked(m.id)).length : 0;
    // Nothing loaded is nothing to save (as useSettings).
    const dirty = !!stored && JSON.stringify(editable(draft)) !== JSON.stringify(editable(stored));
    // Only a local chat model may find the data: a cloud one would receive it.
    const locals = (models || []).filter(m => (m.kind || 'chat') === 'chat' && !m.cloud);
    // The page is four views of one draft, each on an address of its own under
    // the page's (FormPage `home`), so a link opens the one it names and going
    // from one to the other keeps the draft. The pills carry what each view
    // holds, so the row says the state of the page before it is read: no
    // detector ticked is a 0 beside "what to recognise".
    const asked = args[0] || '';
    const view = ['try', 'dictionary', 'rules', 'suggestions'].includes(asked) ? asked : '';
    const hidden = name => view === name ? '' : ' d-none';
    /** @type {TabItem[]} */
    const views = draft ? [['#/privacy', 'privacy.method', 'bi-search', draft.detectors.length],
                           ['#/privacy/try', 'privacy.try', 'bi-eye'],
                           ['#/privacy/dictionary', 'privacy.dictionary', 'bi-book', draft.dictionary.length],
                           ['#/privacy/rules', 'privacy.myRules', 'bi-funnel', draft.rules.length],
                           ['#/privacy/suggestions', 'privacy.suggestions', 'bi-lightbulb', stored.suggested.length]] : [];

    // The frame is FormPage's own (no pills of Settings above this one): the
    // page is its menu entry, and its views are the row below.
    if (stored === null) return html`<p class="text-danger">${i18n('settings.loadFailed')}</p>`;
    if (!stored) return html`<${Spinner} text=${i18n('common.loading')} />`;
    return html`<${FormPage} dirty=${dirty} home="#/privacy"
                              onSave=${save} onDiscard=${() => setDraft(stored)}>
        ${draft && html`
            <p class="form-text mb-2">${i18n('privacy.intro')} <a href="#/models">${i18n('privacy.introModels')}</a></p>
            <${Tabs} items=${views} />
            <section class=${'page-section' + hidden('')} aria-label=${i18n('privacy.method')}>
                <p class="form-text mt-0">${i18n('privacy.methodHint')}</p>
                <${Switch} box label=${i18n('privacy.rules')} hint=${i18n('privacy.rulesHint')}
                           checked=${ticked(RULES)} onChange=${on => tick(RULES, on)}>
                    ${ticked(RULES) && html`<div class="ms-4 mt-2"><${Switch} label=${i18n('privacy.contacts')}
                        hint=${i18n('privacy.contactsHint')} checked=${draft.contacts}
                        onChange=${checked => set('contacts', checked)} /></div>`}
                <//>
                <${Switch} box label=${i18n('privacy.pictures')} hint=${i18n('privacy.picturesHint')}
                           checked=${draft.pictures} onChange=${checked => set('pictures', checked)}>
                    ${draft.pictures && html`<div class="ms-4 mt-2"><${Switch} label=${i18n('privacy.faces')}
                        hint=${i18n('privacy.facesHint')} checked=${draft.faces}
                        onChange=${checked => set('faces', checked)} /></div>`}
                <//>
                ${stored.ner_models.map(model => html`<${NerBox} key=${model.id} model=${model} packages=${stored.ner_packages}
                    checked=${ticked(model.id)} onChange=${on => tick(model.id, on)}
                    onDownload=${download} onDelete=${erase} onUnload=${unload} />`)}
                ${nerTicked > 1 && html`<div class="mb-3"><${Note} tone="secondary" text=${i18n('privacy.nerSeveral', { n: nerTicked })} /></div>`}
                ${(nerTicked > 0 || stored.ner_models.some(m => m.loaded)) && html`<div class="mb-3"><${Switch} label=${i18n('privacy.unloadIdle')}
                    hint=${i18n('privacy.unloadIdleHint')} checked=${draft.unload_idle}
                    onChange=${checked => set('unload_idle', checked)} /></div>`}
                <${Switch} box label=${i18n('privacy.model')} hint=${i18n('privacy.modelHint')}
                           checked=${ticked(LLM)} onChange=${on => tick(LLM, on)}>
                    ${ticked(LLM) && html`<div class="ms-4 mt-2">
                        <select class="form-select mb-1" value=${draft.detector_model} aria-label=${i18n('privacy.model')}
                                onChange=${e => set('detector_model', e.target.value)}>
                            <option value="">${i18n('privacy.chooseModel')}</option>
                            ${locals.map(m => html`<option value=${m.id}>${localityMark(m)}${m.name} (${m.provider})</option>`)}
                        </select>
                        <${Note} tone="secondary" text=${i18n('privacy.modelSlot')} />
                    </div>`}
                <//>
                ${stored.problem && html`<${Note} tone="warning" text=${i18n('privacy.problem', { detail: stored.problem })} />`}
                ${draft.detectors.some(d => d !== RULES) && html`<div class="mt-3"><${Switch} label=${i18n('privacy.places')}
                    hint=${i18n('privacy.placesHint')} checked=${draft.places} onChange=${checked => set('places', checked)} /></div>`}
                <details class="advanced mt-3">
                    <summary>${i18n('privacy.limits')}</summary>
                    <ul class="mb-0 mt-2">
                        ${['Media', 'Tools', 'Context', 'Quality', 'Images'].map(item =>
                            html`<li key=${item}>${i18n('privacy.limit' + item)}</li>`)}
                    </ul>
                </details>
            </section>
            <section class=${'page-section' + hidden('try')} aria-label=${i18n('privacy.try')}>
                <p class="form-text mt-0">${i18n('privacy.tryHint')}</p>
                <${TryBox} />
            </section>
            <section class=${'page-section' + hidden('dictionary')} aria-label=${i18n('privacy.dictionary')}>
                <${Dictionary} entries=${draft.dictionary} kinds=${draft.kinds}
                              onChange=${dictionary => set('dictionary', dictionary)} />
            </section>
            <section class=${'page-section' + hidden('rules')} aria-label=${i18n('privacy.myRules')}>
                <${Rules} rules=${draft.rules} kinds=${draft.kinds} checks=${draft.checks}
                          onChange=${rules => set('rules', rules)} />
            </section>
            <section class=${'page-section' + hidden('suggestions')} aria-label=${i18n('privacy.suggestions')}>
                <${Suggestions} suggested=${stored.suggested} onResolve=${resolve} />
            </section>`}
    <//>`;
}

Pages.define(Privacy);
}
