/** Ask before an action that destroys something or reaches other devices.
 *  `action` is the label of the button that goes ahead. Resolves true or false;
 *  Esc and Cancel both answer false, and Cancel is the one focused.
 *  @param {{ text: string, action: string, danger?: boolean }} question
 *  @returns {Promise<boolean>} */
function confirmDialog({ text, action, danger }) {
    return new Promise(resolve => {
        const dialog = document.createElement('dialog');
        dialog.className = 'confirm-dialog';
        const close = ok => {
            render(null, dialog);
            dialog.remove();
            resolve(ok);
        };
        dialog.addEventListener('cancel', e => { e.preventDefault(); close(false); });
        render(html`
            <p>${text}</p>
            <div class="d-flex justify-content-end gap-2">
                <button type="button" class="btn btn-outline-secondary" onClick=${() => close(false)}>${i18n('common.cancel')}</button>
                <button type="button" class=${'btn ' + (danger ? 'btn-danger' : 'btn-primary')} onClick=${() => close(true)}>${action}</button>
            </div>`, dialog);
        document.body.append(dialog);
        dialog.showModal();
    });
}
