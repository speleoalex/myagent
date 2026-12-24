/** What a model that masks receives of a picture: the same picture with the
 *  values written in it covered, exactly as the server would send it
 *  (POST /system/privacy/picture, app.engine.picture_preview).
 *
 *  Nothing is stored: the covered copy comes back in the answer and lives as
 *  long as this window. It is the picture with the dictionary saved now, so a
 *  chat whose dictionary changed shows what it would send today.
 *
 *  @param {string} data  the picture, as a data: URI
 *  @param {string} [name] its name, for the reader
 */
function showMaskedPicture(data, name = '') {
    const dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog masked-picture';
    const close = () => {
        render(null, dialog);
        dialog.remove();
    };
    dialog.addEventListener('close', close);
    const head = html`<div class="d-flex justify-content-between align-items-center gap-2 mb-2">
        <h5 class="mb-0"><i class="bi bi-incognito"></i> ${i18n('masked.title')}</h5>
        <button type="button" class="btn-close" aria-label=${i18n('common.close')} onClick=${() => dialog.close()}></button>
    </div>`;
    render(html`${head}
        <div class="text-secondary small">
            <span class="spinner-border spinner-border-sm me-2" role="status"></span>${i18n('masked.reading')}
            ${name && html` <span class="text-body-secondary">${name}</span>`}
        </div>`, dialog);
    document.body.append(dialog);
    dialog.showModal();
    App.api('POST', '/system/privacy/picture', { data })
        .then(answer => {
            render(html`${head}
                <img class="masked-picture-img" src=${answer.image} alt=${i18n('masked.title')} />
                <div class="form-text mt-2">${i18n('masked.note', { n: answer.count })}</div>
                ${answer.degraded && html`<div class="form-text text-warning-emphasis">
                    <i class="bi bi-exclamation-triangle"></i> ${i18n('privacy.degraded')}</div>`}`, dialog);
        })
        .catch(error => {
            render(html`${head}<div class="text-danger">${i18n('masked.failed', { detail: error.message })}</div>`, dialog);
        });
}
