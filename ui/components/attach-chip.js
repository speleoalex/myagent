/** A label in the box above the composer, or in a sent message: an icon or a
 *  picture, the label, and the way to drop it (`onRemove`). `tone` is the
 *  Bootstrap background, `busy` shows a spinner instead of the icon while a
 *  file uploads, `action` is a button of its own before the X.
 *  @param {{ icon?: string, image?: string, busy?: boolean, label: Child, title?: string,
 *            tone?: string, action?: { icon: string, label: string, onClick: () => void }, onRemove?: () => void }} props */
function AttachChip({ icon, image, busy, label, title, tone = 'light', action, onRemove }) {
    // A tinted chip needs no outline; a light one does, or it vanishes.
    const plain = tone === 'primary';
    return html`<span class=${'badge d-inline-flex align-items-center p-1 attach-chip text-bg-' + tone + (plain ? '' : ' border')} title=${title}>
        ${busy ? html`<span class="spinner-border spinner-border-sm me-1" role="status" aria-label=${i18n('chat.uploading')}></span>`
            : image ? html`<img src=${image} alt="" class="me-1" />`
            : html`<i class=${'bi ' + icon + ' me-1'}></i>`}
        <span class="small">${label}</span>
        ${action && html`<button type="button" class="btn btn-sm btn-link text-reset py-0 px-1" title=${action.label}
                aria-label=${action.label} onClick=${action.onClick}><i class=${'bi ' + action.icon}></i></button>`}
        ${onRemove && html`<button type="button" class=${'btn-close ms-1' + (plain ? ' btn-close-white' : '')}
                aria-label=${i18n('common.delete')} onClick=${onRemove}></button>`}
    </span>`;
}
