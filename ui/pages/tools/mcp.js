/* #/tools/mcp — external MCP servers, whose tools the agents get like any
 * other. A preset from the catalogue fills a new server's form; a
 * configuration from another client (Claude Desktop, VS Code, Cursor) can be
 * pasted in at the bottom.
 */
'use strict';   // keeps the functions below local to this block
{
const EXAMPLE = JSON.stringify({ mcpServers: { filesystem: { command: 'npx', args: ['-y', '@modelcontextprotocol/server-filesystem', '/tmp'] } } }, null, 2);

function StateBadge({ server }) {
    const state = server.enabled === false ? 'disabled' : server.status?.state || 'idle';
    return html`<${Badge} tone=${{ ready: 'success', error: 'danger', auth: 'warning' }[state]}
                             title=${state === 'error' ? server.status.last_error : undefined}>
        ${i18n('mcp.state' + state[0].toUpperCase() + state.slice(1))}<//>`;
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

/* The servers shipped with the app (server/mcp-presets): a row each, and the
 * button opens the new-server form already filled in. Nothing is created
 * here: the form is where the credentials and the folder paths go. */
function Catalog() {
    const [presets, , failed] = useApi('/mcp/presets');
    const open = preset => {
        // An installed one is edited where it lives; a preset only fills a new
        // form, and saving it would collide with the id it already has.
        location.hash = preset.installed
            ? '#/tools/mcp/edit/' + encodeURIComponent(preset.id)
            : '#/tools/mcp/edit?preset=' + encodeURIComponent(preset.id);
    };
    const rows = (presets || []).map(preset => html`
        <${PackageRow} key=${preset.id} title=${localText(preset.name)} detail=${localText(preset.description)}
                icon=${App.mediaUrl('/mcp/presets/' + encodeURIComponent(preset.id) + '/icon')}
                badge=${preset.installed && ['secondary', 'mcp.catalogInstalled']}>
            <button type="button" class="btn btn-sm btn-primary" onClick=${() => open(preset)}>
                <i class=${'bi ' + (preset.installed ? 'bi-pencil' : 'bi-plus-lg')}></i>
                ${i18n(preset.installed ? 'mcp.catalogOpen' : 'mcp.catalogAdd')}</button>
        <//>`);
    return html`<${Section} closed icon="bi-grid" title=${i18n('mcp.catalogTitle')}>
        <p class="form-text mt-0">${i18n('mcp.catalogHint')}</p>
        ${failed?.message && html`<p class="text-danger mb-2">${failed.message}</p>`}
        ${presets === undefined && !failed ? html`<${Spinner} />`
            : html`<${PackageList} empty=${i18n('mcp.catalogEmpty')} rows=${rows} />`}
    <//>`;
}

function Mcp() {
    const [servers, reload, failed] = useApi('/mcp');

    const refresh = async server => {
        try {
            const status = (await App.api('POST', `/mcp/${encodeURIComponent(server.id)}/refresh`, {})).status || {};
            if (status.state === 'ready') App.toast(i18n('mcp.refreshed', { n: status.tool_count || 0 }));
            else if (status.state === 'auth') App.toast(i18n('mcp.authRequired'), 'warning');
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
        const auth = server.auth === 'oauth' ? i18n('mcp.oauth') : '';
        return {
            key: server.id, href, title: server.name || server.id,
            detail: [server.id, target, auth, i18n('mcp.toolCount', { n: status.tool_count || 0 })
                     + (status.tools_cached ? ` (${i18n('mcp.cachedTools')})` : ''),
                     status.state === 'error' && status.last_error].filter(Boolean).join(' · '),
            badges: html`<${Locality} cloud=${server.cloud} /><${StateBadge} server=${server} />`,
            actions: [
                { label: i18n('mcp.refresh'), icon: 'bi-arrow-repeat', onClick: () => refresh(server) },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => remove(server) },
            ],
        };
    };

    return html`
        <${List} tabs=${TOOLS_TABS} add=${{ href: '#/tools/mcp/edit', label: i18n('mcp.new') }}
                 rows=${servers === undefined ? undefined : (servers || []).map(row)} empty=${i18n('mcp.emptyHint')}
                 error=${failed?.message} hint=${i18n('mcp.hint')} />
        <${Catalog} />
        <${Import} onDone=${reload} />`;
}

Pages.define(Mcp);
}
