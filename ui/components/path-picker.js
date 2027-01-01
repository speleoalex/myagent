'use strict';
/* Choosing a file or a folder of the SERVER's disk (GET /browse). The
 * browser's own picker cannot do it: it shows the client's disk and never
 * returns a path. */

/** What may be chosen; the same words a skill's `myagent/argument-path` uses.
 *  @typedef {'folder' | 'file' | 'any'} PathKind */

const LAST_PATH_KEY = 'myagent_last_path';

/** @param {{ start: string, kind: PathKind, onPick: (path: string | null) => void }} props */
function PathPicker({ start, kind, onPick }) {
    const [path, setPath] = useState(start);
    const [hidden, setHidden] = useState(false);
    const [listing, , failed] = useApi(listingUrl(path, hidden));
    const { roots } = useFileRoots();
    const scroller = useRef(/** @type {HTMLElement | null} */ (null));
    // A folder that is not there (any more, or yet): the workspace.
    useEffect(() => { if (failed && path) setPath(''); }, [failed]);
    useEffect(() => { if (scroller.current) scroller.current.scrollTop = 0; }, [listing?.path]);

    // The rows link to the Files page: here a click opens the folder in the
    // window, or takes the file. With Ctrl it is still a link.
    const follow = event => {
        const link = event.target.closest('a[href]');
        if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        const query = new URLSearchParams(link.getAttribute('href').split('?')[1]);
        if (query.has('file')) onPick(childPath(query.get('path'), query.get('file')));
        else setPath(query.get('path'));
    };
    return html`<${Dialog} id="path-picker" icon="bi-folder2-open" title=${i18n('pathPicker.title_' + kind)} onClose=${() => onPick(null)}>
        <div onClick=${follow}>
            <${PathBar} listing=${listing} roots=${roots} hidden=${hidden} />
            <div class="path-picker-list" ref=${scroller}>
                ${failed && !path ? html`<p class="text-danger">${failed.message}</p>`
                    : !listing ? html`<${Spinner} />`
                    : html`<${FileRows} listing=${listing} hidden=${hidden} foldersOnly=${kind === 'folder'} />`}
            </div>
        </div>
        <div class="d-flex flex-wrap justify-content-end gap-2 mt-3">
            <button type="button" class=${'btn me-auto ' + (hidden ? 'btn-secondary' : 'btn-outline-secondary')} aria-pressed=${hidden}
                    title=${i18n('files.hidden')} aria-label=${i18n('files.hidden')} onClick=${() => setHidden(!hidden)}>
                <i class=${'bi ' + (hidden ? 'bi-eye-slash' : 'bi-eye')}></i></button>
            <button type="button" class="btn btn-outline-secondary" onClick=${() => onPick(null)}>${i18n('common.cancel')}</button>
            ${kind !== 'file' && html`<button type="button" class="btn btn-primary" disabled=${!listing}
                onClick=${() => onPick(listing.path)}>${i18n('pathPicker.choose')}</button>`}
        </div>
    <//>`;
}

/** Ask for a path on the server. A click opens a folder and takes a file;
 *  the button takes the folder on screen. Resolves to the absolute path, or
 *  null when cancelled. `start` empty = the workspace.
 *  @param {{ start?: string, kind?: PathKind }} [options]
 *  @returns {Promise<string | null>} */
function pickPath({ start = '', kind = 'folder' } = {}) {
    return new Promise(resolve => {
        const host = document.createElement('div');
        document.body.append(host);
        const onPick = path => {
            render(null, host);
            host.remove();
            resolve(path);
        };
        render(html`<${PathPicker} start=${start} kind=${kind} onPick=${onPick} />`, host);
    });
}

/** A path as written in a message or after a skill's `/id`: quoted when the
 *  server would split it (shlex, in server/app/skills.py).
 *  @param {string} path */
const quotedPath = path => (/[\s"'\\]/.test(path) ? '"' + path.replace(/["\\]/g, '\\$&') + '"' : path);

/** Ask for a path to write in a message, quotedPath() of it; null when
 *  cancelled. Opens beside the last one chosen here.
 *  @param {PathKind} kind
 *  @returns {Promise<string | null>} */
async function pickPathText(kind) {
    const path = await pickPath({ start: localStorage.getItem(LAST_PATH_KEY) || '', kind });
    if (path === null) return null;
    localStorage.setItem(LAST_PATH_KEY, path.replace(/\/[^/]*$/, '') || '/');
    return quotedPath(path);
}
