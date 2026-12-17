/* #/agents/memory/<id> — what an agent remembers: its subjects and the text
 * its model reads at every turn. #/agents/memory/<id>?forget=<topic> is the
 * preview of forgetting one subject: everything that holds it, ticked when it
 * is tied to the subject and only proposed when it merely names it. Nothing
 * is removed before the confirmation (server/app/engine/memory_forget.py).
 */
'use strict';

// The functions below stay local to this block.
{
const memoryUrl = id => `#/agents/memory/${encodeURIComponent(id)}`;
const forgetUrl = (id, topic) => `${memoryUrl(id)}?forget=${encodeURIComponent(topic)}`;

/** One thing the preview found: a tick box when it can be picked, what it is,
 *  the excerpt, and in `children` a control of its own (a session's choice). */
function Found({ checked, onChange, head, badges, excerpt, children }) {
    const Main = onChange ? 'label' : 'div';
    return html`<div class="list-row flex-wrap align-items-start">
        <${Main} class="list-row-main d-flex gap-2">
            ${onChange && html`<input class="form-check-input flex-shrink-0" type="checkbox" checked=${checked}
                                      onChange=${e => onChange(e.target.checked)} />`}
            <span><strong>${head}</strong> ${badges}
                <div class="small text-secondary text-break">${excerpt}</div></span>
        <//>
        ${children}
    </div>`;
}

const badge = (label, style = 'text-bg-light border') => html` <span class=${'badge fw-normal ' + style}>${i18n(label)}</span>`;

/** A group of the preview: always drawn, saying so when it found nothing. */
function Group({ icon, title, hint, items, children }) {
    return html`<${Section} icon=${icon} title=${title}>
        ${hint && html`<div class="form-text mt-0 mb-2">${hint}</div>`}
        ${children}
        ${items.length ? html`<div class="list-rows">${items}</div>` : html`<p class="text-secondary mb-0">${i18n('memory.nothingFound')}</p>`}
    <//>`;
}

function Report({ id, report }) {
    const lines = [
        i18n(report.line ? 'memory.doneLine' : 'memory.doneNoLine'),
        report.aliases > 0 && i18n('memory.doneAliases', { n: report.aliases }),
        i18n('memory.doneChunks', { n: report.chunks.length }),
        i18n('memory.doneContext', { n: report.context_entries }),
        report.deleted.length > 0 && i18n('memory.doneDeleted', { n: report.deleted.length }),
        report.cleared.length > 0 && i18n('memory.doneCleared', { n: report.cleared.length }),
        report.runs > 0 && i18n('memory.doneRuns', { n: report.runs }),
        report.tasks > 0 && i18n('memory.doneTasks', { n: report.tasks }),
    ].filter(Boolean);
    return html`<div class="page-narrow">
        <h3><i class="bi bi-check2-circle"></i> ${i18n('memory.doneTitle', { topic: report.topic })}</h3>
        <${Section}>
            <ul class="mb-0">${lines.map(line => html`<li>${line}</li>`)}</ul>
            ${report.skipped.length > 0 && html`<div class="alert alert-warning mt-3 mb-0">${i18n('memory.skipped')}
                <ul class="mb-0">${report.skipped.map(item => html`<li>${item.id}: ${i18n('memory.skipped_' + item.reason)}</li>`)}</ul></div>`}
            ${report.in_prompt && html`<div class="alert alert-warning mt-3 mb-0">${i18n('memory.stillInPrompt')}</div>`}
        <//>
        <a class="btn btn-primary" href=${memoryUrl(id)}>${i18n('memory.back')}</a>
    </div>`;
}

function ForgetTopic({ id, topic }) {
    const path = `/agents/${encodeURIComponent(id)}/memory/forget`;
    const [terms, setTerms] = useState('');
    // undefined = searching, null = the search failed.
    const [found, setFound] = useState();
    const [picked, setPicked] = useState();
    const [report, setReport] = useState();
    const [working, setWorking] = useState(false);

    const search = async list => {
        setFound(undefined);
        try {
            const result = await App.api('POST', path + '/preview', { topic, terms: list });
            setTerms(result.terms.join(', '));
            setPicked({ chunks: result.chunks.filter(chunk => chunk.certain).map(chunk => chunk.id), sessions: {}, runs: [], tasks: [] });
            setFound(result);
        } catch (error) {
            App.toast(error.message, 'danger');
            setFound(null);
        }
    };
    useEffect(() => { setReport(); search([]); }, [id, topic]);

    const toggle = (group, key) => on => setPicked(now => ({ ...now, [group]: on ? [...now[group], key] : now[group].filter(other => other !== key) }));
    const choose = (session, action) => setPicked(now => {
        const sessions = { ...now.sessions, [session]: action };
        if (!action) delete sessions[session];
        return { ...now, sessions };
    });
    const forget = async () => {
        if (!await confirmDialog({ text: i18n('memory.confirmForget', { topic: found.topic }), action: i18n('memory.forget'), danger: true })) return;
        setWorking(true);
        try {
            setReport(await App.api('POST', path, { topic: found.topic, terms: found.terms, ...picked }));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        setWorking(false);
    };

    if (report) return html`<${Report} id=${id} report=${report} />`;
    const linked = (found?.sessions || []).reduce((sum, session) => sum + session.context, 0);
    return html`<div class="page-narrow">
        <h3><i class="bi bi-eraser"></i> ${i18n('memory.forgetTitle', { topic: found?.topic || topic })}</h3>
        <p class="form-text">${i18n('memory.forgetIntro')}</p>
        <form class="mb-3" onSubmit=${event => { event.preventDefault(); search(terms.split(',').map(term => term.trim()).filter(Boolean)); }}>
            <${Field} label=${i18n('memory.terms')} hint=${i18n('memory.termsHint')}>
                <div class="input-group">
                    <input type="text" class="form-control" value=${terms} onInput=${e => setTerms(e.target.value)} />
                    <button type="submit" class="btn btn-outline-secondary" disabled=${found === undefined}>
                        <i class="bi bi-search"></i> ${i18n('memory.searchAgain')}</button>
                </div>
            <//>
        </form>
        ${found === undefined && html`<div class="spinner-border spinner-border-sm"></div>`}
        ${found === null && html`<p class="text-danger">${i18n('memory.loadError')}</p>`}
        ${found && html`
            <${Group} icon="bi-journal-text" title=${i18n('memory.groupMemory')}
                      hint=${i18n(found.listed ? 'memory.lineGoes' : found.known ? 'memory.lineUnlisted' : 'memory.lineUnknown')}
                      items=${found.chunks.map(chunk => html`<${Found} key=${chunk.id}
                          checked=${picked.chunks.includes(chunk.id)} onChange=${toggle('chunks', chunk.id)}
                          head=${chunk.kind === 'index' ? chunk.id : formatWhen(chunk.date)} excerpt=${chunk.excerpt}
                          badges=${html`${badge('memory.kind_' + chunk.kind)}${badge(chunk.certain ? 'memory.certain' : 'memory.candidate',
                                                                                    chunk.certain ? 'text-bg-primary' : 'text-bg-secondary')}`} />`)} />
            ${found.topics.length > 0 && html`<${Group} icon="bi-tags" title=${i18n('memory.groupTopics')} hint=${i18n('memory.groupTopicsHint')}
                      items=${found.topics.map(other => html`<${Found} key=${other.topic} head=${other.topic} excerpt=${other.excerpt}>
                          <a class="btn btn-sm btn-outline-secondary" href=${forgetUrl(id, other.topic)}>${i18n('memory.forget')}</a>
                      <//>`)} />`}
            <${Group} icon="bi-chat-dots" title=${i18n('memory.groupSessions')}
                      hint=${html`${i18n('memory.groupSessionsHint')}${linked > 0 && ' ' + i18n('memory.contextGoes', { n: linked })}`}
                      items=${found.sessions.map(session => html`<${Found} key=${session.id}
                          head=${session.title || session.id} excerpt=${session.excerpt}
                          badges=${html`<small class="text-secondary">${formatWhen(session.updated_at)}</small>
                              ${session.source && html` <span class="badge fw-normal text-bg-light border">${session.source}</span>`}
                              ${session.relearn && badge('memory.relearn', 'text-bg-warning')}
                              ${session.busy && badge('memory.busy', 'text-bg-secondary')}`}>
                          <select class="form-select form-select-sm w-auto" aria-label=${i18n('memory.sessionAction')} disabled=${session.busy}
                                  value=${picked.sessions[session.id] || ''} onChange=${e => choose(session.id, e.target.value)}>
                              <option value="">${i18n('memory.sessionKeep')}</option>
                              <option value="clear">${i18n('memory.sessionClear')}</option>
                              <option value="delete">${i18n('memory.sessionDelete')}</option>
                          </select>
                      <//>`)} />
            <${Group} icon="bi-lightbulb" title=${i18n('memory.groupRuns')} hint=${i18n('memory.groupRunsHint')}
                      items=${found.runs.map(run => html`<${Found} key=${run.started}
                          checked=${picked.runs.includes(run.started)} onChange=${toggle('runs', run.started)}
                          head=${formatWhen(run.started)} excerpt=${run.excerpt} />`)} />
            <${Group} icon="bi-calendar-check" title=${i18n('memory.groupTasks')} hint=${i18n('memory.groupTasksHint')}
                      items=${found.tasks.map(task => html`<${Found} key=${task.id}
                          checked=${picked.tasks.includes(task.id)} onChange=${toggle('tasks', task.id)}
                          head=${task.id} excerpt=${task.excerpt} />`)} />
            <p class="form-text">${i18n('memory.outOfReach')}</p>
            <div class="save-bar">
                <button type="button" class="btn btn-danger" disabled=${working} onClick=${forget}>
                    <i class="bi bi-eraser"></i> ${i18n('memory.forget')}</button>
                <a href=${memoryUrl(id)} class="btn btn-outline-secondary">${i18n('common.cancel')}</a>
            </div>`}
    </div>`;
}

function MemoryList({ id }) {
    const [agent] = useApi(`/agents/${encodeURIComponent(id)}`);
    const [memory, , failed] = useApi(`/agents/${encodeURIComponent(id)}/memory`);
    // Something the memory holds under no topic: an agent that remembered
    // before topics existed has only archived texts.
    const [words, setWords] = useState('');
    const rows = memory === undefined ? undefined : (memory?.topics || []).map(entry => ({
        key: entry.topic, href: forgetUrl(id, entry.topic), title: entry.topic,
        badges: !entry.listed && badge('memory.unlisted', 'text-bg-secondary'),
        detail: [entry.text, entry.verified && i18n('memory.verified', { date: entry.verified }),
                 i18n('memory.chunkCount', { n: entry.chunks })].filter(Boolean).join(' · '),
        actions: [{ label: i18n('memory.forget'), icon: 'bi-eraser', danger: true, onClick: () => { location.hash = forgetUrl(id, entry.topic); } }],
    }));
    return html`<div class="page-narrow">
        ${memory && !memory.enabled && html`<div class="alert alert-secondary">${i18n('memory.off')}</div>`}
        <${List} icon="bi-journal-text" title=${i18n('memory.title', { name: agent ? App.agentName(agent) : id })} rows=${rows}
                 empty=${failed ? i18n('memory.loadError') : i18n('memory.empty')} />
        ${memory && html`<${Section} icon="bi-eye" title=${i18n('memory.promptTitle')}>
            <div class="form-text mt-0 mb-2">${i18n('memory.promptHint')}</div>
            ${memory.prompt ? html`<pre class="update-output small mb-0">${memory.prompt}</pre>`
                            : html`<p class="text-secondary mb-0">${i18n('memory.promptEmpty')}</p>`}
        <//>`}
        <form class="mt-3" onSubmit=${event => { event.preventDefault(); if (words.trim()) location.hash = forgetUrl(id, words.trim()); }}>
            <${Field} label=${i18n('memory.other')} hint=${i18n('memory.otherHint')}>
                <div class="input-group">
                    <input type="text" class="form-control" maxlength="60" value=${words} onInput=${e => setWords(e.target.value)} />
                    <button type="submit" class="btn btn-outline-secondary"><i class="bi bi-search"></i> ${i18n('memory.searchAgain')}</button>
                </div>
            <//>
        </form>
        <p class="form-text mt-3">${i18n('memory.intro')}
            ${' '}<a href=${'#/agents/edit/' + encodeURIComponent(id)}>${i18n('memory.toAgent')}</a></p>
    </div>`;
}

function AgentMemory({ args, query }) {
    const [id] = args;
    // An address without an agent has nothing to show: the list of agents is
    // where one is picked.
    useEffect(() => { if (!id) location.hash = '#/agents'; }, [id]);
    if (!id) return null;
    // Two components, so coming back from a forgetting reads the list again.
    return query.forget ? html`<${ForgetTopic} id=${id} topic=${query.forget} />` : html`<${MemoryList} id=${id} />`;
}

Pages.define(AgentMemory);
}
