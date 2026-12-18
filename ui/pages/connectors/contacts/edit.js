/* #/connectors/contacts/edit/<id> edits a contact; .../edit adds one.
 *
 * One handle field per installed channel that declares one in its manifest:
 * installing a channel is what adds its field here. A channel whose address
 * is one of its own channels (the satellite: a device has no per-person id)
 * gets a list of those instead of free text.
 */
'use strict';   // keeps the functions below local to this block
{
function ContactEdit({ args }) {
    const [id] = args;
    const [data, setData] = useState();
    const [form, setForm] = useState();
    const [version, stay] = useStay();
    const set = patch => setForm(current => ({ ...current, ...patch }));
    useEffect(() => {
        Promise.all([
            id ? App.api('GET', `/connectors/contacts/${encodeURIComponent(id)}`) : { id: '', name: '', handles: {}, notes: '' },
            fetchChannelTypes(), App.api('GET', '/connectors/bindings').catch(() => []),
        ]).then(([contact, types, bindings]) => {
            const loaded = { ...contact, handles: { ...contact.handles } };
            setData({ stored: contact, types: types.filter(type => type.handle), bindings, baseline: JSON.stringify(loaded) });
            setForm(loaded);
        }, error => {
            App.toast(error.message, 'danger');
            location.hash = '#/connectors/contacts';
        });
    }, [id, version]);
    if (!form) return html`<${ConnectorsGate}><${FormPage} tabs=${CONNECTORS_TABS} loading /><//>`;

    const { stored, types, bindings } = data;
    // Starts from the stored handles: a channel that failed to load has no
    // field here, and saving must not erase its identifier.
    const setHandle = (type, value) => {
        const handles = { ...form.handles };
        if (value.trim()) handles[type] = value.trim(); else delete handles[type];
        set({ handles });
    };
    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/connectors/contacts';
    };
    const save = async () => {
        // Nobody to reach would be a dead chip in every channel form.
        if (!Object.keys(form.handles).length) return App.toast(i18n('connectors.contactIdentifierRequired'), 'danger');
        const contact = { ...form, id: form.id.trim(), name: form.name.trim() };
        try {
            if (id) await App.api('PUT', `/connectors/contacts/${encodeURIComponent(id)}`, contact);
            else await App.api('POST', '/connectors/contacts', contact);
            App.toast(i18n('connectors.saved'));
            stay('#/connectors/contacts/edit/' + encodeURIComponent(contact.id));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const remove = async () => {
        if (!await confirmDialog({ text: i18n('connectors.contactConfirmDelete', { name: stored.name || id }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/connectors/contacts/${encodeURIComponent(id)}`);
            App.toast(i18n('connectors.deleted'));
            leave();
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const handleField = type => {
        const value = form.handles[type.type] || '';
        if (type.handle.source !== 'bindings') {
            return html`<input type="text" class="form-control" value=${value} placeholder=${type.handle.example || ''}
                               onInput=${e => setHandle(type.type, e.target.value)} />`;
        }
        const own = bindings.filter(binding => binding.type === type.type);
        return html`<select class="form-select" value=${value} onChange=${e => setHandle(type.type, e.target.value)}>
                <option value="">${i18n('connectors.handleNone')}</option>
                ${own.map(binding => html`<option value=${binding.id}>${binding.name || binding.id}</option>`)}
                ${value && !own.some(binding => binding.id === value) && html`<option value=${value}>${value} — ${i18n('agents.bindingMissing')}</option>`}
            </select>
            ${!own.length && html`<div class="form-text">${i18n('connectors.handleNoBindings', { channel: type.label || type.type })}
                <a href="#/connectors/edit">${i18n('connectors.new')}</a></div>`}`;
    };

    return html`<${ConnectorsGate}><${FormPage} tabs=${CONNECTORS_TABS} title=${id ? stored.name || id : i18n('connectors.contactNewTitle')} back="#/connectors/contacts"
            dirty=${JSON.stringify(form) !== data.baseline} onSave=${save} saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
        <${Section} advanced=${html`<${Field} label=${i18n('common.id')} hint=${i18n('connectors.contactIdHint')}>
                <input type="text" class="form-control" value=${form.id} readonly=${!!id} required pattern="[A-Za-z0-9][A-Za-z0-9._\\-]*"
                       onInput=${e => set({ id: e.target.value })} />
            <//>`}>
            <${Field} label=${i18n('common.name')}>
                <input type="text" class="form-control" value=${form.name} required
                       onInput=${e => set({ name: e.target.value, ...(!id && { id: App.slugify(e.target.value) }) })} />
            <//>
            ${!types.length && html`<p class="form-text">${i18n('connectors.contactNoChannels')}</p>`}
            ${types.map(type => html`<${Field} key=${type.type} label=${i18n(type.handle.label || type.label || type.type)}>${handleField(type)}<//>`)}
            <${Field} label=${i18n('connectors.contactNotes')} hint=${i18n('connectors.contactHint')} class="mb-0">
                <textarea class="form-control" rows="2" value=${form.notes} onInput=${e => set({ notes: e.target.value })}></textarea>
            <//>
        <//>
    <//><//>`;
}

Pages.define(ContactEdit);
}
