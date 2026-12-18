/** One block of a page, titled unless it is the only one. What a new user needs is in `children`; the rest
 *  goes in `advanced`, closed until asked for. `changed` counts the advanced
 *  values that differ from their default, so a closed block still says it holds
 *  something. `closed` folds the whole section (an import box). */
function Section({ id, icon, title, children, advanced, changed = 0, closed, open }) {
    const [seen, setSeen] = useState(!closed || open);
    const heading = html`<i class=${'bi ' + icon}></i> ${title}`;
    const body = html`
        ${children}
        ${advanced && html`<details class="advanced" open=${open}>
            <summary>${i18n('common.advanced')}
                ${changed > 0 && html` <span class="badge text-bg-secondary fw-normal">${i18n('common.changed', { n: changed })}</span>`}
            </summary>
            ${advanced}
        </details>`}`;
    if (!closed) {
        return html`<section class="page-section" id=${id}>${title && html`<h5>${heading}</h5>`}${body}</section>`;
    }
    // Drawn on first opening only: what is in here asks the server questions
    // nobody needs answered while the section stays shut.
    return html`<details class="page-section" id=${id} open=${open} onToggle=${e => e.target.open && setSeen(true)}>
        <summary class="h5">${heading}</summary>${seen && body}
    </details>`;
}
