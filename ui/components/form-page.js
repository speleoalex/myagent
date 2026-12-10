/** A page that edits one thing: title, fields, and a bar that stays in view
 *  with Save and Cancel. `dirty` says there are unsaved changes: leaving the
 *  page then asks first (App's hashchange handler reads Pages.unsaved, the
 *  browser asks on reload or close). `actions` fill the "⋯" menu beside the
 *  title; delete lives there, away from Save. */
function FormPage({ title, back, dirty, onSave, saveLabel, actions = [], children }) {
    const [saving, setSaving] = useState(false);
    useEffect(() => {
        Pages.unsaved = dirty;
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
    return html`<form class="page-narrow" onSubmit=${submit} onInvalidCapture=${reveal}>
        <div class="d-flex gap-2 justify-content-between align-items-center">
            <h3 class="mb-0">${title}</h3>
            <${ActionMenu} actions=${actions} />
        </div>
        ${children}
        <div class="save-bar">
            <button type="submit" class="btn btn-primary" disabled=${saving}>${saveLabel}</button>
            <a href=${back} class="btn btn-outline-secondary">${i18n('common.cancel')}</a>
            ${dirty && html`<small class="text-secondary">${i18n('common.unsaved')}</small>`}
        </div>
    </form>`;
}
