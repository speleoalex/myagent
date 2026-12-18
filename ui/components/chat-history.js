'use strict';
/* The chat history: the current chat on top, then the stored ones by day.
 *
 * One component in one place: a column beside the chat from 1200px up, a
 * panel that slides in over it below (style.css, .history-side). The filter
 * is the same in both, and survives the panel closing.
 */

/** "Today", "Yesterday" or the full date.
 *  @param {string} [iso] */
function historyDay(iso) {
    const date = iso ? new Date(iso) : null;
    if (!date || isNaN(date.getTime())) return i18n('chat.unknownDate');
    const midnight = day => new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime();
    const days = Math.round((midnight(new Date()) - midnight(date)) / 86400000);
    if (days <= 0) return i18n('chat.today');
    if (days === 1) return i18n('chat.yesterday');
    return date.toLocaleDateString(I18n.getDateLocale(), { day: '2-digit', month: 'long', year: 'numeric' });
}

const SOURCE_ICONS = { telegram: 'bi-telegram', mail: 'bi-envelope', autonomous: 'bi-robot' };

/** A stored chat, as GET /sessions lists it.
 *  @typedef {{ id?: string, title?: string, agent_id?: string, message_count?: number, updated_at?: string,
 *              source?: string, channel?: string, unread?: boolean }} SessionSummary */

/** @typedef {Object} ChatHistoryProps
 *  @property {SessionSummary[]} [sessions] the stored ones; undefined while loading
 *  @property {{ title: string, agent_id: string, count: number }} [current] the chat in use
 *  @property {string} active the id shown, '' for the current chat
 *  @property {(id: string) => string} name an agent's name
 *  @property {boolean} open the panel below 1200px
 *  @property {() => void} onClose
 *  @property {(session: SessionSummary) => void} onDelete
 */

/** @param {ChatHistoryProps} props */
function ChatHistory({ sessions, current, active, name, open, onClose, onDelete }) {
    const [query, setQuery] = useState('');
    const words = query.trim().toLowerCase();
    // Connector chats show where they come from; the filter matches what the
    // badge says, so typing it keeps the row.
    const sourceOf = (/** @type {SessionSummary} */ session) => session.source || (session.channel ? i18n('chat.channelSource') : '');
    const shown = (sessions || []).filter(session => !words
        || `${session.title || ''} ${name(session.agent_id)} ${sourceOf(session)} ${session.channel || ''}`.toLowerCase().includes(words));
    let lastDay = null;
    const row = (/** @type {SessionSummary} */ session, /** @type {string} */ href, /** @type {boolean} */ isActive) => {
        const source = sourceOf(session);
        const day = session.updated_at !== undefined && historyDay(session.updated_at);
        const heading = day && day !== lastDay && html`<div class="history-group">${day}</div>`;
        if (day) lastDay = day;
        return html`${heading}<div class=${'history-item' + (isActive ? ' active' : '')} key=${session.id || 'current'}>
            <a class="hi-main" href=${href} onClick=${onClose} aria-current=${isActive ? 'page' : null}>
                <div class="hi-title">${session.unread && html`<span class="badge text-bg-primary me-1">${i18n('chat.unread')}</span>`}${session.title || i18n('chat.untitled')}</div>
                <div class="hi-meta">
                    <i class="bi bi-cpu"></i> ${name(session.agent_id)} · ${i18n('chat.messagesCount', { n: session.message_count || 0 })}
                    ${source && html` · <span class="hi-source" title=${session.channel || ''}><i class=${'bi ' + (SOURCE_ICONS[session.source] || 'bi-broadcast-pin')}></i> ${source}</span>`}
                </div>
            </a>
            ${session.updated_at && html`<div class="hi-when">${formatClock(session.updated_at)}</div>`}
            ${session.id && html`<button type="button" class="btn btn-sm btn-link text-danger hi-del" title=${i18n('chat.deleteArchivedTitle')}
                    aria-label=${i18n('chat.deleteArchivedTitle')} onClick=${() => onDelete(session)}><i class="bi bi-trash"></i></button>`}
        </div>`;
    };
    return html`
        <div class=${'history-backdrop' + (open ? ' open' : '')} onClick=${onClose}></div>
        <aside class=${'history-side' + (open ? ' open' : '')} aria-label=${i18n('chat.historyTitle')}>
            <div class="d-flex gap-2 mb-2">
                <div class="input-group input-group-sm">
                    <span class="input-group-text"><i class="bi bi-search"></i></span>
                    <input type="search" class="form-control" placeholder=${i18n('chat.searchPlaceholder')} autocomplete="off"
                           aria-label=${i18n('chat.searchPlaceholder')} value=${query} onInput=${event => setQuery(event.target.value)} />
                </div>
                <button type="button" class="btn btn-sm btn-outline-secondary history-close" aria-label=${i18n('common.close')} onClick=${onClose}>
                    <i class="bi bi-x-lg"></i></button>
            </div>
            <div class="history-list flex-grow-1 overflow-auto">
                ${!words && current && html`<div class="history-group">${i18n('chat.currentChat')}</div>`}
                ${!words && current && row({ title: current.title, agent_id: current.agent_id, message_count: current.count }, '#/chat', !active)}
                ${sessions === undefined ? html`<div class="text-secondary text-center py-4"><span class="spinner-border spinner-border-sm"></span></div>`
                    : shown.length ? shown.map(session => row(session, '#/chat/session/' + encodeURIComponent(session.id), session.id === active))
                    : html`<div class="text-secondary text-center py-4">${(sessions || []).length ? i18n('chat.noMatch') : i18n('chat.noSessions')}</div>`}
            </div>
        </aside>`;
}
