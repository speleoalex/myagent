/* How numbers are written for people, in one place. */

/** 16384 -> "16k". Context windows are read in binary multiples.
 *  @param {number} count */
function formatTokens(count) {
    if (!count) return '—';
    return count >= 1024 ? `${(count / 1024).toFixed(count % 1024 ? 1 : 0)}k` : String(count);
}

/** 204800 -> "200.0 KB".
 *  @param {number} bytes */
function formatBytes(bytes) {
    if (!bytes) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    const unit = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    return `${(bytes / 1024 ** unit).toFixed(unit ? 1 : 0)} ${units[unit]}`;
}

/** When something runs, in two parts: the day ("today", "tomorrow",
 *  "Mon 4 Aug") and the time; null for no date.
 *  @param {string} [iso]
 *  @returns {{ day: string, time: string } | null} */
function whenParts(iso) {
    const date = iso ? new Date(iso) : null;
    if (!date || isNaN(date.getTime())) return null;
    const locale = I18n.getDateLocale();
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    const day = date.toDateString() === new Date().toDateString() ? i18n('common.today')
        : date.toDateString() === tomorrow.toDateString() ? i18n('common.tomorrow')
        : date.toLocaleDateString(locale, { weekday: 'short', day: 'numeric', month: 'short' });
    return { day, time: date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' }) };
}

/** "today 14:30" or "Mon 4 Aug 09:00": when something runs, at a glance.
 *  @param {string} [iso] */
function formatWhen(iso) {
    const when = whenParts(iso);
    return when ? `${when.day} ${when.time}` : '—';
}

/** 75 -> "1 min 15 s".
 *  @param {number} seconds */
function formatDuration(seconds) {
    return seconds >= 60
        ? i18n('common.minutesSeconds', { m: Math.floor(seconds / 60), s: seconds % 60 })
        : i18n('common.seconds', { s: seconds });
}

/** "14:30" today, "03/12 14:30" otherwise: the time under a chat message.
 *  @param {string} [iso] */
function formatClock(iso) {
    let date = iso ? new Date(iso) : new Date();
    if (isNaN(date.getTime())) date = new Date();
    const locale = I18n.getDateLocale();
    const time = date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' });
    if (date.toDateString() === new Date().toDateString()) return time;
    return `${date.toLocaleDateString(locale, { day: '2-digit', month: '2-digit' })} ${time}`;
}
