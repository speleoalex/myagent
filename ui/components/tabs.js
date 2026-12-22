/** One pill: where it goes, the i18n key of its label, its icon, and how
 *  many things it holds, when that is worth showing.
 *  @typedef {[href: string, label: string, icon: string, count?: number]} TabItem */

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
    const lit = items.findIndex(([href]) => href === active);
    // One row always: the pills from `shown` on that do not fit go in the
    // "⋯" menu, the lit one excepted, since it is the page's title.
    const [shown, setShown] = useState(items.length);
    const strip = useRef(/** @type {HTMLElement | null} */ (null));
    useLayoutEffect(() => {
        const row = /** @type {HTMLElement} */ (strip.current);
        const pills = /** @type {HTMLElement[]} */ ([...row.children]);
        const more = /** @type {HTMLElement} */ (pills.pop());
        const fit = () => {
            const style = getComputedStyle(row);
            const gap = parseFloat(style.columnGap);
            // Every pill is measured at its full width, the lit one too
            // while its label is cut; the pills out of the row are still
            // there (.page-tab-out), so they keep a width.
            const widths = pills.map(pill => gap + Math.max(pill.getBoundingClientRect().width,
                pill.scrollWidth + pill.offsetWidth - pill.clientWidth));
            let room = /** @type {HTMLElement} */ (row.parentElement).clientWidth + gap
                - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
            if (widths.reduce((sum, width) => sum + width, 0) <= room) return setShown(pills.length);
            room -= more.offsetWidth + gap + (widths[lit] || 0);
            let count = 0;
            for (; count < pills.length; count++) {
                if (count === lit) continue;
                if (widths[count] > room) break;
                room -= widths[count];
            }
            setShown(count);
        };
        // The row's width, and the pills' when fonts or the language change.
        const observer = new ResizeObserver(fit);
        [/** @type {HTMLElement} */ (row.parentElement), ...pills].forEach(element => observer.observe(element));
        return () => observer.disconnect();
    }, [items.length, lit]);
    const out = items.filter((_, index) => index >= shown && index !== lit);
    // The menu leaves the row, which clips (.page-tabs): placed as fixed.
    return html`<nav class="d-flex flex-wrap gap-2 align-items-center mb-3">
        <div class="page-tabs" ref=${strip}>
            ${items.map(([href, label, icon, count], index) => html`<a href=${href} aria-current=${index === lit ? 'page' : undefined}
                    class=${'btn' + (index >= shown && index !== lit ? ' page-tab-out' : '')}>
                <i class=${'bi ' + icon}></i> ${i18n(label)}${count !== undefined && html`<${Badge}>${count}<//>`}</a>`)}
            <div class=${'dropdown' + (out.length ? '' : ' page-tab-out')}>
                <button type="button" class="btn" data-bs-toggle="dropdown" data-bs-popper-config='{"strategy":"fixed"}'
                        aria-label=${i18n('common.more')} title=${i18n('common.more')}><i class="bi bi-three-dots"></i></button>
                <ul class="dropdown-menu dropdown-menu-end">
                    ${out.map(([href, label, icon, count]) => html`<li><a class="dropdown-item" href=${href}>
                        <i class=${'bi ' + icon}></i> ${i18n(label)}${count !== undefined && html`<${Badge}>${count}<//>`}</a></li>`)}
                </ul>
            </div>
        </div>
        ${children && html`<span class="ms-auto">${children}</span>`}
    </nav>`;
}

/** @type {TabItem[]} */
const TOOLS_TABS = [
    ['#/tools', 'tools.title', 'bi-tools'],
    ['#/tools/skills', 'skills.title', 'bi-journal-text'],
    ['#/tools/mcp', 'mcp.title', 'bi-plugin'],
    ['#/tools/readers', 'readers.title', 'bi-file-earmark-text'],
    ['#/tools/addons', 'addons.title', 'bi-box-seam'],
];
