/** A state that holds until it is answered, with its answers: the code on
 *  trial (TrialBar), a temporary chat. `children` are the buttons. `edge`
 *  draws it across the top of the page, under the navbar; without it, it sits
 *  in the column of what it is about.
 *  On a phone the text keeps to one line and a tap shows all of it: four
 *  lines of explanation above the chat left the conversation a third of the
 *  screen (the CSS of `.notice-text`). The text is a real button, not a span
 *  with a click handler: Tab, Enter and Space reach it and `aria-expanded`
 *  announces the state. Its name stays the notice text itself (no
 *  `aria-label`), otherwise a screen reader would read the gesture and drop
 *  the notice.
 *  @param {{ icon: string, text: Child, edge?: boolean, children?: Child }} props */
function NoticeBar({ icon, text, edge, children }) {
    const [open, setOpen] = useState(false);
    return html`<div class=${'alert alert-warning py-2 d-flex flex-wrap align-items-center gap-2 '
            + (edge ? 'rounded-0 border-0 border-bottom mb-0' : 'mb-2')} role="status">
        <i class=${'bi ' + icon}></i>
        <button type="button" class=${'notice-text' + (open ? ' open' : '')}
                aria-expanded=${open} onClick=${() => setOpen(!open)}>${text}</button>
        ${children}
    </div>`;
}
