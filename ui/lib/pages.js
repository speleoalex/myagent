/* Preact + htm for the pages, and the registry that maps a URL to its file.
 *
 * A page is one file under pages/ and answers the URL with the same path:
 * pages/settings.js is #/settings, pages/tools/mcp.js is #/tools/mcp. The
 * route is read from the file's own location, so the two cannot drift apart.
 * Whatever follows the route in the URL reaches the component as `args`, and
 * a query after "?" as `query` (#/tasks/edit?agent=coder).
 */
const { html, render, useState, useEffect, useLayoutEffect, useRef } = htmPreact;

/** A phone or a tablet: Enter is a new line there, and a focus raises the
 *  keyboard.
 *  @returns {boolean} */
const isTouch = () => window.matchMedia('(pointer: coarse)').matches;

const Pages = {
    routes: {},
    // True while a form holds unsaved changes (components/form-page.js), or
    // the address its views live under (FormPage `home`).
    /** @type {boolean | string} */
    unsaved: false,

    /** Register a component under the path of the file that calls this.
     *  @param {(props: { args: string[], query: Record<string, string> }) => Child} component */
    define(component) {
        const file = new URL(/** @type {HTMLScriptElement} */ (document.currentScript).src).pathname;
        this.routes[file.replace(/^.*\/pages\//, '').replace(/\.js$/, '')] = component;
    },

    /** Show the page for a hash path, split on "/": the home when no file
     *  answers it, so every URL lands on a page.
     *  @param {Element} container
     *  @param {string[]} parts
     *  @param {Record<string, string>} query */
    show(container, parts, query) {
        let n = parts.length;
        while (n > 0 && !this.routes[parts.slice(0, n).join('/')]) n--;
        const component = this.routes[parts.slice(0, n).join('/')] || this.routes.home;
        render(html`<${component} args=${parts.slice(n)} query=${query} />`, container);
    },
};

/** Hand `blob` to the browser as a download called `name`.
 *  @param {Blob} blob
 *  @param {string} name */
function saveFile(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = Object.assign(document.createElement('a'), { href: url, download: name });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** GET `path` when the component mounts; an empty path asks nothing. Returns
 *  [data, reload, error]: data is undefined while loading (or not asked) and
 *  null when the request failed.
 *  @param {string} path
 *  @returns {[data: any, reload: () => Promise<void>, error: Error | undefined]} */
function useApi(path) {
    const [result, setResult] = useState(/** @type {{ data?: any, error?: Error }} */ ({}));
    const load = () => App.api('GET', path).then(
        data => setResult({ data }),
        error => setResult({ data: null, error }));
    useEffect(() => { if (path) load(); }, [path]);
    return [result.data, load, result.error];
}

/** A call to the server with what every page wants around it: the toast of
 *  what was done (`done`, an i18n key), or the failure's message, and then
 *  `reload` (a list that follows the change) and `after` either way.
 *  @param {() => Promise<any>} call
 *  @param {{ done?: string, reload?: () => void, after?: () => void }} [options]
 *  @returns {Promise<any>} the answer, or undefined when it failed */
async function runApi(call, { done, reload, after } = {}) {
    try {
        const answer = await call();
        if (done) App.toast(i18n(done));
        if (after) after();
        return answer;
    } catch (error) {
        App.toast(error.message, 'danger');
    } finally {
        if (reload) reload();
    }
}

/** Load what a form edits when it opens, and again after a save that stays
 *  on the page (`version`): `load` answers the data (the empty one when new),
 *  `open` fills the form; a failure toasts `notFound` (an i18n key; without
 *  it, the server's message) and goes back to `back`. `enabled` holds it
 *  until what `load` needs is there; `deps` are the other values `load` reads
 *  (a preset id from the address).
 *  @param {{ id?: string, version?: unknown, enabled?: boolean, deps?: unknown[],
 *            load: () => Promise<any> | any, open: (data: any) => void, back: string,
 *            notFound?: string }} options */
function useLoadedForm({ id, version, enabled = true, deps = [], load, open, back, notFound }) {
    useEffect(() => {
        if (!enabled) return;
        Promise.resolve(load()).then(open, error => {
            App.toast(notFound ? i18n(notFound) : error.message, 'danger');
            location.hash = back;
        });
    }, [enabled, id, version, ...deps]);
}

/** The question first, then the call: the shape of every delete and every
 *  uninstall. `danger` is on unless told otherwise, because that is the rule
 *  it was born from.
 *  @param {{ text: string, action?: string, danger?: boolean, call: () => Promise<any>,
 *            done?: string, reload?: () => void, after?: () => void }} options
 *  @returns {Promise<boolean>} false when the question was turned down */
async function confirmThen({ text, action, danger, call, done, reload, after }) {
    if (!await confirmDialog({ text, action: action || i18n('common.delete'), danger: danger !== false })) return false;
    await runApi(call, { done, reload, after });
    return true;
}

/** Call `fn` every `ms` while `ms` is not 0.
 *  @param {() => void} fn
 *  @param {number} ms */
function useInterval(fn, ms) {
    const latest = useRef(fn);
    latest.current = fn;
    useEffect(() => {
        if (!ms) return;
        const timer = setInterval(() => latest.current(), ms);
        return () => clearInterval(timer);
    }, [ms]);
}

/** After a restart in place, reload the page once the new server answers.
 *  The pid survives a restart, so the marker of the new server is boot_id.
 *  `timer` is the caller's ref, cleared when its component goes away.
 *  @param {string} boot
 *  @param {{ current: any }} timer
 *  @param {() => void} onTimeout */
function reloadAfterRestart(boot, timer, onTimeout) {
    const started = Date.now();
    const tick = async () => {
        let info = null;
        try { info = await App.api('GET', '/system/info'); } catch (failure) { /* restarting */ }
        if (info && info.boot_id !== boot) return location.reload();
        if (Date.now() - started > 2 * 60 * 1000) return onTimeout();
        timer.current = setTimeout(tick, 1500);
    };
    timer.current = setTimeout(tick, 1500);
}
