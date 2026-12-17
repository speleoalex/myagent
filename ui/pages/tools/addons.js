/* #/tools/addons — tools and skills that are not shipped with the app,
 * installed from the catalog into your own layer: from there on they are in
 * Tools and Skills like the ones you wrote, and that is where they are set up
 * and given to the agents.
 */
'use strict';   // keeps the functions below local to this block
{
function Addons() {
    const [data, reload, error] = useApi('/addons');
    const [stamp, setStamp] = useState(0);
    const job = data?.job || {};
    const busy = job.state === 'running';
    useInterval(reload, busy ? 2000 : 0);

    const change = async (confirmKey, action, danger, method, id, step = '') => {
        if (!await confirmDialog({ text: i18n(confirmKey, { name: id }), action: i18n(action), danger })) return;
        try {
            await App.api(method, `/addons/${encodeURIComponent(id)}${step}`);
        } catch (failure) {
            App.toast(failure.message, 'danger');
        }
        reload();
        setStamp(stamp + 1);
    };
    const button = (label, icon, style, onClick) => html`
        <button type="button" class=${'btn btn-sm ' + style} disabled=${busy} onClick=${onClick}>
            <i class=${'bi ' + icon}></i> ${i18n(label)}</button>`;
    const links = (ids, label, href) => ids.length > 0 && html` · ${i18n(label)} ${ids.map((id, n) => html`${n > 0 && ', '}
        <a href=${href + encodeURIComponent(id)}>${id}</a>`)}`;
    const row = addon => html`
        <${PackageRow} key=${addon.id} title=${localText(addon.name)}
                detail=${html`${[addon.id, addon.version && `v${addon.version}`, addon.source.repo
                    && `${addon.source.repo}@${(addon.source.commit || addon.source.ref || '').slice(0, 12)}`].filter(Boolean).join(' · ')}
                    ${links(addon.tools, 'addons.tools', '#/tools/edit/')}${links(addon.skills, 'addons.skills', '#/tools/skills/edit/')}`}>
            ${addon.can_rollback && button('settings.pluginRollback', 'bi-arrow-counterclockwise', 'btn-outline-secondary',
                () => change('settings.pluginConfirm.rollback', 'settings.pluginRollback', false, 'POST', addon.id, '/rollback'))}
            ${button('settings.pluginUninstall', 'bi-trash', 'btn-outline-danger',
                () => change('addons.confirmUninstall', 'settings.pluginUninstall', true, 'DELETE', addon.id))}
        <//>`;

    return html`
        <${Tabs} items=${TOOLS_TABS} />
        <h3 class="mb-3"><i class="bi bi-box-seam"></i> ${i18n('addons.title')}</h3>
        <p class="form-text">${i18n('addons.intro')}</p>
        ${data === undefined && html`<div class="spinner-border spinner-border-sm"></div>`}
        ${data === null && html`<p class="text-danger">${error.message}</p>`}
        ${data && html`
            ${data.addons.length ? html`<div class="list-group mb-3">${data.addons.map(row)}</div>`
                : html`<p class="text-secondary">${i18n('addons.none')}</p>`}
            <${Catalog} path="/addons" job=${job} reload=${reload} stamp=${stamp} empty="addons.catalogEmpty"
                    repoHint="addons.fromRepoHint" repoConfirm="addons.confirmRepo" />`}`;
}

Pages.define(Addons);
}
