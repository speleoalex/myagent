/** What a model that masks receives of a file: a picture with the values
 *  written in it covered, or a document as the text a masked model would read
 *  (POST /system/privacy/file, app.engine.privacy.file_preview).
 *
 *  Nothing is uploaded: the file is looked at once, and the answer lives as
 *  long as this window. It goes through the dictionary and the detectors saved
 *  now, so a chat whose dictionary changed shows what it would send today.
 *
 *  @param {string} data  the file, as a data: URI
 *  @param {string} [name] its name, for the reader
 */
function showMaskedFile(data, name = '') {
    const dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog masked-file';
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
    App.api('POST', '/system/privacy/file', { data, name })
        .then(answer => {
            const sources = Object.entries(answer.sources || {});
            render(html`${head}
                ${answer.kind === 'picture'
                    ? html`<img class="masked-file-img" src=${answer.image} alt=${i18n('masked.title')} />`
                    : html`<pre class="inset mb-0 text-wrap masked-file-text">${answer.text}</pre>`}
                ${answer.faces > 0 && html`<div class="form-text mt-2">
                    <i class="bi bi-person-bounding-box"></i> ${i18n('masked.faces', { n: answer.faces })}</div>`}
                <div class="form-text mt-2">${answer.covered === false
                    ? html`<span class="text-warning-emphasis"><i class="bi bi-exclamation-triangle"></i>
                        ${i18n('masked.notCovered')}</span>`
                    : i18n(answer.kind === 'picture' ? 'masked.note' : 'masked.noteText', { n: answer.count })}${answer.cut && ' ' + i18n('masked.cut', { chars: answer.chars })}</div>
                ${sources.length > 0 && html`<div class="small mt-1">${sources.map(([placeholder, source]) =>
                    html`<span class="me-2 text-nowrap" key=${placeholder}><code>${placeholder}</code>
                        <${Badge} tone="light">${i18n('privacy.source_' + source)}<//></span>`)}</div>`}
                ${answer.degraded && html`<div class="form-text text-warning-emphasis">
                    <i class="bi bi-exclamation-triangle"></i> ${i18n('privacy.degraded')}</div>`}`, dialog);
        })
        .catch(error => {
            render(html`${head}<div class="text-danger">${i18n('masked.failed', { detail: error.message })}</div>`, dialog);
        });
}
