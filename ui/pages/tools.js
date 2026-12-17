/* #/tools — what the agents can do. Split by what YOU can do with each tool:
 * yours (change, delete), built in (change: your copy shadows the shipped
 * one, Reset drops it), system (run inside the server, read only). MCP tools
 * have their own tab: they come from a server, not from a folder.
 */
'use strict';   // keeps the functions below local to this block
{
const groupOf = tool => tool.internal ? 'system' : tool.origin === 'native' ? 'builtin' : 'custom';

function Tools() {
    const [tools, reload] = useApi('/tools');

    const act = async (confirmText, action, method, path, done) => {
        if (!await confirmDialog({ text: confirmText, action, danger: method === 'DELETE' })) return;
        try {
            await App.api(method, path);
            App.toast(i18n(done));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        reload();
    };

    const row = tool => {
        const group = groupOf(tool);
        const path = `/tools/${encodeURIComponent(tool.id)}`;
        const href = group !== 'system' && `#/tools/edit/${encodeURIComponent(tool.id)}`;
        const params = Object.keys(tool.parameters?.properties || {}).length;
        // A category is a folder, and `category/*` is how an agent is given
        // the whole folder: shown as such, so the form can be filled from here.
        const meta = [tool.id, tool.category && `${tool.category}/*`, tool.language,
                      i18n('tools.paramCount', { n: params })].filter(Boolean).join(' · ');
        return {
            key: tool.id, group, href, title: tool.name,
            detail: tool.description ? `${meta} — ${tool.description}` : meta,
            badges: html`
                ${tool.modified && html` <span class="badge fw-normal text-bg-warning">${i18n('tools.statusModified')}</span>`}
                ${tool.addon && html` <span class="badge fw-normal text-bg-light border" title=${i18n('tools.fromAddonHint', { name: tool.addon })}>
                    <i class="bi bi-box-seam"></i> ${i18n('tools.fromAddon')}</span>`}
                ${(tool.config || []).length > 0 && html` <span class="badge fw-normal text-bg-info" title=${i18n('tools.hasSettings')}>
                    <i class="bi bi-gear"></i></span>`}`,
            actions: href ? [
                { label: i18n('common.edit'), icon: 'bi-pencil', onClick: () => { location.hash = href; } },
                // Shown for any local copy, even an identical one an older
                // version left behind: dropping it puts the tool back on the
                // shipped file, which then follows app upgrades again.
                tool.has_override && { label: i18n('tools.reset'), icon: 'bi-arrow-counterclockwise',
                    onClick: () => act(i18n('tools.confirmReset'), i18n('tools.reset'), 'POST', `${path}/reset`, 'tools.resetDone') },
                group === 'custom' && { label: i18n('common.delete'), icon: 'bi-trash', danger: true,
                    onClick: () => act(i18n('tools.confirmDelete', { name: tool.name }), i18n('common.delete'), 'DELETE', path, 'tools.deleted') },
            ] : [],
        };
    };

    const own = (tools || []).filter(tool => tool.source !== 'mcp')
        .sort((a, b) => (a.category || '').localeCompare(b.category || '') || a.name.localeCompare(b.name));
    const mcpCount = (tools || []).length - own.length;
    return html`
        <${Tabs} items=${TOOLS_TABS} />
        <${List} icon="bi-tools" title=${i18n('tools.title')} add=${{ href: '#/tools/edit', label: i18n('tools.new') }}
                 rows=${tools === undefined ? undefined : own.map(row)} empty=${i18n('tools.sectionCustomEmpty')}
                 groups=${[['custom', i18n('tools.sectionCustom'), i18n('tools.sectionCustomHint')],
                           ['builtin', i18n('tools.sectionBuiltin'), i18n('tools.sectionBuiltinHint')],
                           ['system', i18n('tools.sectionSystem'), i18n('tools.sectionSystemHint')]]} />
        ${mcpCount > 0 && html`<p class="form-text mt-3"><i class="bi bi-plugin"></i> ${i18n('tools.mcpCount', { n: mcpCount })}
            <a href="#/tools/mcp">${i18n('tools.mcpManage')}</a></p>`}`;
}

Pages.define(Tools);
}
