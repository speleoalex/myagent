/* What the system share sheet handed the app.
 *
 * The manifest declares MyAgent as a share target (ui/manifest.webmanifest),
 * so a file or a link shared from another app on the phone opens the
 * installed app on #/chat?share=<id>. The files themselves cannot ride on a
 * URL: sw.js answers the share with that redirect and parks them in a cache
 * of its own first (SHARE_CACHE there, CACHE here). This reads them back.
 *
 * Read once: the entries are deleted as soon as they are in the page, and the
 * chat clears the id from the address before asking, so a reload cannot
 * attach the same share twice.
 */

/**
 * @typedef {object} Share
 * @property {string} title  Who shared it. Usually empty.
 * @property {string} text   What was typed along with it, or the selected text.
 * @property {string} url    The page, when a link was shared.
 * @property {File[]} files  Empty for a text or link share.
 */

const ShareTarget = {
    /** Where sw.js parks shares. Same string as SHARE_CACHE there. */
    CACHE: 'myagent-share',

    /** The share parked under `id`, or null when there is none (already
     *  taken, or the worker was reinstalled since).
     *  @param {string} id
     *  @returns {Promise<Share | null>} */
    async take(id) {
        // The id comes from the address bar: only the shape sw.js writes
        // (a UUID without dashes) is looked up.
        if (!window.caches || !/^[0-9a-f]{32}$/.test(id)) return null;
        const cache = await caches.open(this.CACHE);
        // Same base sw.js used: the directory the UI is served from, which is
        // the worker's scope. The hash is not part of it.
        const base = new URL(`.share/${id}/`, location.href).href;
        const stored = await cache.match(base + 'meta');
        if (!stored) return null;
        const meta = await stored.json().catch(() => null);
        const files = await Promise.all(((meta && meta.files) || []).map(async (file, i) => {
            const response = await cache.match(base + i);
            if (!response) return null;
            const blob = await response.blob();
            return new File([blob], file.name || `shared-${i}`, { type: file.type || blob.type });
        }));
        for (const key of await cache.keys()) {
            if (key.url.startsWith(base)) await cache.delete(key);
        }
        return {
            title: (meta && meta.title) || '',
            text: (meta && meta.text) || '',
            url: (meta && meta.url) || '',
            files: /** @type {File[]} */ (files.filter(Boolean)),
        };
    },
};
