/** One row of a List.
 *  @typedef {Object} ListRow
 *  @property {string} key
 *  @property {string} title
 *  @property {string} [href] what a click opens; a row without one only shows itself
 *  @property {Child} [lead] a column before the title and the detail (an avatar, a time)
 *  @property {string} [detail] the second line, searched like the title
 *  @property {Child} [badges]
 *  @property {string} [group] the id of the heading it goes under
 *  @property {(MenuAction | Falsy)[]} [actions] its "⋯" menu, after the entry that opens `href`
 *  @property {{ label?: string, icon?: string, danger?: boolean }} [open] that entry, when it is not "Edit"
 *  @property {boolean} [menu] its "⋯" menu, on unless false (a row that only leads somewhere)
 *  @property {MenuAction} [button] the one thing a row without `href` is there for, as a button of its own
 */

/** One row of a List: the link (lead, title and badges, detail), its button,
 *  its menu. With `oneLine` the title is cut to one line, and a chevron, there
 *  only when something was cut, unfolds it in place. The chevron sits outside
 *  the link, which cannot hold a button.
 *  @param {{ row: ListRow, oneLine?: boolean }} props */
function ListRowView({ row, oneLine }) {
    const title = useRef(/** @type {HTMLElement | null} */ (null));
    const [open, setOpen] = useState(false);
    const [cut, setCut] = useState(false);
    // Measured while folded only (unfolded, nothing is cut, and the chevron
    // must stay to fold it back), and again at every resize: a phone turned.
    useLayoutEffect(() => {
        const element = title.current;
        if (!oneLine || open || !element) return;
        const observer = new ResizeObserver(() => setCut(element.scrollWidth > element.clientWidth));
        observer.observe(element);
        return () => observer.disconnect();
    }, [oneLine, open, row.title]);
    const Main = row.href ? 'a' : 'div';
    const edit = row.href && row.menu !== false
        && { label: i18n('common.edit'), icon: 'bi-pencil', ...row.open, onClick: () => { location.hash = row.href; } };
    const toggle = i18n(open ? 'common.showLess' : 'common.showAll');
    return html`<div class="list-row">
        <${Main} class="list-row-main d-flex align-items-center column-gap-3" href=${row.href}>
            ${row.lead}
            <div class="list-row-text">
                <div class="list-row-head"><strong ref=${title} class=${'text-break' + (oneLine && !open ? ' text-truncate' : '')}>${row.title}</strong> ${row.badges}</div>
                <div class="list-row-detail small text-secondary text-break">${row.detail}</div>
            </div>
        <//>
        ${oneLine && (cut || open
            ? html`<button type="button" class="btn btn-outline-secondary list-row-toggle" aria-expanded=${open}
                           aria-label=${toggle} title=${toggle} onClick=${() => setOpen(!open)}>
                <i class=${'bi ' + (open ? 'bi-chevron-up' : 'bi-chevron-down')}></i></button>`
            : html`<span class="list-row-toggle"></span>`)}
        ${row.button && html`<button type="button" class="btn btn-outline-primary text-nowrap" onClick=${row.button.onClick}>
            <i class=${'bi ' + row.button.icon}></i> ${row.button.label}</button>`}
        <${ActionMenu} actions=${[edit, ...(row.actions || [])]} />
    </div>`;
}

/** Whether `text` holds every word typed in a search box.
 *  @param {string} text
 *  @param {string} filter */
const matchesFilter = (text, filter) =>
    filter.toLowerCase().split(/\s+/).every(word => text.toLowerCase().includes(word));

/** The search box over a list.
 *  @param {{ value: string, onInput: (value: string) => void }} props */
function SearchBox({ value, onInput }) {
    return html`<input type="search" class="form-control" value=${value} placeholder=${i18n('common.search')}
                       aria-label=${i18n('common.search')} onInput=${e => onInput(e.target.value)} />`;
}

/** The list every screen uses: the "add" button beside the title (or beside
 *  the pills, when the list is one of an area's `tabs`: the lit pill is the
 *  title then), a search box, and one row per thing. With `groups`
 *  ([[id, label, hint], ...]) the rows are split under headings by their
 *  `group`, the hint saying what can be done with that group. `rows`
 *  undefined = still loading; `error` is said in place of the rows; `hint`
 *  explains the list, under it. `oneLine` cuts long titles to one line (a
 *  task's title is a whole prompt), each unfolded by a click.
 *  @param {{ icon?: string, title?: string, tabs?: TabItem[], add?: { href: string, label: string },
 *            rows?: ListRow[], groups?: [id: string, label: string, hint?: string][], empty?: Child,
 *            error?: string, hint?: Child, oneLine?: boolean }} props */
function List({ icon, title, tabs, add, rows, groups, empty, error, hint, oneLine }) {
    const [filter, setFilter] = useState('');
    const shown = (rows || []).filter(row => matchesFilter(`${row.title} ${row.detail}`, filter));
    const block = part => html`<div class=${'list-rows' + (oneLine ? ' list-one-line' : '')}>
        ${part.map(row => html`<${ListRowView} key=${row.key} row=${row} oneLine=${oneLine} />`)}
    </div>`;
    const addButton = add && html`<a href=${add.href} class="btn btn-primary"><i class="bi bi-plus-lg"></i> ${add.label}</a>`;
    // One root element, not a fragment: Preact misplaces an element that
    // appears later beside a fragment (the MCP line of #/tools landed on top).
    return html`<div>
        ${tabs ? html`<${Tabs} items=${tabs}>${addButton}<//>`
            : html`<div class="d-flex flex-wrap gap-2 justify-content-between align-items-center mb-3">
                <h3 class="mb-0"><i class=${'bi ' + icon}></i> ${title}</h3>${addButton}
            </div>`}
        <div class="mb-3"><${SearchBox} value=${filter} onInput=${setFilter} /></div>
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
