/* MyAgent service worker — caches the static app shell so an installed UI
 * opens without the network.
 *
 * Three rules, each load-bearing:
 *
 * 1. NOTHING under /api/ is ever cached or served from cache. The shell is
 *    static and versioned; API answers are live state, and a stale agent list
 *    or a replayed chat turn is worse than an error. Requests to a REMOTE
 *    server (Settings → "MyAgent server") are cross-origin and skipped here
 *    too, so that case needs no extra rule.
 *
 * 2. index.html is fetched network-first. Every asset in it carries a ?v=N
 *    cache buster, so the HTML is the ONLY unversioned file — serve it from
 *    cache first and a UI upgrade would never be seen. Offline, the cached
 *    copy answers.
 *
 * 3. The precache list is DERIVED from index.html, not written out here.
 *    Duplicating the ?v=N stamps in two files means one of them rots; parsing
 *    the markup keeps index.html the single source of truth. A missed asset
 *    degrades to runtime caching, so the parse failing is not fatal.
 *    What index.html deliberately does NOT list — the four dictionaries other
 *    than English, and KaTeX — is not precached either: it is fetched the
 *    first time it is used (the dictionary of the chosen language, KaTeX when
 *    the chat opens) and cached at runtime from then on. So an install that
 *    never opened its Settings in another language still works offline, in
 *    the language it was used in; what never loaded is what is not there.
 */

// Bump at every release, even when only ?v= stamps moved: a changed sw.js is
// what makes the browser install a new worker, and that installation is the
// only signal the page has to tell the user a new version is in (js/pwa.js).
const CACHE = 'myagent-shell-v203';

// Shares from the system share sheet wait here, in a cache of their own: the
// shell cache is versioned and thrown away at every release, a share may be
// parked while the app is upgrading.
const SHARE_CACHE = 'myagent-share';

// Referenced from CSS or the manifest rather than the markup, so the parser
// above cannot see them.
const EXTRA_ASSETS = [
    './',
    'manifest.webmanifest',
    'icons/icon-192.png',
    'icons/icon-512.png',
    'icons/icon-maskable-512.png',
    'icons/apple-touch-icon.png',
    'img/avatar.svg',
    'vendor/bootstrap-icons/fonts/bootstrap-icons.woff2',
    'vendor/fonts/atkinson-hyperlegible-next/atkinson-hyperlegible-next-latin-wght-normal.woff2',
    'vendor/fonts/atkinson-hyperlegible-next/atkinson-hyperlegible-next-latin-wght-italic.woff2',
    'vendor/fonts/atkinson-hyperlegible-mono/atkinson-hyperlegible-mono-latin-wght-normal.woff2',
    'vendor/fonts/source-sans-3/source-sans-3-latin-wght-normal.woff2',
    'vendor/fonts/source-sans-3/source-sans-3-latin-wght-italic.woff2',
];

/** Absolute URLs of every shell asset, given index.html's markup. */
function shellUrls(html) {
    const base = self.registration.scope;
    const urls = new Set(EXTRA_ASSETS.map(u => new URL(u, base).href));
    for (const m of html.matchAll(/\b(?:src|href)="([^"]+)"/g)) {
        const raw = m[1];
        // Route links, the inline SVG favicon, CDNs: not our static files.
        if (/^(#|data:|blob:|mailto:|https?:|\/\/)/.test(raw)) continue;
        const url = new URL(raw, base);
        if (url.origin === self.location.origin && url.href.startsWith(base)) {
            urls.add(url.href);
        }
    }
    return urls;
}

/** Cache what is missing and drop superseded ?v= copies of the same files. */
async function syncShell(html) {
    const wanted = shellUrls(html);
    const cache = await caches.open(CACHE);
    const have = new Set((await cache.keys()).map(r => r.url));
    await Promise.all([...wanted]
        .filter(u => !have.has(u))
        // One at a time, not addAll(): that is atomic, so a single 404 (an
        // asset removed from the markup we still list) would cache nothing.
        .map(u => cache.add(u).catch(() => {})));
    // Prune only entries carrying a cache buster: those are the ones that
    // accumulate on every upgrade, and the query makes them unambiguous.
    await Promise.all([...have]
        .filter(u => u.includes('?v=') && !wanted.has(u))
        .map(u => cache.delete(u)));
}

self.addEventListener('install', event => {
    event.waitUntil((async () => {
        try {
            const res = await fetch(new URL('index.html', self.registration.scope),
                                    { cache: 'reload' });
            if (res.ok) await syncShell(await res.text());
        } catch (e) {
            // Installed offline, or the server is down: the shell fills in on
            // the next successful navigation.
        }
        await self.skipWaiting();
    })());
});

self.addEventListener('activate', event => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names.filter(n => n !== CACHE && n !== SHARE_CACHE)
            .map(n => caches.delete(n)));
        await self.clients.claim();
    })());
});

/* ---- Share target ---------------------------------------------------------
 * The manifest's `share_target` puts the app in Android's share sheet (and in
 * any browser that implements it). A shared file arrives as a POST of a
 * multipart form to `./share`, and a worker cannot hand a response body to a
 * page: so the files are parked in their own cache under a random id, and the
 * share is answered with a redirect to the chat, which reads them back and
 * attaches them to the box (lib/share-target.js).
 *
 * One share at a time: the sheet is a single user action, so anything still
 * parked when the next one arrives is a share nobody opened (the page deletes
 * its own once the files are attached).
 */
const SHARE_PATH = new URL('share', self.registration.scope).pathname;

/** Park the share `request` carries; the URL the browser should open next. */
async function parkShare(request) {
    const form = await request.formData();
    const files = form.getAll('files').filter(entry => entry instanceof File);
    const cache = await caches.open(SHARE_CACHE);
    for (const key of await cache.keys()) await cache.delete(key);
    const id = crypto.randomUUID().replace(/-/g, '');
    const base = new URL(`.share/${id}/`, self.registration.scope).href;
    const meta = {
        title: form.get('title') || '',
        text: form.get('text') || '',
        url: form.get('url') || '',
        files: files.map(file => ({ name: file.name, type: file.type, size: file.size })),
    };
    await cache.put(base + 'meta', new Response(JSON.stringify(meta),
        { headers: { 'Content-Type': 'application/json' } }));
    await Promise.all(files.map((file, i) => cache.put(base + i, new Response(file))));
    return new URL(`./#/chat?share=${id}`, self.registration.scope).href;
}

/** Not-cacheable: the live API, FastAPI's own endpoints, and /apps/ — the
 * prefix reserved for the web apps agents publish from public_html
 * (docs/WEB-PUBLISHING.md), which an agent rewrites at any time and which
 * cache-first would otherwise freeze forever in the admin's browser. Matched
 * after the worker's scope, so a UI proxied under a path (/myagent/api/...) is
 * recognized as well as one at the host root. */
const SCOPE_PATH = new URL(self.registration.scope).pathname;
function isApi(url) {
    const rel = url.pathname.startsWith(SCOPE_PATH)
        ? url.pathname.slice(SCOPE_PATH.length)
        : url.pathname.slice(1);
    return /^(api|apps|docs|redoc|openapi\.json)(\/|$)/.test(rel);
}

self.addEventListener('fetch', event => {
    const req = event.request;
    // The share sheet's POST, before the GET-only rules below: what it carries
    // never reaches the server, it is parked for the page to pick up.
    if (req.method === 'POST' && new URL(req.url).pathname === SHARE_PATH) {
        event.respondWith((async () => {
            let next;
            try {
                next = await parkShare(req);
            } catch (error) {
                // An unreadable body must not leave the user on an error page:
                // the chat opens, with nothing attached. The console keeps why.
                console.warn('share target:', error);
                next = new URL('./#/chat', self.registration.scope).href;
            }
            return Response.redirect(next, 303);
        })());
        return;
    }
    if (req.method !== 'GET') return;
    const url = new URL(req.url);
    if (url.origin !== self.location.origin || isApi(url)) return;

    if (req.mode === 'navigate') {
        event.respondWith((async () => {
            try {
                const res = await fetch(req);
                if (res.ok) {
                    // The response we just got IS index.html: re-derive the
                    // shell from it instead of fetching the page twice.
                    event.waitUntil(res.clone().text().then(syncShell).catch(() => {}));
                    (await caches.open(CACHE)).put(req, res.clone());
                }
                return res;
            } catch (e) {
                const cache = await caches.open(CACHE);
                return (await cache.match(req)) ||
                       (await cache.match(new URL('index.html', self.registration.scope))) ||
                       (await cache.match(self.registration.scope)) ||
                       Response.error();
            }
        })());
        return;
    }

    event.respondWith((async () => {
        const cached = await caches.match(req);
        if (cached) return cached;
        const res = await fetch(req);
        if (res.ok && res.type === 'basic') {
            (await caches.open(CACHE)).put(req, res.clone());
        }
        return res;
    })());
});
