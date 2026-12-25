/* #/tools/mcp/edit/<id> edits an MCP server; #/tools/mcp/edit adds one, and
 * #/tools/mcp/edit?preset=gmail starts from a shipped preset (the catalogue in
 * server/mcp-presets/): the form arrives filled in, nothing is created until
 * Save.
 *
 * In view: name, how to reach it (a command to start, or an address), how it
 * authenticates, the switch, and the connection test. Under Advanced: id,
 * environment, headers, limits and which of its tools the agents may see.
 * Once saved with OAuth, a panel authorizes it in the browser.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_SERVER = {
    id: '', name: '', description: '', transport: 'stdio', enabled: true,
    command: '', args: [], env: {}, cwd: '', url: '', headers: {}, bearer: '',
    auth: 'none',
    client_id: '', client_secret: '', authorization_endpoint: '', token_endpoint: '',
    revocation_endpoint: '', scopes: '', authorize_params: '', token_auth_method: '',
    connect_timeout: 20, timeout: 60, max_output: 0, max_tools: 32, tools_ttl: 300, allow_tools: [], deny_tools: [],
};
const LIMITS = [
    ['connect_timeout', 'mcp.connectTimeout', 5, 300], ['timeout', 'mcp.timeout', 1, 600],
    ['max_output', 'mcp.maxOutput', 0, 200000], ['max_tools', 'mcp.maxTools', 1, 200], ['tools_ttl', 'mcp.toolsTtl', 5, 86400],
];
// The OAuth fields the form edits as flat text; the server stores them under
// `oauth`. One list, used by toForm, fromForm and the "changed" count.
const OAUTH_FIELDS = ['client_id', 'client_secret', 'authorization_endpoint', 'token_endpoint',
    'revocation_endpoint', 'scopes', 'authorize_params', 'token_auth_method'];

// env and headers are edited as text, one "key<sep>value" a line.
const kvText = (pairs, sep) => Object.entries(pairs || {}).map(([key, value]) => `${key}${sep}${value}`).join('\n');
const parseKv = (text, sep) => Object.fromEntries(text.split('\n').map(line => line.trim())
    .filter(line => line && !line.startsWith('#') && line.indexOf(sep) > 0)
    .map(line => [line.slice(0, line.indexOf(sep)).trim(), line.slice(line.indexOf(sep) + 1).trim()]));
const listText = names => (names || []).join(', ');
const parseList = text => text.split(',').map(name => name.trim()).filter(Boolean);

// The form keeps the text the user types; the server gets the parsed values.
const toForm = server => {
    const oauth = server.oauth || {};
    return {
        ...NEW_SERVER, ...server, args: (server.args || []).join('\n'), env: kvText(server.env, '='),
        headers: kvText(server.headers, ': '), allow_tools: listText(server.allow_tools), deny_tools: listText(server.deny_tools),
        auth: server.auth === 'oauth' ? 'oauth' : 'none',
        client_id: oauth.client_id || '', client_secret: oauth.client_secret || '',
        authorization_endpoint: oauth.authorization_endpoint || '', token_endpoint: oauth.token_endpoint || '',
        revocation_endpoint: oauth.revocation_endpoint || '',
        scopes: listText(oauth.scopes), authorize_params: kvText(oauth.authorize_params, '='),
        token_auth_method: oauth.token_auth_method || '',
    };
};
function fromForm(form) {
    const { status, cloud, oauth: _oauth, ...server } = form;
    for (const key of OAUTH_FIELDS) delete server[key];
    const http = form.transport === 'http';
    const oauth = http && form.auth === 'oauth';
    return {
        ...server,
        id: form.id.trim(), name: form.name.trim(), description: form.description.trim(),
        allow_tools: parseList(form.allow_tools), deny_tools: parseList(form.deny_tools),
        // Only the fields of the chosen transport: the other ones are emptied.
        command: http ? '' : form.command.trim(), args: http ? [] : form.args.split('\n').map(arg => arg.trim()).filter(Boolean),
        env: http ? {} : parseKv(form.env, '='), cwd: http ? '' : form.cwd.trim(),
        url: http ? form.url.trim() : '',
        bearer: http && !oauth ? form.bearer : '',
        headers: http ? parseKv(form.headers, ':') : {},
        auth: oauth ? 'oauth' : 'none',
        oauth: oauth ? {
            client_id: form.client_id.trim(), client_secret: form.client_secret,
            authorization_endpoint: form.authorization_endpoint.trim(),
            token_endpoint: form.token_endpoint.trim(),
            revocation_endpoint: form.revocation_endpoint.trim(),
            scopes: parseList(form.scopes),
            authorize_params: parseKv(form.authorize_params, '='),
            token_auth_method: form.token_auth_method.trim(),
        } : {},
    };
}

const AUTH_PLACEHOLDERS = {
    client_id: '1234567890-abcdef.apps.googleusercontent.com',
    client_secret: 'GOCSPX-...',
    scopes: 'https://www.googleapis.com/auth/gmail.readonly',
    authorize_params: 'access_type=offline\nprompt=consent',
};

/* The authorization of a saved OAuth server: where the provider sends the
 * browser back, the button that opens it, the state, and the tokens in clear
 * like every other secret (the fields are covered until the eye is pressed). */
function AuthPanel({ id }) {
    const [auth, again] = useApi(`/mcp/${encodeURIComponent(id)}/auth`);
    const [waiting, setWaiting] = useState(false);
    const redirect = location.origin + '/api/mcp/oauth/callback';
    const tone = { authorized: 'success', required: 'warning', expired: 'danger' }[auth?.state] || 'secondary';
    const stateKey = 'mcp.auth' + (auth?.state || 'required')[0].toUpperCase() + (auth?.state || 'required').slice(1);

    const start = async () => {
        // Opened INSIDE the click: a window opened after an await is a popup
        // the browser blocks.
        const tab = window.open('about:blank', '_blank');
        try {
            const answer = await App.api('POST', `/mcp/${encodeURIComponent(id)}/auth/start`,
                                          { redirect_uri: redirect });
            if (tab) tab.location = answer.authorize_url;
            else location.href = answer.authorize_url;   // no popup: same tab
            setWaiting(true);
        } catch (error) {
            tab?.close();
            App.toast(error.message, 'danger');
        }
    };
    // The provider answers in another tab: ask again, cheaply, until it does.
    useInterval(again, waiting ? 1500 : 0);
    useEffect(() => {
        if (!waiting || auth?.state !== 'authorized') return;
        setWaiting(false);
        App.toast(i18n('mcp.authDone'));
    }, [auth, waiting]);
    useEffect(() => {
        if (!waiting) return;
        const timer = setTimeout(() => setWaiting(false), 120000);
        return () => clearTimeout(timer);
    }, [waiting]);

    const disconnect = async () => {
        if (!await confirmDialog({ text: i18n('mcp.confirmDisconnect'), action: i18n('mcp.authDisconnect'), danger: true })) return;
        try {
            await App.api('DELETE', `/mcp/${encodeURIComponent(id)}/auth`);
            App.toast(i18n('mcp.authDisconnected'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        again();
    };

    const expires = auth?.expires_at && new Date(auth.expires_at * 1000).toLocaleString();
    return html`<${Section} icon="bi-shield-lock" title=${i18n('mcp.authTitle')}>
        <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
            <${Badge} tone=${tone}>${i18n(stateKey)}<//>
            ${expires && html`<span class="small text-secondary">${i18n('mcp.authExpires', { date: expires })}</span>`}
        </div>
        <${Field} label=${i18n('mcp.authRedirect')} hint=${i18n('mcp.authRedirectHint')}>
            <${CopyField} value=${redirect} small />
        <//>
        <div class="d-flex flex-wrap gap-2 align-items-center mb-3">
            <button type="button" class="btn btn-primary" disabled=${waiting} onClick=${start}>
                <i class="bi bi-box-arrow-up-right"></i>
                ${i18n(auth?.state === 'authorized' ? 'mcp.authReauthorize' : 'mcp.authAuthorize')}</button>
            ${auth?.access_token && html`<button type="button" class="btn btn-outline-danger" onClick=${disconnect}>
                <i class="bi bi-x-circle"></i> ${i18n('mcp.authDisconnect')}</button>`}
            ${waiting && html`<span class="form-text m-0">${i18n('mcp.authWaiting')}</span>`}
        </div>
        ${(auth?.scopes || []).length > 0 && html`<${Field} label=${i18n('mcp.authScopes')}>
            <div class="small font-monospace text-break">${auth.scopes.join(' ')}</div>
        <//>`}
        ${auth?.access_token && html`<details class="advanced">
            <summary>${i18n('mcp.authTokens')}</summary>
            <${Field} label="access_token"><${SecretField} value=${auth.access_token} readonly /><//>
            <${Field} label="refresh_token"><${SecretField} value=${auth.refresh_token || ''} readonly /><//>
        </details>`}
    <//>`;
}

function TestResult({ result }) {
    const stderr = (result.stderr_tail || []).length > 0 && html`<details class="mt-2">
        <summary class="small text-secondary">${i18n('mcp.stderr')}</summary>
        <pre class="small bg-body-tertiary p-2 mb-0 mcp-stderr">${result.stderr_tail.join('\n')}</pre>
    </details>`;
    if (!result.ok) {
        return html`<div class="alert alert-${result.auth_required ? 'warning' : 'danger'} mt-3 mb-0">
            <strong>${i18n(result.auth_required ? 'mcp.authRequired' : 'mcp.testFail')}</strong>
            <div class="small font-monospace text-break">${result.error}</div>
            ${result.auth_required && html`<div class="small mt-1">${i18n('mcp.authTestHint')}</div>`}</div>${stderr}`;
    }
    const info = result.server_info || {};
    const count = result.tool_count || 0;
    return html`
        <div class="alert alert-success mt-3 mb-2"><strong>${i18n('mcp.testOk', { n: count })}</strong>
            <div class="small">${info.name} ${info.version} · MCP ${result.protocol_version} · ${result.elapsed_ms || 0} ms</div></div>
        ${count > 10 && html`<div class="alert alert-warning py-2 small">${i18n('mcp.manyTools', { n: count })}</div>`}
        <div class="list-rows mcp-tools">
            ${(result.tools || []).map(tool => html`<div class="list-row d-block" key=${tool.id}>
                <strong>${tool.remote_name}</strong> <code class="small">${tool.id}</code>
                <div class="list-row-detail small text-secondary">${[tool.description, (tool.parameters || []).join(', ')].filter(Boolean).join(' · ')}</div>
            </div>`)}
        </div>
        ${(result.skipped || []).length > 0 && html`<div class="alert alert-warning py-2 mt-2 mb-0 small">
            <strong>${i18n('mcp.skipped')}</strong>
            <ul class="mb-0">${result.skipped.map(item => html`<li><code>${item.tool}</code>: ${item.reason}</li>`)}</ul></div>`}
        ${stderr}`;
}

function McpEdit({ args, query }) {
    const [id] = args;
    const presetId = query?.preset;
    const [stored, setStored] = useState();
    const [form, setForm] = useState();
    const [preset, setPreset] = useState(null);
    const [test, setTest] = useState(null);
    const [version, stay] = useStay();
    const set = patch => setForm(current => ({ ...current, ...patch }));

    useEffect(() => {
        const open = server => {
            setStored(toForm(server));
            setForm(toForm(server));
        };
        if (id) {
            App.api('GET', `/mcp/${encodeURIComponent(id)}`).then(open, () => {
                App.toast(i18n('mcp.notFound'), 'danger');
                location.hash = '#/tools/mcp';
            });
            return;
        }
        if (!presetId) return open(NEW_SERVER);
        // A preset fills the form; the credentials and the folder paths are the
        // user's to choose, and nothing is written before Save.
        App.api('GET', '/mcp/presets').then(list => {
            const found = (list || []).find(item => item.id === presetId);
            if (!found) {
                App.toast(i18n('mcp.presetUnknown'), 'danger');
                return open(NEW_SERVER);
            }
            setPreset(found);
            open({
                ...NEW_SERVER, id: found.id, name: localText(found.name),
                description: localText(found.description), transport: found.transport || 'http',
                url: found.url || '', command: found.command || '', args: found.args || [],
                auth: found.auth === 'oauth' ? 'oauth' : 'none', oauth: found.oauth || {},
            });
        }, () => open(NEW_SERVER));
    }, [id, presetId, version]);
    if (!form) return html`<${FormPage} tabs=${TOOLS_TABS} loading />`;

    const leave = () => {
        Pages.unsaved = false;
        location.hash = '#/tools/mcp';
    };
    const save = async () => {
        try {
            if (id) await App.api('PUT', `/mcp/${encodeURIComponent(id)}`, fromForm(form));
            else await App.api('POST', '/mcp', fromForm(form));
            App.toast(i18n('mcp.saved'));
            stay('#/tools/mcp/edit/' + encodeURIComponent(id || form.id.trim()));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const remove = async () => {
        if (!await confirmDialog({ text: i18n('mcp.confirmDelete', { name: stored.name || id }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/mcp/${encodeURIComponent(id)}`);
            App.toast(i18n('mcp.deleted'));
            leave();
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const runTest = async () => {
        setTest('testing');
        try {
            setTest(await App.api('POST', '/mcp/test', fromForm(form)));
        } catch (error) {
            setTest({ ok: false, error: error.message });
        }
    };

    const http = form.transport === 'http';
    const oauth = http && form.auth === 'oauth';
    const redirect = location.origin + '/api/mcp/oauth/callback';
    // `props` come last, so they can replace the class or the onInput.
    const text = (key, props = {}) => html`<input type="text" class="form-control" value=${form[key]}
                                                  onInput=${e => set({ [key]: e.target.value })} ...${props} />`;
    const area = (key, rows, placeholder) => html`<textarea class="form-control font-monospace" rows=${rows} spellcheck="false"
        placeholder=${placeholder} value=${form[key]} onInput=${e => set({ [key]: e.target.value })}></textarea>`;
    const oauthText = (key, placeholder = AUTH_PLACEHOLDERS[key], props = {}) => text(key, { placeholder, ...props });
    // One count per group, like the other forms: what matters is that the
    // closed block holds something, not how many characters are in it.
    const changed = LIMITS.filter(([key]) => form[key] !== NEW_SERVER[key]).length
        + [form.description, form.allow_tools, form.deny_tools,
           http ? form.headers : form.env, http ? '' : form.cwd,
           oauth ? OAUTH_FIELDS.map(key => form[key]).join('') : ''].filter(Boolean).length;

    const advanced = html`
        <${Field} label=${i18n('common.id')} hint=${i18n('mcp.idHint')}>
            ${text('id', { readonly: !!id, required: true, pattern: '[a-z0-9][a-z0-9_\\-]{0,23}' })}
        <//>
        <${Field} label=${i18n('common.description')}>${text('description')}<//>
        ${http && oauth ? html`
            <${Field} label=${i18n('mcp.authEndpoint')} hint=${i18n('mcp.endpointsHint')}>
                ${oauthText('authorization_endpoint')}<//>
            <${Field} label=${i18n('mcp.tokenEndpoint')}>${oauthText('token_endpoint')}<//>
            <${Field} label=${i18n('mcp.revocationEndpoint')}>${oauthText('revocation_endpoint')}<//>
            <${Field} label=${i18n('mcp.authorizeParams')} hint=${i18n('mcp.authorizeParamsHint')}>
                ${area('authorize_params', 3, AUTH_PLACEHOLDERS.authorize_params)}<//>
            <${Field} label=${i18n('mcp.tokenAuthMethod')} hint=${i18n('mcp.tokenAuthMethodHint')}>
                <select class="form-select" value=${form.token_auth_method} onChange=${e => set({ token_auth_method: e.target.value })}>
                    <option value="">${i18n('mcp.tokenAuthAuto')}</option>
                    <option value="client_secret_post">client_secret_post</option>
                    <option value="client_secret_basic">client_secret_basic</option>
                    <option value="none">none</option>
                </select><//>`
        : http ? html`
            <${Field} label=${i18n('mcp.headers')} hint=${i18n('mcp.headersHint')}>${area('headers', 3, 'X-Api-Key: ...')}<//>` : html`
            <${Field} label=${i18n('mcp.env')} hint=${i18n('mcp.envHint')}>${area('env', 3, 'API_TOKEN=...')}<//>
            <${Field} label=${i18n('mcp.cwd')} hint=${i18n('mcp.cwdHint')}>${text('cwd')}<//>`}
        <div class="row g-2">
            ${LIMITS.map(([key, label, min, max]) => html`<${Field} key=${key} class="col-6 col-md-4 mb-3" label=${i18n(label)}>
                <input type="number" class="form-control" min=${min} max=${max} value=${form[key]}
                       onChange=${e => set({ [key]: parseInt(e.target.value, 10) || NEW_SERVER[key] })} />
            <//>`)}
        </div>
        <div class="form-text mt-n2 mb-3">${i18n('mcp.limitsHint')}</div>
        <${Field} label=${i18n('mcp.allowTools')} hint=${i18n('mcp.allowHint')}>${text('allow_tools', { class: 'form-control font-monospace' })}<//>
        <${Field} label=${i18n('mcp.denyTools')} hint=${i18n('mcp.denyHint')}>${text('deny_tools', { class: 'form-control font-monospace' })}<//>`;

    const heading = id ? (stored.name || id)
        : preset ? i18n('mcp.presetTitle', { name: localText(preset.name) })
        : i18n('mcp.newTitle');
    return html`<${FormPage} tabs=${TOOLS_TABS} title=${heading}
            back="#/tools/mcp"
            dirty=${JSON.stringify(form) !== JSON.stringify(stored) || (!id && !!preset)} onSave=${save}
            saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
            ${preset && html`<${Section} icon="bi-list-ol" title=${i18n('mcp.setupTitle')}>
                <ol class="mb-2">
                    ${((preset.setup || {})[I18n.locale] || (preset.setup || {}).en || []).map((step, n) => html`<li key=${n}>${step}</li>`)}
                </ol>
                <${Field} label=${i18n('mcp.authRedirect')} hint=${i18n('mcp.authRedirectHint')}>
                    <${CopyField} value=${redirect} small />
                <//>
                ${preset.docs && html`<a href=${preset.docs} target="_blank" rel="noreferrer">
                    <i class="bi bi-box-arrow-up-right"></i> ${i18n('mcp.presetDocs')}</a>`}
            <//>`}
            <${Section} advanced=${advanced} changed=${changed}>
                <${Field} label=${i18n('common.name')}>
                    ${text('name', { required: true, onInput: e => set({ name: e.target.value,
                        ...(!id && { id: App.slugify(e.target.value).slice(0, 24).replace(/-$/, '') }) }) })}
                <//>
                <${Field} label=${i18n('mcp.transport')} hint=${i18n(http ? 'mcp.transportHttpHint' : 'mcp.transportStdioHint')}>
                    <select class="form-select" value=${form.transport} onChange=${e => set({ transport: e.target.value })}>
                        <option value="stdio">${i18n('mcp.transportStdio')}</option>
                        <option value="http">${i18n('mcp.transportHttp')}</option>
                    </select>
                <//>
                ${http ? html`
                    <${Field} label=${i18n('mcp.url')} hint=${i18n('mcp.urlHint')}>
                        ${text('url', { required: true, placeholder: 'http://127.0.0.1:3001/mcp', autocomplete: 'url' })}
                    <//>
                    <${Field} label=${i18n('mcp.authMethod')} hint=${i18n('mcp.authMethodHint')}>
                        <select class="form-select" value=${form.auth} onChange=${e => set({ auth: e.target.value })}>
                            <option value="none">${i18n('mcp.authNone')}</option>
                            <option value="oauth">${i18n('mcp.oauth')}</option>
                        </select>
                    <//>
                    ${oauth ? html`
                        <${Field} label=${i18n('mcp.clientId')} hint=${i18n('mcp.clientIdHint')}>
                            ${oauthText('client_id')}<//>
                        <${Field} label=${i18n('mcp.clientSecret')} hint=${i18n('mcp.clientSecretHint')}>
                            <${SecretField} value=${form.client_secret} onInput=${client_secret => set({ client_secret })} />
                        <//>
                        <${Field} label=${i18n('mcp.scopes')} hint=${i18n('mcp.scopesHint')}>
                            ${oauthText('scopes')}<//>`
                    : html`
                        <${Field} label=${i18n('mcp.bearer')} hint=${i18n('mcp.bearerHint')}>
                            <${SecretField} value=${form.bearer} onInput=${bearer => set({ bearer })} />
                        <//>`}` : html`
                    <${Field} label=${i18n('mcp.command')} hint=${i18n('mcp.commandHint')}>
                        ${text('command', { required: true, placeholder: 'npx' })}
                    <//>
                    <${Field} label=${i18n('mcp.args')} hint=${i18n('mcp.argsHint')}>
                        ${area('args', 4, '-y\n@modelcontextprotocol/server-filesystem\n/tmp')}
                    <//>`}
                <${Switch} label=${i18n('mcp.enabled')} hint=${i18n('mcp.enabledHint')}
                           checked=${form.enabled} onChange=${enabled => set({ enabled })} />
                <button type="button" class="btn btn-outline-secondary" disabled=${test === 'testing'} onClick=${runTest}>
                    ${test === 'testing' ? html`<span class="spinner-border spinner-border-sm"></span> ${i18n('mcp.testing')}`
                                         : html`<i class="bi bi-plug"></i> ${i18n('mcp.test')}`}</button>
                <div class="form-text">${i18n('mcp.testHint')}</div>
                ${test && test !== 'testing' && html`<${TestResult} result=${test} />`}
            <//>
            ${id && stored.auth === 'oauth' && html`<${AuthPanel} id=${id} />`}
        <//>`;
}

Pages.define(McpEdit);
}
