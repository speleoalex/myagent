/* #/tools/mcp/edit/<id> edits an MCP server; #/tools/mcp/edit adds one.
 *
 * In view: name, how to reach it (a command to start, or an address), the
 * switch, and the connection test. Under Advanced: id, environment, headers,
 * limits and which of its tools the agents may see.
 */
'use strict';   // keeps the functions below local to this block
{
const NEW_SERVER = {
    id: '', name: '', description: '', transport: 'stdio', enabled: true,
    command: '', args: [], env: {}, cwd: '', url: '', headers: {}, bearer: '',
    connect_timeout: 20, timeout: 60, max_output: 10000, max_tools: 32, tools_ttl: 300, allow_tools: [], deny_tools: [],
};
const LIMITS = [
    ['connect_timeout', 'mcp.connectTimeout', 5, 300], ['timeout', 'mcp.timeout', 1, 600],
    ['max_output', 'mcp.maxOutput', 500, 200000], ['max_tools', 'mcp.maxTools', 1, 200], ['tools_ttl', 'mcp.toolsTtl', 5, 86400],
];

// env and headers are edited as text, one "key<sep>value" a line.
const kvText = (pairs, sep) => Object.entries(pairs || {}).map(([key, value]) => `${key}${sep}${value}`).join('\n');
const parseKv = (text, sep) => Object.fromEntries(text.split('\n').map(line => line.trim())
    .filter(line => line && !line.startsWith('#') && line.indexOf(sep) > 0)
    .map(line => [line.slice(0, line.indexOf(sep)).trim(), line.slice(line.indexOf(sep) + 1).trim()]));
const listText = names => (names || []).join(', ');
const parseList = text => text.split(',').map(name => name.trim()).filter(Boolean);

// The form keeps the text the user types; the server gets the parsed values.
const toForm = server => ({
    ...NEW_SERVER, ...server, args: (server.args || []).join('\n'), env: kvText(server.env, '='),
    headers: kvText(server.headers, ': '), allow_tools: listText(server.allow_tools), deny_tools: listText(server.deny_tools),
});
function fromForm(form) {
    const { status, ...server } = form;
    const http = form.transport === 'http';
    return {
        ...server, id: form.id.trim(), name: form.name.trim(), description: form.description.trim(),
        allow_tools: parseList(form.allow_tools), deny_tools: parseList(form.deny_tools),
        // Only the fields of the chosen transport: the other ones are emptied.
        command: http ? '' : form.command.trim(), args: http ? [] : form.args.split('\n').map(arg => arg.trim()).filter(Boolean),
        env: http ? {} : parseKv(form.env, '='), cwd: http ? '' : form.cwd.trim(),
        url: http ? form.url.trim() : '', bearer: http ? form.bearer : '', headers: http ? parseKv(form.headers, ':') : {},
    };
}

function TestResult({ result }) {
    const stderr = (result.stderr_tail || []).length > 0 && html`<details class="mt-2">
        <summary class="small text-secondary">${i18n('mcp.stderr')}</summary>
        <pre class="small bg-body-tertiary p-2 mb-0 mcp-stderr">${result.stderr_tail.join('\n')}</pre>
    </details>`;
    if (!result.ok) {
        return html`<div class="alert alert-danger mt-3 mb-0"><strong>${i18n('mcp.testFail')}</strong>
            <div class="small font-monospace text-break">${result.error}</div></div>${stderr}`;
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

function McpEdit({ args }) {
    const [id] = args;
    const [stored, setStored] = useState();
    const [form, setForm] = useState();
    const [test, setTest] = useState(null);
    const [version, stay] = useStay();
    const set = patch => setForm(current => ({ ...current, ...patch }));

    useEffect(() => {
        const open = server => {
            setStored(toForm(server));
            setForm(toForm(server));
        };
        if (!id) return open(NEW_SERVER);
        App.api('GET', `/mcp/${encodeURIComponent(id)}`).then(open, () => {
            App.toast(i18n('mcp.notFound'), 'danger');
            location.hash = '#/tools/mcp';
        });
    }, [id, version]);
    if (!form) return html`<${Tabs} items=${TOOLS_TABS} /><div class="spinner-border spinner-border-sm"></div>`;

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
    // `props` come last, so they can replace the class or the onInput.
    const text = (key, props = {}) => html`<input type="text" class="form-control" value=${form[key]}
                                                  onInput=${e => set({ [key]: e.target.value })} ...${props} />`;
    const area = (key, rows, placeholder) => html`<textarea class="form-control font-monospace" rows=${rows} spellcheck="false"
        placeholder=${placeholder} value=${form[key]} onInput=${e => set({ [key]: e.target.value })}></textarea>`;
    const changed = LIMITS.filter(([key]) => form[key] !== NEW_SERVER[key]).length
        + [form.description, form.allow_tools, form.deny_tools, http ? form.headers : form.env + form.cwd].filter(Boolean).length;

    const advanced = html`
        <${Field} label=${i18n('common.id')} hint=${i18n('mcp.idHint')}>
            ${text('id', { readonly: !!id, required: true, pattern: '[a-z0-9][a-z0-9_\\-]{0,23}' })}
        <//>
        <${Field} label=${i18n('common.description')}>${text('description')}<//>
        ${http ? html`
            <${Field} label=${i18n('mcp.headers')} hint=${i18n('mcp.headersHint')}>${area('headers', 3, 'X-Api-Key: ...')}<//>` : html`
            <${Field} label=${i18n('mcp.env')} hint=${i18n('mcp.envHint')}>${area('env', 3, 'API_TOKEN=...')}<//>
            <${Field} label=${i18n('mcp.cwd')} hint=${i18n('mcp.cwdHint')}>${text('cwd')}<//>`}
        <div class="row g-2">
            ${LIMITS.map(([key, label, min, max]) => html`<${Field} key=${key} class="col-6 col-md-4 mb-3" label=${i18n(label)}>
                <input type="number" class="form-control" min=${min} max=${max} value=${form[key]}
                       onChange=${e => set({ [key]: parseInt(e.target.value, 10) || NEW_SERVER[key] })} />
            <//>`)}
        </div>
        <${Field} label=${i18n('mcp.allowTools')} hint=${i18n('mcp.allowHint')}>${text('allow_tools', { class: 'form-control font-monospace' })}<//>
        <${Field} label=${i18n('mcp.denyTools')} hint=${i18n('mcp.denyHint')}>${text('deny_tools', { class: 'form-control font-monospace' })}<//>`;

    return html`<${Tabs} items=${TOOLS_TABS} />
        <${FormPage} title=${id ? stored.name || id : i18n('mcp.newTitle')} back="#/tools/mcp"
            dirty=${JSON.stringify(form) !== JSON.stringify(stored)} onSave=${save} saveLabel=${i18n(id ? 'common.save' : 'common.create')}
            actions=${[id && { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: remove }]}>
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
                    <${Field} label=${i18n('mcp.bearer')} hint=${i18n('mcp.bearerHint')}>
                        <${SecretField} value=${form.bearer} onInput=${bearer => set({ bearer })} />
                    <//>` : html`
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
        <//>`;
}

Pages.define(McpEdit);
}
