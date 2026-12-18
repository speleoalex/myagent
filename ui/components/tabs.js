/** One pill: where it goes, the i18n key of its label, its icon.
 *  @typedef {[href: string, label: string, icon: string]} TabItem */

/** The pill row of an area that holds several lists, drawn as one segmented
 *  control (.page-tabs: the lit pill is aria-current). The pill lit is the one
 *  whose address is the longest prefix of the current one, so a form
 *  (#/tools/mcp/edit/x) keeps its list's pill (#/tools/mcp) lit.
 *  Plain buttons, not .nav-link: the navbar code lights every .nav-link whose
 *  address prefixes the current one, which would light two pills at once.
 *  The lit pill is the page's title: a page under the pills repeats it in no
 *  heading. `children` go at the end of the row (a list's "add" button).
 *  @param {{ items: TabItem[], children?: Child }} props */
function Tabs({ items, children }) {
    const here = location.hash.split('?')[0];
    const active = items.map(([href]) => href)
        .filter(href => here === href || here.startsWith(href + '/'))
        .sort((a, b) => b.length - a.length)[0];
    // The row scrolls where it does not fit: the lit pill is brought into it.
    const strip = useRef(/** @type {HTMLElement | null} */ (null));
    useEffect(() => {
        strip.current?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }, [active]);
    return html`<nav class="d-flex flex-wrap gap-2 align-items-center mb-3">
        <div class="page-tabs" ref=${strip}>
            ${items.map(([href, label, icon]) => html`<a href=${href} aria-current=${href === active ? 'page' : undefined} class="btn">
                <i class=${'bi ' + icon}></i> ${i18n(label)}</a>`)}
        </div>
        ${children && html`<span class="ms-auto">${children}</span>`}
    </nav>`;
}

/** @type {TabItem[]} */
const TOOLS_TABS = [
    ['#/tools', 'tools.title', 'bi-tools'],
    ['#/tools/skills', 'skills.title', 'bi-journal-text'],
    ['#/tools/mcp', 'mcp.title', 'bi-plugin'],
    ['#/tools/addons', 'addons.title', 'bi-box-seam'],
];
