/** The list every screen uses: a title with the "add" button, a search box,
 *  and one row per thing. A row is { key, href, title, lead, detail, badges,
 *  group, actions }: clicking it opens `href` (a row without one only shows
 *  itself), `lead` is drawn before the title (an avatar), `actions` fill its
 *  "⋯" menu. With `groups` ([[id, label, hint], ...]) the
 *  rows are split under headings by their `group`, the hint saying what can be
 *  done with that group. `rows` undefined = still loading. */
/** Where a model or an MCP server runs, as the server classifies it
 *  (app/locality.py): there, not here, because Ollama's ':cloud' models make
 *  the name matter and that rule already lives on the server. */
function Locality({ cloud }) {
    return html` <span class=${'badge fw-normal ' + (cloud ? 'text-bg-info' : 'text-bg-light border')}
        title=${i18n(cloud ? 'common.cloudTitle' : 'common.localTitle')}>
        <i class=${'bi ' + (cloud ? 'bi-cloud' : 'bi-house-door')}></i> ${i18n(cloud ? 'common.cloud' : 'common.local')}</span>`;
}

/** The same, for an <option>, which holds text only. */
const localityMark = item => item ? (item.cloud ? '☁️ ' : '🏠 ') : '';

function List({ icon, title, add, rows, groups, empty }) {
    const [filter, setFilter] = useState('');
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = (rows || []).filter(row => {
        const text = `${row.title} ${row.detail}`.toLowerCase();
        return words.every(word => text.includes(word));
    });
    const block = part => html`<div class="list-rows">
        ${part.map(row => {
            const Main = row.href ? 'a' : 'div';
            return html`<div class="list-row" key=${row.key}>
                <${Main} class="list-row-main" href=${row.href}>
                    ${row.lead}<strong>${row.title}</strong> ${row.badges}
                    <div class="list-row-detail small text-secondary text-break">${row.detail}</div>
                <//>
                <${ActionMenu} actions=${row.actions || []} />
            </div>`;
        })}
    </div>`;
    // One root element, not a fragment: Preact misplaces an element that
    // appears later beside a fragment (the MCP line of #/tools landed on top).
    return html`<div>
        <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center mb-3">
            <h3 class="mb-0"><i class=${'bi ' + icon}></i> ${title}</h3>
            ${add && html`<a href=${add.href} class="btn btn-primary"><i class="bi bi-plus-lg"></i> ${add.label}</a>`}
        </div>
        <input type="search" class="form-control mb-3" value=${filter} placeholder=${i18n('common.search')}
               aria-label=${i18n('common.search')} onInput=${e => setFilter(e.target.value)} />
        ${!rows && html`<div class="spinner-border spinner-border-sm"></div>`}
        ${rows && !shown.length && html`<p class="text-secondary">${rows.length ? i18n('common.noMatch') : empty}</p>`}
        ${groups ? groups.map(([id, label, hint]) => {
            const part = shown.filter(row => row.group === id);
            return part.length > 0 && html`<h6 class="mt-4 mb-1">${label}</h6>
                ${hint && html`<div class="form-text mt-0 mb-2">${hint}</div>`}${block(part)}`;
        }) : shown.length > 0 && block(shown)}
    </div>`;
}
