/** One thing the "⋯" menu can do.
 *  @typedef {{ label: string, icon: string, onClick: () => void, danger?: boolean }} MenuAction */

/** What `cond && {...}` leaves when the condition does not hold.
 *  @typedef {false | null | undefined | '' | 0} Falsy */

/** The "⋯" button of a row or a page: everything that can be done to one
 *  thing, in the same place everywhere. A false entry is skipped, so callers
 *  can write `cond && {...}`.
 *  @param {{ actions: (MenuAction | Falsy)[] }} props */
function ActionMenu({ actions }) {
    const shown = /** @type {MenuAction[]} */ (actions.filter(Boolean));
    if (!shown.length) return null;
    return html`<div class="dropdown">
        <button type="button" class="btn btn-outline-secondary" data-bs-toggle="dropdown"
                aria-label=${i18n('common.actions')}><i class="bi bi-three-dots"></i></button>
        <ul class="dropdown-menu dropdown-menu-end">
            ${shown.map(action => html`<li>
                <button type="button" class=${'dropdown-item' + (action.danger ? ' text-danger' : '')} onClick=${action.onClick}>
                    <i class=${'bi ' + action.icon}></i> ${action.label}</button>
            </li>`)}
        </ul>
    </div>`;
}
