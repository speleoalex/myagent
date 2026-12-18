/* #/settings/privacy — what is masked on its way to a model (server/app/engine/
 * privacy.py): the dictionary, the address book, and the Try box that shows
 * what would leave. Which models mask is each model's own choice, on its page.
 */
'use strict';   // keeps the functions below local to this block
{
/** @typedef {{ text: string, kind: string }} PrivacyEntry */

/** The Try box: a text as a masking model would receive it. Asks the server,
 *  so it shows the dictionary as saved, with the formats and the secrets. */
function TryBox() {
    const [text, setText] = useState('');
    const [result, setResult] = useState(null);
    const run = async () => {
        try {
            setResult(await App.api('POST', '/system/privacy/preview', { text }));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    return html`
        <textarea class="form-control mb-2" rows="4" value=${text} placeholder=${i18n('privacy.tryPlaceholder')}
                  aria-label=${i18n('privacy.try')} onInput=${e => { setText(e.target.value); setResult(null); }}></textarea>
        <button type="button" class="btn btn-outline-secondary" disabled=${!text.trim()} onClick=${run}>
            <i class="bi bi-eye"></i> ${i18n('privacy.tryButton')}</button>
        ${result && html`<div class="mt-3">
            <div class="form-text mb-1">${i18n('privacy.tryResult', { n: result.count })}</div>
            <pre class="inset mb-0 text-wrap">${result.text}</pre>
        </div>`}`;
}

function Privacy() {
    const [stored, setStored] = useState();
    const [draft, setDraft] = useState();
    useEffect(() => {
        App.api('GET', '/system/privacy').then(data => { setStored(data); setDraft(data); }, () => setStored(null));
    }, []);
    // Rows left empty are not entries: dropped on save rather than refused.
    const save = async () => {
        const dictionary = draft.dictionary.filter(entry => entry.text.trim());
        try {
            const saved = await App.api('PUT', '/system/privacy', { ...draft, dictionary });
            setStored(saved);
            setDraft(saved);
            App.toast(i18n('common.saved'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    /** @param {number} index @param {Partial<PrivacyEntry> | null} patch null removes the row */
    const change = (index, patch) => setDraft({ ...draft, dictionary: patch
        ? draft.dictionary.map((entry, at) => at === index ? { ...entry, ...patch } : entry)
        : draft.dictionary.filter((_, at) => at !== index) });
    const add = () => setDraft({ ...draft, dictionary: [...draft.dictionary, { text: '', kind: 'NAME' }] });
    const dirty = JSON.stringify(draft) !== JSON.stringify(stored);

    return html`<${SettingsPage} ready=${!!stored} failed=${stored === null} dirty=${dirty} onSave=${save}
                                 onDiscard=${() => setDraft(stored)}>
        ${draft && html`
            <${Section} icon="bi-incognito" title=${i18n('privacy.masking')}>
                <p>${i18n('privacy.intro')} <a href="#/models">${i18n('privacy.introModels')}</a></p>
                <div class="form-label">${i18n('privacy.dictionary')}</div>
                ${draft.dictionary.map((entry, index) => html`<div class="input-group mb-2" key=${index}>
                    <input type="text" class="form-control" value=${entry.text} placeholder=${i18n('privacy.entryPlaceholder')}
                           aria-label=${i18n('privacy.dictionary')} onInput=${e => change(index, { text: e.target.value })} />
                    <select class="form-select flex-grow-0 w-auto" value=${entry.kind} aria-label=${i18n('privacy.kind')}
                            onChange=${e => change(index, { kind: e.target.value })}>
                        ${draft.kinds.map(kind => html`<option value=${kind}>${i18n('privacy.kind' + kind)}</option>`)}
                    </select>
                    <button type="button" class="btn btn-outline-secondary" title=${i18n('common.delete')}
                            aria-label=${i18n('common.delete')} onClick=${() => change(index, null)}><i class="bi bi-x-lg"></i></button>
                </div>`)}
                <button type="button" class="btn btn-outline-secondary mb-1" onClick=${add}>
                    <i class="bi bi-plus-lg"></i> ${i18n('privacy.addEntry')}</button>
                <div class="form-text mb-3">${i18n('privacy.dictionaryHint')}</div>
                <${Switch} label=${i18n('privacy.contacts')} hint=${i18n('privacy.contactsHint')}
                           checked=${draft.contacts} onChange=${checked => setDraft({ ...draft, contacts: checked })} />
            <//>
            <${Section} icon="bi-eye" title=${i18n('privacy.try')}>
                <p class="form-text mt-0">${i18n('privacy.tryHint')}</p>
                <${TryBox} />
            <//>
            <${Section} icon="bi-exclamation-triangle" title=${i18n('privacy.limits')}>
                <ul class="mb-0">
                    ${['Media', 'Tools', 'Context', 'Quality', 'Images'].map(item =>
                        html`<li key=${item}>${i18n('privacy.limit' + item)}</li>`)}
                </ul>
            <//>`}
    <//>`;
}

Pages.define(Privacy);
}
