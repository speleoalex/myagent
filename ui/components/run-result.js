/** How a task's run went, as a badge. */
function RunResult({ result, when, reply, running }) {
    if (running) {
        return html` <span class="badge fw-normal text-bg-primary" title=${formatWhen(running)}>
            <span class="spinner-border spinner-border-sm"></span> ${i18n('tasks.running')}</span>`;
    }
    if (!result) return null;
    const style = { acted: 'success', undelivered: 'warning', noop: 'secondary', error: 'danger',
                    timeout: 'danger', stopped: 'warning' }[result] || 'secondary';
    const title = [formatWhen(when), reply].filter(Boolean).join(' — ');
    return html` <span class=${'badge fw-normal text-bg-' + style} title=${title}>${i18n('tasks.result.' + result)}</span>`;
}
