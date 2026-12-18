/** Something is on its way: alone, or with `text` saying what.
 *  @param {{ text?: string }} props */
const Spinner = ({ text }) => html`<div>
    <span class="spinner-border spinner-border-sm" role="status" aria-label=${text ? undefined : i18n('common.loading')}></span> ${text}</div>`;

/** What stands in for content asked with useApi while it is not there: the
 *  spinner while loading, the error when the request failed. Null once the
 *  data is in, so a component writes `const wait = pending(data, error)` and
 *  returns it when set.
 *  @param {any} data
 *  @param {Error} [error]
 *  @returns {VNode | null} */
const pending = (data, error) => data === undefined ? html`<${Spinner} />`
    : data === null ? html`<p class="text-danger">${error?.message}</p>` : null;
