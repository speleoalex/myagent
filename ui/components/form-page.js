/** For a form that stays open after a save. `stay(url)` shows the saved thing
 *  on its own URL: for a new one that is where it lives from now on, and the
 *  address replaces the empty form's, so Back does not return to it. On the
 *  same URL `version` changes instead: it goes among the deps of the effect
 *  that loads the form, which then shows what the server stored.
 *  @returns {[version: number, stay: (url: string) => void]} */
function useStay() {
    const [version, setVersion] = useState(0);
    const stay = url => {
        Pages.unsaved = false;
        if (location.hash === url) setVersion(version + 1);
        else location.replace(url);
    };
    return [version, stay];
}

/** A page that edits one thing: title, fields, and a bar that stays in view
 *  with Save. Nothing is written before Save, which is there only while
 *  something changed, and Save leaves the page open.
 *  `dirty` says there are unsaved changes: leaving the page then asks first
 *  (App's hashchange handler reads Pages.unsaved, the browser asks on reload
 *  or close). A page whose views have addresses under its own (the lists of
 *  #/settings/privacy) gives it as `home`: moving among them keeps the draft,
 *  so nothing is asked. `back` is the list the thing belongs to, where the button
 *  beside Save goes; a page with no list (the settings) gives `onDiscard`,
 *  which puts back what is stored. `tabs` are the pills of the area the page
 *  belongs to, drawn in the form's own column; a page that is itself one of
 *  them (the settings) gives no `title`, the lit pill says it. `aside` goes
 *  beside the title (a link to what the thing is used for); `actions` fill
 *  the "⋯" menu after it; delete lives there, away from Save. `loading`
 *  draws the frame alone, while the thing is being fetched.
 *  @param {{ title?: Child, tabs?: TabItem[], loading?: boolean, back?: string, dirty?: boolean, home?: string,
 *            onSave?: () => unknown, onDiscard?: () => void, saveLabel?: string, aside?: Child,
 *            actions?: (MenuAction | Falsy)[], children?: Child }} props */
function FormPage({ title, tabs, loading, back, dirty, home, onSave, onDiscard, saveLabel = i18n('common.save'), aside, actions = [], children }) {
    const [saving, setSaving] = useState(false);
    useEffect(() => {
        Pages.unsaved = dirty && (home || true);
        if (!dirty) return;
        const warn = event => event.preventDefault();
        window.addEventListener('beforeunload', warn);
        return () => {
            Pages.unsaved = false;
            window.removeEventListener('beforeunload', warn);
        };
    }, [dirty]);
    const submit = async event => {
        event.preventDefault();
        setSaving(true);
        try { await onSave(); } finally { setSaving(false); }
    };
    // A field that fails validation inside a closed "Advanced" block cannot be
    // focused by the browser: open the block so the message has somewhere to show.
    const reveal = event => { const block = event.target.closest('details'); if (block) block.open = true; };
    const pills = tabs && html`<${Tabs} items=${tabs} />`;
    if (loading) return html`<div>${pills}<${Spinner} /></div>`;
    return html`<form onSubmit=${submit} onInvalidCapture=${reveal}>
        ${pills}
        ${title && html`<div class="d-flex flex-wrap gap-2 align-items-center">
            <h3 class="mb-0 me-auto">${title}</h3>
            ${aside}
            <${ActionMenu} actions=${actions} />
        </div>`}
        ${children}
        <div class="save-bar">
            <button type="submit" class="btn btn-primary" disabled=${saving || !dirty}>${saveLabel}</button>
            ${back ? html`<a href=${back} class="btn btn-outline-secondary">${i18n(dirty ? 'common.cancel' : 'common.close')}</a>`
                : dirty && html`<button type="button" class="btn btn-outline-secondary" onClick=${onDiscard}>${i18n('common.cancel')}</button>`}
            ${dirty && html`<small class="text-secondary">${i18n('common.unsaved')}</small>`}
        </div>
    </form>`;
}
