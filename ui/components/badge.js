/** A Bootstrap colour, as its classes spell it.
 *  @typedef {'primary' | 'secondary' | 'success' | 'danger' | 'warning' | 'info' | 'light' | 'dark'} Tone */

/** A small label beside a name: a state, an origin, a count. A "light" one
 *  gets a border, without one it melts into the page. The space in front
 *  keeps it off the text it follows.
 *  @param {{ tone?: Tone, icon?: string, title?: string, children?: Child }} props */
function Badge({ tone = 'secondary', icon, title, children }) {
    return html` <span class=${`badge fw-normal text-bg-${tone}` + (tone === 'light' ? ' border' : '')} title=${title}>
        ${icon && html`<i class=${'bi ' + icon}></i> `}${children}</span>`;
}

/** Where a model or an MCP server runs, as the server classifies it
 *  (app/locality.py): there, not here, because Ollama's ':cloud' models make
 *  the name matter and that rule already lives on the server.
 *  @param {{ cloud?: boolean }} props */
function Locality({ cloud }) {
    return html`<${Badge} tone=${cloud ? 'info' : 'light'} icon=${cloud ? 'bi-cloud' : 'bi-house-door'}
        title=${i18n(cloud ? 'common.cloudTitle' : 'common.localTitle')}>${i18n(cloud ? 'common.cloud' : 'common.local')}<//>`;
}

/** The same, for an <option>, which holds text only.
 *  @param {{ cloud?: boolean }} [item] */
const localityMark = item => item ? (item.cloud ? '☁️ ' : '🏠 ') : '';

/** The colour of each run outcome (Task.last_result): the label below and the
 *  dots on a task's runs (pages/tasks/edit.js).
 *  @type {Record<string, Tone>} */
const RUN_TONES = { acted: 'success', undelivered: 'warning', noop: 'secondary', error: 'danger',
                    timeout: 'danger', stopped: 'warning' };

/** How a task's run went: `result` as the server stores it (Task.last_result),
 *  `when` it ended and what the agent said; `running` is when a run that has
 *  not ended started.
 *  @param {{ result?: 'acted' | 'undelivered' | 'noop' | 'error' | 'timeout' | 'stopped' | '', when?: string,
 *            reply?: string, running?: string }} props */
function RunResult({ result, when, reply, running }) {
    if (running) {
        return html`<${Badge} tone="primary" title=${formatWhen(running)}>
            <span class="spinner-border spinner-border-sm"></span> ${i18n('tasks.running')}<//>`;
    }
    if (!result) return null;
    return html`<${Badge} tone=${RUN_TONES[result] || 'secondary'} title=${[formatWhen(when), reply].filter(Boolean).join(' — ')}>${i18n('tasks.result.' + result)}<//>`;
}
