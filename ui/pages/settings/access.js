/* #/settings/access — the API key that gates every request to this server. */
'use strict';   // keeps the functions below local to this block
{
/** The API key. Redrawn from the server's answer after every action, so what
 *  is shown is what the gate enforces now. Shown in clear on purpose: the
 *  point of looking at it is to carry it to another device, and whoever sees
 *  this page already got past the gate with it. */
function Access() {
    const [key, reload, error] = useApi('/system/api-key');
    const own = useRef();
    if (key === undefined) return null;

    // On success the key is adopted in THIS browser too: the next request
    // already goes through the new gate.
    const write = async payload => {
        try {
            const saved = payload
                ? await App.api('PUT', '/system/api-key', payload)
                : await App.api('DELETE', '/system/api-key');
            App.apiKey = saved.key || null;
            if (saved.key) localStorage.setItem('myagent_api_key', saved.key);
            else localStorage.removeItem('myagent_api_key');
            App.toast(i18n(saved.key ? 'settings.apiKeySaved' : 'settings.apiKeyRemoved'));
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        reload();
    };
    const rotate = async () => {
        // A new key locks out every other device that stored the old one.
        if (await confirmDialog({ text: i18n('settings.apiKeyRotateConfirm'), action: i18n('settings.apiKeyRotate') })) {
            write({ generate: true });
        }
    };
    const remove = async () => {
        if (await confirmDialog({ text: i18n('settings.apiKeyRemoveConfirm'), action: i18n('settings.apiKeyRemove'), danger: true })) {
            write(null);
        }
    };

    if (!key) return html`<p class="text-danger mt-3">${error.message}</p>`;
    if (!key.editable) {
        return html`<${Section}>
            <p><i class="bi bi-lock"></i> ${i18n('settings.apiKeyEnv', { env: key.env_var })}</p>
            <${CopyField} value=${key.key} />
        <//>`;
    }
    const advanced = html`
        <div class="form-text mb-3">${i18n('settings.apiKeyHint')}</div>
        <div class="input-group mb-3">
            <input type="text" class="form-control font-monospace" ref=${own} aria-label=${i18n('settings.apiKey')} />
            <button type="button" class="btn btn-outline-secondary"
                    onClick=${() => write({ key: own.current.value.trim() })}>${i18n('settings.apiKeySaveOwn')}</button>
        </div>
        ${key.configured && html`<div class="d-flex flex-wrap gap-2">
            <button type="button" class="btn btn-outline-secondary" onClick=${rotate}>
                <i class="bi bi-arrow-clockwise"></i> ${i18n('settings.apiKeyRotate')}</button>
            <button type="button" class="btn btn-outline-danger" onClick=${remove}>${i18n('settings.apiKeyRemove')}</button>
        </div>`}`;
    return html`<${Section} advanced=${advanced}>
        ${key.configured ? html`
            <p><i class="bi bi-shield-check text-success"></i> ${i18n('settings.apiKeyOn')}</p>
            <${CopyField} value=${key.key} />
            <div class="form-label mt-3">${i18n('settings.apiKeyLink')}</div>
            <${CopyField} value=${`${location.origin}${location.pathname}?api_key=${encodeURIComponent(key.key)}`} />`
        : html`
            <p><i class="bi bi-shield-exclamation text-warning"></i> ${i18n('settings.apiKeyOff')}</p>
            <button type="button" class="btn btn-primary" onClick=${() => write({ generate: true })}>
                <i class="bi bi-shield-lock"></i> ${i18n('settings.apiKeyGenerate')}</button>`}
    <//>`;
}

Pages.define(() => html`<${SettingsPage} tab="#/settings/access"><${Access} /><//>`);
}
