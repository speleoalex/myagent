/** A state that holds until it is answered, with its answers: the code on
 *  trial (TrialBar), a temporary chat. `children` are the buttons. `edge`
 *  draws it across the top of the page, under the navbar; without it, it sits
 *  in the column of what it is about.
 *  @param {{ icon: string, text: Child, edge?: boolean, children?: Child }} props */
function NoticeBar({ icon, text, edge, children }) {
    return html`<div class=${'alert alert-warning py-2 d-flex flex-wrap align-items-center gap-2 '
            + (edge ? 'rounded-0 border-0 border-bottom mb-0' : 'mb-2')} role="status">
        <i class=${'bi ' + icon}></i>
        <span class="notice-text">${text}</span>
        ${children}
    </div>`;
}
