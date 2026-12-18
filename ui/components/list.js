/** One row of a List.
 *  @typedef {Object} ListRow
 *  @property {string} key
 *  @property {string} title
 *  @property {string} [href] what a click opens; a row without one only shows itself
 *  @property {Child} [lead] drawn before the title (an avatar)
 *  @property {string} [detail] the second line, searched like the title
 *  @property {Child} [badges]
 *  @property {string} [group] the id of the heading it goes under
 *  @property {(MenuAction | Falsy)[]} [actions] its "⋯" menu, after the entry that opens `href`
 *  @property {{ label?: string, icon?: string, danger?: boolean }} [open] that entry, when it is not "Edit"
 *  @property {MenuAction} [button] the one thing a row without `href` is there for, as a button of its own
 */

/** The list every screen uses: the "add" button beside the title (or beside
 *  the pills, when the list is one of an area's `tabs`: the lit pill is the
 *  title then), a search box, and one row per thing. With `groups`
 *  ([[id, label, hint], ...]) the rows are split under headings by their
 *  `group`, the hint saying what can be done with that group. `rows`
 *  undefined = still loading; `error` is said in place of the rows; `hint`
 *  explains the list, under it.
 *  @param {{ icon?: string, title?: string, tabs?: TabItem[], add?: { href: string, label: string },
 *            rows?: ListRow[], groups?: [id: string, label: string, hint?: string][], empty?: Child,
 *            error?: string, hint?: Child }} props */
function List({ icon, title, tabs, add, rows, groups, empty, error, hint }) {
    const [filter, setFilter] = useState('');
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = (rows || []).filter(row => {
        const text = `${row.title} ${row.detail}`.toLowerCase();
        return words.every(word => text.includes(word));
    });
    const block = part => html`<div class="list-rows">
        ${part.map(row => {
            const Main = row.href ? 'a' : 'div';
            const open = row.href && { label: i18n('common.edit'), icon: 'bi-pencil', ...row.open, onClick: () => { location.hash = row.href; } };
            return html`<div class="list-row" key=${row.key}>
                <${Main} class="list-row-main" href=${row.href}>
                    ${row.lead}<strong>${row.title}</strong> ${row.badges}
                    <div class="list-row-detail small text-secondary text-break">${row.detail}</div>
                <//>
                ${row.button && html`<button type="button" class="btn btn-outline-primary text-nowrap" onClick=${row.button.onClick}>
                    <i class=${'bi ' + row.button.icon}></i> ${row.button.label}</button>`}
                <${ActionMenu} actions=${[open, ...(row.actions || [])]} />
            </div>`;
        })}
    </div>`;
    const addButton = add && html`<a href=${add.href} class="btn btn-primary"><i class="bi bi-plus-lg"></i> ${add.label}</a>`;
    // One root element, not a fragment: Preact misplaces an element that
    // appears later beside a fragment (the MCP line of #/tools landed on top).
    return html`<div>
        ${tabs ? html`<${Tabs} items=${tabs}>${addButton}<//>`
            : html`<div class="d-flex flex-wrap gap-2 justify-content-between align-items-center mb-3">
                <h3 class="mb-0"><i class=${'bi ' + icon}></i> ${title}</h3>${addButton}
            </div>`}
        <input type="search" class="form-control mb-3" value=${filter} placeholder=${i18n('common.search')}
               aria-label=${i18n('common.search')} onInput=${e => setFilter(e.target.value)} />
        ${error ? html`<p class="text-danger">${error}</p>` : !rows && html`<${Spinner} />`}
        ${rows && !error && !shown.length && html`<p class="text-secondary">${rows.length ? i18n('common.noMatch') : empty}</p>`}
        ${groups ? groups.map(([id, label, about]) => {
            const part = shown.filter(row => row.group === id);
            return part.length > 0 && html`<h6 class="mt-4 mb-1">${label}</h6>
                ${about && html`<div class="form-text mt-0 mb-2">${about}</div>`}${block(part)}`;
        }) : shown.length > 0 && block(shown)}
        ${hint && html`<p class="form-text mt-3">${hint}</p>`}
    </div>`;
}
