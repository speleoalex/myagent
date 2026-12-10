/** How a task's run went, as a badge. One wake serves every task due at that
 *  moment with one reply: `shared` > 1 says so, or a reply about another task
 *  would read as this one's. */
function RunResult({ result, when, reply, shared, running }) {
    if (running) {
        return html` <span class="badge fw-normal text-bg-primary" title=${formatWhen(running)}>
            <span class="spinner-border spinner-border-sm"></span> ${i18n('tasks.running')}</span>`;
    }
    if (!result) return null;
    const style = { acted: 'success', undelivered: 'warning', noop: 'secondary', error: 'danger',
                    timeout: 'danger', stopped: 'warning' }[result] || 'secondary';
    const note = shared > 1 ? i18n('tasks.sharedReply', { n: shared }) : '';
    const title = [formatWhen(when), note, reply].filter(Boolean).join(' — ');
    return html` <span class=${'badge fw-normal text-bg-' + style} title=${title}>
        ${i18n('tasks.result.' + result)}${note && html` <i class="bi bi-people" aria-label=${note}></i>`}</span>`;
}
