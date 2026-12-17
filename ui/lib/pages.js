/* Preact + htm for the pages, and the registry that maps a URL to its file.
 *
 * A page is one file under pages/ and answers the URL with the same path:
 * pages/settings.js is #/settings, pages/tools/mcp.js is #/tools/mcp. The
 * route is read from the file's own location, so the two cannot drift apart.
 * Whatever follows the route in the URL reaches the component as `args`, and
 * a query after "?" as `query` (#/tasks/edit?agent=coder).
 */
const { html, render, useState, useEffect, useLayoutEffect, useRef } = htmPreact;

const Pages = {
    routes: {},
    // True while a form holds unsaved changes (components/form-page.js).
    unsaved: false,

    /** Register a component under the path of the file that calls this. */
    define(component) {
        const file = new URL(document.currentScript.src).pathname;
        this.routes[file.replace(/^.*\/pages\//, '').replace(/\.js$/, '')] = component;
    },

    /** Show the page for a hash path, split on "/": the home when no file
     *  answers it, so every URL lands on a page. */
    show(container, parts, query) {
        let n = parts.length;
        while (n > 0 && !this.routes[parts.slice(0, n).join('/')]) n--;
        const component = this.routes[parts.slice(0, n).join('/')] || this.routes.home;
        render(html`<${component} args=${parts.slice(n)} query=${query} />`, container);
    },
};

/** GET `path` when the component mounts; an empty path asks nothing. Returns
 *  [data, reload, error]: data is undefined while loading (or not asked) and
 *  null when the request failed. */
function useApi(path) {
    const [result, setResult] = useState({});
    const load = () => App.api('GET', path).then(
        data => setResult({ data }),
        error => setResult({ data: null, error }));
    useEffect(() => { if (path) load(); }, [path]);
    return [result.data, load, result.error];
}

/** Call `fn` every `ms` while `ms` is not 0. */
function useInterval(fn, ms) {
    const latest = useRef(fn);
    latest.current = fn;
    useEffect(() => {
        if (!ms) return;
        const timer = setInterval(() => latest.current(), ms);
        return () => clearInterval(timer);
    }, [ms]);
}
