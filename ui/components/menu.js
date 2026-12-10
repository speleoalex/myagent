/** The "⋯" button of a row or a page: everything that can be done to one
 *  thing, in the same place everywhere. An action is { label, icon, onClick,
 *  danger }; a false entry is skipped, so callers can write `cond && {...}`. */
function ActionMenu({ actions }) {
    const shown = actions.filter(Boolean);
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
