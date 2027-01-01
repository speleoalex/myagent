'use strict';
/* The chat history: the chats of this page, the channels' and the automatic
 * ones under a tab each, by day at first and by month further back, with the
 * archived ones folded at the end.
 *
 * One component in one place: a column beside the chat from 1200px up, a
 * panel that slides in over it below (style.css, .history-side). The tab and
 * the filters are the same in both, and survive the panel closing.
 */

const SOURCE_ICONS = { telegram: 'bi-telegram', mail: 'bi-envelope', autonomous: 'bi-robot', cli: 'bi-terminal' };

/** Where a chat was held, by tab: the key of its label and of what an empty
 *  tab says.
 *  @type {Record<string, [label: string, empty: string]>} */
const HISTORY_TABS = {
    web: ['chat.historyWeb', 'chat.noSessions'],
    channels: ['chat.historyChannels', 'chat.noChannelSessions'],
    automatic: ['chat.historyAutomatic', 'chat.noAutomaticSessions'],
};

/** A stored chat, as GET /sessions lists it.
 *  @typedef {{ id?: string, title?: string, agent_id?: string, message_count?: number, updated_at?: string,
 *              source?: string, channel?: string, unread?: boolean, running?: boolean, archived?: boolean,
 *              live?: boolean, open?: boolean, slot?: string, connected?: boolean }} SessionSummary
 *  `live`: a channel goes on writing it; `open`: a client holds it under `slot`, and `connected` says
 *  that a page is open on it now: then it is entered where it is, and otherwise read like a stored one. */

/** The tab a stored chat belongs to. A chat of this page has no provenance;
 *  one started by a script or from the command line (`cli`) is automatic.
 *  @param {SessionSummary} session */
function historyTab(session) {
    if (['autonomous', 'cli'].includes(session.source)) return 'automatic';
    return session.source || session.channel ? 'channels' : 'web';
}

/** A chat untouched for this long is offered for archiving. */
const OLD_CHAT_MS = 30 * 86400000;

/** A heading of the history. `folds`: it can be closed.
 *  @typedef {{ id: string, label: string, day?: boolean, folds?: boolean }} HistoryGroup */

/** The group of a date: the last two days by name, the rest of the week
 *  together, then one per month, which can be folded.
 *  @param {string} [iso]
 *  @returns {HistoryGroup} */
function historyPeriod(iso) {
    const date = iso ? new Date(iso) : null;
    if (!date || isNaN(date.getTime())) return { id: 'unknown', label: i18n('chat.unknownDate') };
    const midnight = day => new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime();
    const now = new Date();
    const days = Math.round((midnight(now) - midnight(date)) / 86400000);
    if (days <= 0) return { id: 'today', label: i18n('chat.today'), day: true };
    if (days === 1) return { id: 'yesterday', label: i18n('chat.yesterday'), day: true };
    if (days <= 7) return { id: 'week', label: i18n('chat.lastDays') };
    const year = date.getFullYear() === now.getFullYear() ? undefined : 'numeric';
    return { id: `${date.getFullYear()}-${date.getMonth()}`, folds: true,
             label: date.toLocaleDateString(I18n.getDateLocale(), { month: 'long', year }) };
}

/** @typedef {Object} ChatHistoryProps
 *  @property {SessionSummary[]} [sessions] the stored ones, newest first; undefined while loading
 *  @property {{ title: string, agent_id: string, count: number, running: boolean }} [current] the chat in use
 *  @property {string} currentUrl its address
 *  @property {string} active the id shown, '' for the current chat
 *  @property {(id: string) => string} name an agent's name
 *  @property {boolean} open the panel below 1200px
 *  @property {() => void} onClose
 *  @property {(session: SessionSummary) => void} onDelete
 *  @property {(ids: string[], archived: boolean) => void} onArchive
 */

/** Whether a chat is going on: turning while it is being answered, still when
 *  it is only open somewhere (here, in a browser tab, on a channel).
 *  @param {{ running?: boolean, elsewhere?: boolean }} props */
function ChatState({ running, elsewhere }) {
    const label = i18n(running ? 'chat.running' : elsewhere ? 'chat.openElsewhere' : 'chat.active');
    return html`<i class=${running ? 'spinner-border spinner-border-sm text-success' : `bi ${elsewhere ? 'bi-pc-display' : 'bi-chat-dots-fill'} text-success`}
        role="img" title=${label} aria-label=${label}></i>`;
}

/** @param {ChatHistoryProps} props */
function ChatHistory({ sessions, current, currentUrl, active, name, open, onClose, onDelete, onArchive }) {
    const [query, setQuery] = useState('');
    const [tab, setTab] = useState('web');
    const [pickedAgent, setPickedAgent] = useState('');
    // Folded or unfolded by hand; a group not here follows the default.
    const [unfolded, setUnfolded] = useState(/** @type {Record<string, boolean>} */ ({}));
    // The tab follows the chat on screen, so an address opens on its own.
    const shownChat = (sessions || []).find(session => session.id === active);
    const activeTab = shownChat ? historyTab(shownChat) : active ? '' : 'web';
    useEffect(() => { if (activeTab) setTab(activeTab); }, [active, activeTab]);

    const found = (sessions || []).filter(session => matchesFilter(
        `${session.title || ''} ${name(session.agent_id)} ${session.source || ''} ${session.channel || ''}`, query));
    const inTab = (sessions || []).filter(session => historyTab(session) === tab);
    const agents = [...new Set(inTab.map(session => session.agent_id))]
        .sort((a, b) => name(a).localeCompare(name(b)));
    // A pick with no chat in this tab waits for the tab that has some.
    const agent = agents.includes(pickedAgent) ? pickedAgent : '';
    const shown = found.filter(session => historyTab(session) === tab && (!agent || session.agent_id === agent));

    const listed = shown.filter(session => !session.archived);
    const archived = shown.filter(session => session.archived);
    const old = query.trim() ? [] : listed.filter(session => Date.now() - Date.parse(session.updated_at) > OLD_CHAT_MS);

    /** @type {(HistoryGroup & { rows: SessionSummary[] })[]} */
    const groups = [];
    for (const session of listed) {
        const period = historyPeriod(session.updated_at);
        const group = groups.find(each => each.id === period.id);
        if (group) group.rows.push(session);
        else groups.push({ ...period, rows: [session] });
    }

    const row = (/** @type {SessionSummary} */ session, /** @type {string} */ href, /** @type {boolean} */ isActive, /** @type {boolean} */ day) => {
        const time = session.updated_at && (day
            ? new Date(session.updated_at).toLocaleTimeString(I18n.getDateLocale(), { hour: '2-digit', minute: '2-digit' })
            : formatClock(session.updated_at));
        const title = session.title || i18n('chat.untitled');
        return html`<div class=${'history-item' + (isActive ? ' active' : '')} key=${session.id || 'current'}>
            <a class="hi-main" href=${href} onClick=${onClose} aria-current=${isActive ? 'page' : null}
               title=${`${title}\n${i18n('chat.messagesCount', { n: session.message_count || 0 })}`}>
                <div class="hi-title">${title}</div>
                <div class="hi-meta">
                    ${(session.running || session.live || session.connected || !session.id) && html`<${ChatState} running=${session.running} elsewhere=${session.connected} />`}
                    ${!session.running && session.unread && html`<span class="badge text-bg-primary">${i18n('chat.unread')}</span>`}
                    ${time && html`<span>${time}</span>`}
                    ${tab === 'channels' && html`<i class=${'bi ' + (SOURCE_ICONS[session.source] || 'bi-broadcast-pin')}
                        title=${session.channel || session.source}></i>`}
                    ${!agent && html`<span class="hi-agent">${name(session.agent_id)}</span>`}
                </div>
            </a>
            ${session.id && html`<${ActionMenu} actions=${[
                { label: i18n(session.archived ? 'chat.unarchive' : 'chat.archive'), icon: session.archived ? 'bi-box-arrow-up' : 'bi-archive',
                  onClick: () => onArchive([session.id], !session.archived) },
                { label: i18n('common.delete'), icon: 'bi-trash', danger: true, onClick: () => onDelete(session) }]} />`}
        </div>`;
    };
    // What a closed group or another tab hides: an answer coming, or one to read.
    const news = (/** @type {SessionSummary[]} */ rows) => rows.some(session => session.running)
        ? html` <${ChatState} running />`
        : rows.some(session => session.unread) && html` <span class="history-dot" role="img" aria-label=${i18n('chat.unread')}></span>`;
    const section = (group, index) => {
        // The first group is never folded: a tab with nothing recent would
        // look empty. Nor is a search's, or the one of the chat on screen.
        const isOpen = !group.folds || !!query.trim()
            || (unfolded[group.id] ?? (index === 0 || group.rows.some(session => session.id === active)));
        return html`<section key=${group.id}>
            ${group.folds
                ? html`<button type="button" class="history-group" aria-expanded=${isOpen}
                        onClick=${() => setUnfolded({ ...unfolded, [group.id]: !isOpen })}>
                    <span class="hg-label">${group.label}</span> <span class="fw-normal">${group.rows.length}</span>
                    ${!isOpen && news(group.rows)}
                    <i class=${'bi ms-auto ' + (isOpen ? 'bi-chevron-down' : 'bi-chevron-right')}></i></button>`
                : html`<div class="history-group">${group.label}</div>`}
            ${isOpen && group.rows.map(session => row(session, session.connected
                ? `#/chat?slot=${encodeURIComponent(session.slot)}&guest=1`
                : '#/chat/session/' + encodeURIComponent(session.id), session.id === active, group.day))}
        </section>`;
    };
    const showCurrent = tab === 'web' && current && !query.trim() && !agent;
    return html`
        <div class=${'history-backdrop' + (open ? ' open' : '')} onClick=${onClose}></div>
        <aside class=${'history-side' + (open ? ' open' : '')} aria-label=${i18n('chat.historyTitle')}>
            <div class="d-flex gap-2 mb-2">
                <div class="page-tabs history-tabs">
                    ${Object.entries(HISTORY_TABS).map(([id, [label]]) => {
                        const rows = found.filter(session => historyTab(session) === id);
                        return html`<button type="button" class="btn" aria-current=${id === tab ? 'page' : null} onClick=${() => setTab(id)}>
                            ${i18n(label)}${query.trim() ? html` <span class="fw-normal">${rows.length}</span>`
                                : news(rows)}</button>`;
                    })}
                </div>
                <button type="button" class="btn btn-outline-secondary history-close" aria-label=${i18n('common.close')} onClick=${onClose}>
                    <i class="bi bi-x-lg"></i></button>
            </div>
            <div class="history-filters mb-2">
                <${SearchBox} value=${query} onInput=${setQuery} />
                ${agents.length > 1 && html`<select class="form-select" aria-label=${i18n('nav.agents')} value=${agent}
                        onChange=${event => setPickedAgent(event.target.value)}>
                    <option value="">${i18n('nav.agents')}</option>
                    ${agents.map(id => html`<option value=${id}>${name(id)}</option>`)}
                </select>`}
            </div>
            <div class="history-list flex-grow-1 overflow-auto" key=${tab}>
                ${showCurrent && html`<div class="history-group">${i18n('chat.currentChat')}</div>`}
                ${showCurrent && row({ title: current.title, agent_id: current.agent_id, message_count: current.count, running: current.running }, currentUrl, !active, false)}
                ${sessions === undefined ? html`<${Spinner} />`
                    : groups.length ? groups.map(section)
                    : !archived.length && html`<div class="text-secondary text-center py-4">${i18n(inTab.length ? 'chat.noMatch' : HISTORY_TABS[tab][1])}</div>`}
                ${old.length > 0 && html`<button type="button" class="btn btn-outline-secondary history-archive-old"
                        onClick=${() => onArchive(old.map(session => session.id), true)}>
                    <i class="bi bi-archive"></i> ${i18n('chat.archiveOld', { n: old.length })}</button>`}
                ${archived.length > 0 && section({ id: 'archived', label: i18n('chat.archivedGroup'), folds: true, rows: archived })}
            </div>
        </aside>`;
}
