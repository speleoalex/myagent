/** A labelled control with its hint.
 *  @param {{ label: Child, hint?: Child, class?: string, children?: Child }} props */
function Field({ label, hint, class: cls = 'mb-3', children }) {
    return html`<div class=${cls}>
        <label class="d-block">
            <span class="form-label d-inline-block">${label}</span>
            ${children}
        </label>
        ${hint && html`<div class="form-text">${hint}</div>`}
    </div>`;
}

/** An on/off value; `children` go under its hint. `box`: a checkbox, one
 *  of a list whose items add up, instead of a switch.
 *  @param {{ label: Child, hint?: Child, checked: boolean, onChange: (checked: boolean) => void, box?: boolean, children?: Child }} props */
function Switch({ label, hint, checked, onChange, box, children }) {
    return html`<div class="mb-3">
        <label class=${box ? 'form-check' : 'form-check form-switch'}>
            <input class="form-check-input" type="checkbox" checked=${checked}
                   onChange=${e => onChange(e.target.checked)} />
            <span class="form-check-label">${label}</span>
        </label>
        ${hint && html`<div class="form-text">${hint}</div>`}
        ${children}
    </div>`;
}

/** A secret: covered until the eye is pressed, and always there to be seen
 *  (the server returns it as it is). Password managers are kept out: one
 *  silently replacing a token is a bug nobody sees. `children` go after the
 *  eye, in the same group (a Test button). `readonly` is for a secret that is
 *  only shown (an OAuth token): the eye stays, the field does not take edits.
 *  @param {{ value: string, onInput?: (value: string) => void, placeholder?: string, label?: string, readonly?: boolean, children?: Child }} props */
function SecretField({ value, onInput, placeholder, label, readonly, children }) {
    const [shown, setShown] = useState(false);
    const eye = i18n(shown ? 'common.hide' : 'common.reveal');
    return html`<div class="input-group">
        <input type=${shown ? 'text' : 'password'} class="form-control font-monospace" value=${value} placeholder=${placeholder}
               aria-label=${label} autocomplete="new-password" spellcheck="false" readonly=${readonly}
               onInput=${e => onInput?.(e.target.value)} />
        <button type="button" class="btn btn-outline-secondary" title=${eye} aria-label=${eye}
                aria-pressed=${shown} onClick=${() => setShown(!shown)}>
            <i class=${'bi ' + (shown ? 'bi-eye-slash' : 'bi-eye')}></i></button>
        ${children}
    </div>`;
}

/** Copy `text` and say how it went. Resolves to whether it was copied.
 *  @param {string} text */
async function copyAndTell(text) {
    const done = await copyText(text);
    App.toast(i18n(done ? 'common.copied' : 'common.copyManual'), done ? 'success' : 'warning');
    return done;
}

/** A read-only value with a copy button. Where the browser refuses to copy,
 *  the text is left selected to be copied by hand.
 *  @param {{ value: string, small?: boolean }} props */
function CopyField({ value, small }) {
    const input = useRef();
    const copy = async () => {
        if (!await copyAndTell(value)) input.current.select();
    };
    return html`<div class=${'input-group' + (small ? ' input-group-sm' : '')}>
        <input type="text" class="form-control font-monospace" ref=${input} value=${value} readonly />
        <button type="button" class="btn btn-outline-secondary" onClick=${copy}
                title=${i18n('common.copy')} aria-label=${i18n('common.copy')}><i class="bi bi-clipboard"></i></button>
    </div>`;
}
