/* #/connectors/contacts — the people the channels may let in and the agents
 * may write to, each with one handle per channel. */
'use strict';   // keeps the functions below local to this block
{
function Contacts() {
    const [contacts, reload, failed] = useApi('/connectors/contacts');
    const remove = async contact => {
        if (!await confirmDialog({ text: i18n('connectors.contactConfirmDelete', { name: contact.name || contact.id }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/connectors/contacts/${encodeURIComponent(contact.id)}`);
            App.toast(i18n('connectors.deleted'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    const row = contact => {
        const href = `#/connectors/contacts/edit/${encodeURIComponent(contact.id)}`;
        return {
            key: contact.id, href, title: contact.name || contact.id,
            detail: [...Object.entries(contact.handles || {}).map(([type, handle]) => `${type}: ${handle}`), contact.notes].filter(Boolean).join(' · '),
            actions: [
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(contact) },
            ],
        };
    };
    return html`<${List} tabs=${CONNECTORS_TABS} add=${{ href: '#/connectors/contacts/edit', label: i18n('connectors.contactsNew') }}
        rows=${contacts === undefined ? undefined : (contacts || []).map(row)} empty=${i18n('connectors.contactsEmptyHint')}
        error=${failed && i18n('connectors.loadError', { msg: failed.message })} hint=${i18n('connectors.contactsHint')} />`;
}

Pages.define(() => html`<${ConnectorsGate}><${Contacts} /><//>`);
}
