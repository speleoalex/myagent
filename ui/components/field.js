/** How the last save of a field went: 'saving', 'saved' or { error }. */
function SaveState({ state }) {
    if (state === 'saving') return html`<span class="spinner-border spinner-border-sm ms-1"></span>`;
    if (state === 'saved') return html`<small class="text-success ms-1"><i class="bi bi-check-lg"></i> ${i18n('common.saved')}</small>`;
    return null;
}

function SaveError({ state }) {
    return state?.error ? html`<div class="form-text text-danger">${state.error}</div>` : null;
}

/** A labelled control with its hint and the outcome of its last save. */
function Field({ label, hint, state, class: cls = 'mb-3', children }) {
    return html`<div class=${cls}>
        <label class="d-block">
            <span class="form-label d-inline-block">${label}</span><${SaveState} state=${state} />
            ${children}
        </label>
        <${SaveError} state=${state} />
        ${hint && html`<div class="form-text">${hint}</div>`}
    </div>`;
}

function Switch({ label, hint, state, checked, onChange, children }) {
    return html`<div class="mb-3">
        <label class="form-check form-switch">
            <input class="form-check-input" type="checkbox" checked=${checked}
                   onChange=${e => onChange(e.target.checked)} />
            <span class="form-check-label">${label}</span><${SaveState} state=${state} />
        </label>
        <${SaveError} state=${state} />
        ${hint && html`<div class="form-text">${hint}</div>`}
        ${children}
    </div>`;
}

/** A secret: covered until the eye is pressed, and always there to be seen
 *  (the server returns it as it is). Password managers are kept out: one
 *  silently replacing a token is a bug nobody sees. `children` go after the
 *  eye, in the same group (a Test button). */
function SecretField({ value, onInput, placeholder, label, children }) {
    const [shown, setShown] = useState(false);
    const eye = i18n(shown ? 'common.hide' : 'common.reveal');
    return html`<div class="input-group">
        <input type=${shown ? 'text' : 'password'} class="form-control font-monospace" value=${value} placeholder=${placeholder}
               aria-label=${label} autocomplete="new-password" spellcheck="false" onInput=${e => onInput(e.target.value)} />
        <button type="button" class="btn btn-outline-secondary" title=${eye} aria-label=${eye}
                aria-pressed=${shown} onClick=${() => setShown(!shown)}>
            <i class=${'bi ' + (shown ? 'bi-eye-slash' : 'bi-eye')}></i></button>
        ${children}
    </div>`;
}

/** A read-only value with a copy button. The clipboard API needs a secure
 *  context, which a LAN http install does not have: the fallback selects the
 *  text so it can be copied by hand. */
function CopyField({ value, small }) {
    const input = useRef();
    const copy = async () => {
        try {
            await navigator.clipboard.writeText(value);
            App.toast(i18n('common.copied'));
        } catch (e) {
            input.current.select();
            App.toast(i18n('common.copyManual'), 'warning');
        }
    };
    return html`<div class=${'input-group' + (small ? ' input-group-sm' : '')}>
        <input type="text" class="form-control font-monospace" ref=${input} value=${value} readonly />
        <button type="button" class="btn btn-outline-secondary" onClick=${copy}
                title=${i18n('common.copy')} aria-label=${i18n('common.copy')}><i class="bi bi-clipboard"></i></button>
    </div>`;
}
