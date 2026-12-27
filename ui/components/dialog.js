/** A window over the page: a title, an X, and what it shows, which scrolls
 *  under them. Esc closes it too. A question with two answers is
 *  confirmDialog (components/confirm.js).
 *  @param {{ id?: string, icon: string, title: string, className?: string, onClose: () => void, children?: Child }} props */
function Dialog({ id, icon, title, className = '', onClose, children }) {
    const element = useRef(/** @type {HTMLDialogElement | null} */ (null));
    useEffect(() => element.current?.showModal(), []);
    return html`<dialog id=${id} ref=${element} class=${'confirm-dialog dialog-window ' + className} aria-label=${title} onClose=${onClose}>
        <div class="d-flex justify-content-between align-items-center gap-2 mb-2">
            <h5 class="mb-0"><i class=${'bi ' + icon}></i> ${title}</h5>
            <button type="button" class="btn-close" aria-label=${i18n('common.close')} onClick=${() => element.current?.close()}></button>
        </div>
        <div class="dialog-body">${children}</div>
    </dialog>`;
}

/** Show a Dialog from outside a component. Returns the function that draws
 *  its content, to be called again when that changes; closed, it draws nothing.
 *  @param {{ icon: string, title: string, className?: string }} props
 *  @returns {(content: Child) => void} */
function openDialog(props) {
    const host = document.createElement('div');
    document.body.append(host);
    const close = () => {
        render(null, host);
        host.remove();
    };
    return content => {
        if (host.isConnected) render(html`<${Dialog} ...${props} onClose=${close}>${content}<//>`, host);
    };
}
