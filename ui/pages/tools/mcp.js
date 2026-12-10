/* #/tools/mcp — external MCP servers, whose tools the agents get like any
 * other. A configuration from another client (Claude Desktop, VS Code,
 * Cursor) can be pasted in at the bottom.
 */
'use strict';   // keeps the functions below local to this block
{
const EXAMPLE = JSON.stringify({ mcpServers: { filesystem: { command: 'npx', args: ['-y', '@modelcontextprotocol/server-filesystem', '/tmp'] } } }, null, 2);

function StateBadge({ server }) {
    const state = server.enabled === false ? 'disabled' : server.status?.state || 'idle';
    const style = { ready: 'text-bg-success', error: 'text-bg-danger' }[state] || 'text-bg-secondary';
    return html` <span class=${'badge fw-normal ' + style} title=${state === 'error' ? server.status.last_error : undefined}>
        ${i18n('mcp.state' + state[0].toUpperCase() + state.slice(1))}</span>`;
}

function Import({ onDone }) {
    const [text, setText] = useState('');
    const [overwrite, setOverwrite] = useState(false);
    const [result, setResult] = useState(null);
    const submit = async () => {
        let config;
        try {
            config = JSON.parse(text);
        } catch (error) {
            return App.toast(i18n('mcp.importInvalid'), 'danger');
        }
        try {
            const answer = await App.api('POST', '/mcp/import', { config, overwrite });
            setResult(answer);
            if ((answer.created || []).length) {
                App.toast(i18n('mcp.imported', { n: answer.created.length }));
                // The server lists the new tools in the background: ask again
                // shortly, so the counts appear without another click.
                setTimeout(onDone, 1500);
            }
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const created = (result?.created || []).map(server => server.id);
    const skipped = result?.skipped || [];
    return html`<${Section} closed icon="bi-filetype-json" title=${i18n('mcp.importTitle')}>
        <p class="form-text mt-0">${i18n('mcp.importHint')}</p>
        <textarea class="form-control font-monospace mb-2" rows="8" spellcheck="false" placeholder=${EXAMPLE}
                  aria-label=${i18n('mcp.importTitle')} value=${text} onInput=${e => setText(e.target.value)}></textarea>
        <${Switch} label=${i18n('mcp.importOverwrite')} checked=${overwrite} onChange=${setOverwrite} />
        <button type="button" class="btn btn-primary" disabled=${!text.trim()} onClick=${submit}>${i18n('mcp.importDo')}</button>
        ${created.length > 0 && html`<div class="alert alert-success mt-3 mb-0">${i18n('mcp.importCreated', { list: created.join(', ') })}</div>`}
        ${skipped.length > 0 && html`<div class="alert alert-warning mt-3 mb-0"><ul class="mb-0">
            ${skipped.map(item => html`<li><code>${item.id || item.name || '?'}</code>: ${item.reason}</li>`)}</ul></div>`}
    <//>`;
}

function Mcp() {
    const [servers, reload] = useApi('/mcp');

    const refresh = async server => {
        try {
            const status = (await App.api('POST', `/mcp/${encodeURIComponent(server.id)}/refresh`, {})).status || {};
            if (status.state === 'ready') App.toast(i18n('mcp.refreshed', { n: status.tool_count || 0 }));
            else App.toast(status.last_error || i18n('mcp.stateError'), 'danger');
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };
    const remove = async server => {
        if (!await confirmDialog({ text: i18n('mcp.confirmDelete', { name: server.name || server.id }), action: i18n('common.delete'), danger: true })) return;
        try {
            await App.api('DELETE', `/mcp/${encodeURIComponent(server.id)}`);
            App.toast(i18n('mcp.deleted'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };

    const row = server => {
        const status = server.status || {};
        const href = `#/tools/mcp/edit/${encodeURIComponent(server.id)}`;
        const target = server.transport === 'http' ? server.url : [server.command, ...(server.args || [])].join(' ');
        return {
            key: server.id, href, title: server.name || server.id,
            detail: [server.id, target, i18n('mcp.toolCount', { n: status.tool_count || 0 })
                     + (status.tools_cached ? ` (${i18n('mcp.cachedTools')})` : ''),
                     status.state === 'error' && status.last_error].filter(Boolean).join(' · '),
            badges: html`<${Locality} cloud=${server.cloud} /><${StateBadge} server=${server} />`,
            actions: [
                { label: i18n('mcp.refresh'), icon: 'bi-arrow-repeat', onClick: () => refresh(server) },
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(server) },
            ],
        };
    };

    return html`
        <${Tabs} items=${TOOLS_TABS} />
        <${List} icon="bi-plugin" title=${i18n('mcp.title')} add=${{ href: '#/tools/mcp/edit', label: i18n('mcp.new') }}
                 rows=${servers === undefined ? undefined : (servers || []).map(row)} empty=${i18n('mcp.emptyHint')} />
        <p class="form-text mt-3">${i18n('mcp.hint')}</p>
        <${Import} onDone=${reload} />`;
}

Pages.define(Mcp);
}
