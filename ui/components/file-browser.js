'use strict';
/* Moving around the server's folders (GET /browse): the shortcuts, where you
 * are, and what is there. Shared by the Files page and the path picker.
 * Everything is a link to the Files page; the picker takes the click instead
 * (components/path-picker.js). */

/** An entry and the answer of GET /browse, and a shortcut (`dav`: its name in
 *  the WebDAV mount, null when it is not in it).
 *  @typedef {{ name: string, dir: boolean, size: number, mtime: number, link: boolean }} FileEntry
 *  @typedef {{ path: string, parent: string | null, home: string, entries: FileEntry[], readable: boolean }} FileListing
 *  @typedef {{ path: string, label: string, icon: string, dav: string | null }} FileRoot */

const FILE_KINDS = {
    image: /\.(png|jpe?g|gif|webp|svg|bmp|avif|heic|heif|ico)$/i,
    text: /\.(txt|md|markdown|rst|log|json|jsonl|xml|html?|css|js|mjs|cjs|jsx|ts|tsx|py|sh|bash|zsh|bat|ps1|c|h|cpp|hpp|cs|java|kt|go|rs|rb|php|lua|pl|r|sql|yml|yaml|toml|ini|conf|cfg|env|csv|tsv|tex|patch|diff|srt|vtt)$/i,
    audio: /\.(mp3|ogg|oga|wav|flac|m4a|aac|opus)$/i,
    video: /\.(mp4|webm|ogv|mkv|mov|avi|m4v)$/i,
};

/** The request that lists `path` ('' = the workspace).
 *  @param {string} path
 *  @param {boolean} hidden */
function listingUrl(path, hidden) {
    const params = new URLSearchParams();
    if (path) params.set('path', path);
    if (hidden) params.set('hidden', '1');
    const query = params.toString();
    return '/browse' + (query ? '?' + query : '');
}

/** The URL of a folder, or of a file in it, with the hidden toggle as it is. */
function filesLink(path, file, hidden) {
    const params = new URLSearchParams();
    if (path) params.set('path', path);
    if (file) params.set('file', file);
    if (hidden) params.set('hidden', '1');
    const query = params.toString();
    return '#/files' + (query ? '?' + query : '');
}

/** `name` under `path`, with exactly one separator. */
function childPath(path, name) {
    return String(path || '/').replace(/\/+$/, '') + '/' + name;
}

/** The icon a row carries: what a person reads from the name. */
function fileIcon(entry) {
    if (entry.dir) return entry.link ? 'bi-folder-symlink' : 'bi-folder2';
    const name = entry.name;
    if (FILE_KINDS.image.test(name)) return 'bi-file-earmark-image';
    if (FILE_KINDS.audio.test(name) || FILE_KINDS.video.test(name)) return 'bi-file-earmark-play';
    if (/\.pdf$/i.test(name)) return 'bi-file-earmark-pdf';
    if (/\.(zip|tar|gz|tgz|bz2|xz|7z|rar)$/i.test(name)) return 'bi-file-earmark-zip';
    if (/\.(html?|js|mjs|cjs|ts|tsx|jsx|py|sh|css|c|cpp|h|go|rs|java|php|rb|lua|sql|yml|yaml|json)$/i.test(name)) return 'bi-file-earmark-code';
    if (FILE_KINDS.text.test(name)) return 'bi-file-earmark-text';
    return 'bi-file-earmark';
}

/** A path segment as a crumb shows it: a mount's `dev-disk-by-uuid-<uuid>` or
 *  a hash keeps its two ends and loses the middle, because the end is what
 *  tells two of them apart. The whole name stays in the crumb's title. */
function crumbLabel(name) {
    return name.length > 26 ? name.slice(0, 11) + '…' + name.slice(-11) : name;
}

/** "2026-01-02" in the UI's locale, from a Unix time in seconds. */
function fileDate(mtime) {
    const date = new Date((mtime || 0) * 1000);
    if (isNaN(date.getTime())) return '';
    return date.toLocaleDateString(I18n.getDateLocale(),
        { day: 'numeric', month: 'short', year: 'numeric' });
}

/** The shortcuts, with what they are made from.
 *  @returns {{ roots: FileRoot[], info: any, reloadInfo: () => Promise<void> }} */
function useFileRoots() {
    const [info, reloadInfo] = useApi('/system/info');
    const [agents] = useApi('/agents');
    // The shortcuts: the shared workspace, every agent's own folder, the
    // home and the root. The same list tells Share which folders WebDAV
    // covers (root.dav), so the two cannot drift apart.
    /** @type {FileRoot[]} */
    const roots = [];
    if (info) {
        roots.push({ path: info.workspace_dir, label: i18n('files.workspace'), icon: 'bi-folder2-open', dav: 'workspace' });
        // MyAgent's own home: config, sessions, logs. Browsable here, but
        // deliberately NOT a WebDAV root — config/ holds the API key.
        roots.push({ path: info.home_dir, label: i18n('files.myagent'), icon: 'bi-robot', dav: null });
    }
    for (const agent of agents || []) {
        const folder = agent.folder?.path;
        if (folder) roots.push({ path: folder, label: App.agentName(agent), icon: 'bi-person', dav: `agent/${agent.id}` });
    }
    if (info) roots.push({ path: info.os_home, label: i18n('files.home'), icon: 'bi-house-door', dav: 'home' });
    roots.push({ path: '/', label: i18n('files.root'), icon: 'bi-hdd', dav: null });
    return { roots, info, reloadInfo };
}

/** The shortcuts and the path of the folder on screen.
 *  @param {{ listing?: FileListing | null, roots: FileRoot[], hidden: boolean }} props */
function PathBar({ listing, roots, hidden }) {
    const crumbsEl = useRef(/** @type {HTMLElement | null} */ (null));
    const rootsEl = useRef(/** @type {HTMLElement | null} */ (null));
    const current = listing?.path || '';
    const inside = (root, folder) => folder === root
        || folder.startsWith(String(root).replace(/\/+$/, '') + '/');
    // One lit pill even when folders nest (an agent's folder is often inside
    // the MyAgent home): the most specific one is the one you are in.
    const activeRoot = roots.filter(root => inside(root.path, current))
        .sort((a, b) => b.path.length - a.path.length)[0]?.path;

    const crumbs = [];
    let walked = '';
    for (const part of current.split('/').filter(Boolean)) {
        walked += '/' + part;
        crumbs.push({ name: part, path: walked });
    }

    // The crumbs are one line that scrolls: what has to be on screen is where
    // you are, at the end. With the beginning out of view the first crumb is
    // cut mid-word, so the strip fades there instead of looking broken.
    const [crumbsCut, setCrumbsCut] = useState(false);
    useEffect(() => {
        const strip = crumbsEl.current;
        if (!strip) return;
        let live = true;
        const follow = () => setCrumbsCut(strip.scrollLeft > 1);
        const toEnd = () => {
            if (!live) return;
            strip.scrollLeft = strip.scrollWidth;
            follow();
        };
        // The face lands after the first layout and the crumbs are wider then:
        // a strip scrolled before that stops short of the folder you are in.
        // `ready` alone is not enough — it resolves at once when no font has
        // been asked for yet, and the first crumb asks only at that layout.
        toEnd();
        const fonts = document.fonts;
        fonts?.addEventListener('loadingdone', toEnd);
        fonts?.ready.then(toEnd).catch(() => {});
        strip.addEventListener('scroll', follow, { passive: true });
        return () => {
            live = false;
            fonts?.removeEventListener('loadingdone', toEnd);
            strip.removeEventListener('scroll', follow);
        };
    }, [current]);

    // The lit shortcut is the folder you are in: where the strip is narrower
    // than its pills, that is the one it has to show.
    useEffect(() => {
        const strip = rootsEl.current;
        const lit = strip?.querySelector('.btn-secondary');
        if (!strip || !lit) return;
        const edge = strip.getBoundingClientRect();
        const pill = lit.getBoundingClientRect();
        if (pill.left < edge.left) strip.scrollLeft -= edge.left - pill.left + 8;
        else if (pill.right > edge.right) strip.scrollLeft += pill.right - edge.right + 8;
    }, [activeRoot]);

    return html`
        <div class="files-roots d-flex gap-2 mb-3" ref=${rootsEl}>
            ${roots.map(root => html`<a key=${root.label + root.path}
                class=${'btn btn-sm ' + (listing && root.path === activeRoot ? 'btn-secondary' : 'btn-outline-secondary')}
                href=${filesLink(root.path, '', hidden)}>
                <i class=${'bi ' + root.icon}></i> ${root.label}</a>`)}
        </div>

        <div class="d-flex align-items-center gap-2 mb-3">
            ${listing?.parent && html`<a class="btn btn-outline-secondary flex-shrink-0" href=${filesLink(listing.parent, '', hidden)}
                title=${i18n('files.up')} aria-label=${i18n('files.up')}><i class="bi bi-arrow-up"></i></a>`}
            <nav class=${'files-path flex-grow-1' + (crumbsCut ? ' is-cut' : '')} aria-label=${i18n('files.path')}>
                <ol class="breadcrumb mb-0" ref=${crumbsEl}>
                    <li class="breadcrumb-item"><a href=${filesLink('/', '', hidden)}
                        aria-label=${i18n('files.root')} title=${i18n('files.root')}>
                        <i class="bi bi-hdd"></i></a></li>
                    ${crumbs.map((crumb, index) => html`<li key=${crumb.path}
                        class=${'breadcrumb-item' + (index === crumbs.length - 1 ? ' active' : '')}>
                        ${index === crumbs.length - 1
                            ? html`<span title=${crumb.name}>${crumbLabel(crumb.name)}</span>`
                            : html`<a href=${filesLink(crumb.path, '', hidden)}
                                title=${crumb.name}>${crumbLabel(crumb.name)}</a>`}</li>`)}
                </ol>
            </nav>
        </div>`;
}

/** What the folder holds, with a filter when it is long.
 *  @param {{ listing: FileListing, hidden: boolean, foldersOnly?: boolean }} props */
function FileRows({ listing, hidden, foldersOnly }) {
    const [term, setTerm] = useState('');
    // A filter belongs to the folder it was typed in, not to the next one.
    useEffect(() => setTerm(''), [listing.path]);
    const entries = foldersOnly ? listing.entries.filter(entry => entry.dir) : listing.entries;
    const visible = entries.filter(item => !term || matchesFilter(item.name, term));
    return html`
        ${!listing.readable && html`<p class="text-warning-emphasis">
            <i class="bi bi-lock"></i> ${i18n('files.unreadable')}</p>`}
        ${(entries.length > 8 || term) && html`<div class="mb-2">
            <${SearchBox} value=${term} onInput=${setTerm} /></div>`}
        ${listing.readable && !visible.length && html`<p class="text-secondary">
            ${i18n(entries.length ? 'common.noMatch' : foldersOnly ? 'pathPicker.noFolders' : 'files.empty')}</p>`}
        ${visible.length > 0 && html`<div class="list-rows mb-4">
            ${visible.map(item => html`<${ListRowView} key=${item.name} row=${{
                key: item.name, menu: false,
                href: item.dir ? filesLink(childPath(listing.path, item.name), '', hidden)
                    : filesLink(listing.path, item.name, hidden),
                lead: html`<i class=${'bi ' + fileIcon(item) + ' fs-5'}></i>`,
                title: item.name,
                detail: html`${item.dir ? i18n('files.folder') : formatBytes(item.size)} · ${fileDate(item.mtime)}`,
            }} />`)}
        </div>`}`;
}
