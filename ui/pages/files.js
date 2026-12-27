/* #/files — the server's filesystem, read-only: folders and files, a
 * preview, and the way to mount these folders from another computer.
 *
 * Whatever is on screen lives in the URL (#/files?path=/abs&file=name), so
 * back and forward work, a file can be linked, and a folder opens directly.
 * The page reads GET /browse and GET /browse/raw (app/routers/browser.py);
 * the folder picker in Settings reads the same listing. */
'use strict';
{
const IMAGE = /\.(png|jpe?g|gif|webp|svg|bmp|avif|heic|heif|ico)$/i;
const TEXT = /\.(txt|md|markdown|rst|log|json|jsonl|xml|html?|css|js|mjs|cjs|jsx|ts|tsx|py|sh|bash|zsh|bat|ps1|c|h|cpp|hpp|cs|java|kt|go|rs|rb|php|lua|pl|r|sql|yml|yaml|toml|ini|conf|cfg|env|csv|tsv|tex|patch|diff|srt|vtt)$/i;
const AUDIO = /\.(mp3|ogg|oga|wav|flac|m4a|aac|opus)$/i;
const VIDEO = /\.(mp4|webm|ogv|mkv|mov|avi|m4v)$/i;
// Beyond this a text file is not read into the page: the download is the way.
const TEXT_PREVIEW_MAX = 256 * 1024;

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
    if (IMAGE.test(name)) return 'bi-file-earmark-image';
    if (AUDIO.test(name) || VIDEO.test(name)) return 'bi-file-earmark-play';
    if (/\.pdf$/i.test(name)) return 'bi-file-earmark-pdf';
    if (/\.(zip|tar|gz|tgz|bz2|xz|7z|rar)$/i.test(name)) return 'bi-file-earmark-zip';
    if (/\.(html?|js|mjs|cjs|ts|tsx|jsx|py|sh|css|c|cpp|h|go|rs|java|php|rb|lua|sql|yml|yaml|json)$/i.test(name)) return 'bi-file-earmark-code';
    if (TEXT.test(name)) return 'bi-file-earmark-text';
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

/** A command or a config snippet with the button that copies it whole. */
function CopyBlock({ text }) {
    const copy = async () => {
        const done = await copyText(text);
        App.toast(i18n(done ? 'common.copied' : 'common.copyManual'),
                  done ? 'success' : 'warning');
    };
    return html`<div class="position-relative mb-2">
        <pre class="files-code mb-0">${text}</pre>
        <button type="button" class="btn btn-sm btn-outline-secondary position-absolute top-0 end-0"
                title=${i18n('common.copy')} aria-label=${i18n('common.copy')} onClick=${copy}>
            <i class="bi bi-clipboard"></i></button>
    </div>`;
}

/** A text file's content, fetched with the key in a header (never in the
 *  URL). Above the cap it says so instead of loading it. */
function TextPreview({ path, size }) {
    const [state, setState] = useState(/** @type {{ text?: string, error?: string }} */ ({}));
    useEffect(() => {
        setState({});
        if (size > TEXT_PREVIEW_MAX) {
            setState({ error: i18n('files.tooLarge') });
            return;
        }
        let live = true;
        fetch(App.apiUrl('/browse/raw?path=' + encodeURIComponent(path)),
              { headers: App.authHeaders() })
            .then(response => response.ok ? response.text()
                : Promise.reject(new Error(`HTTP ${response.status}`)))
            .then(text => { if (live) setState({ text }); })
            .catch(error => { if (live) setState({ error: error.message }); });
        return () => { live = false; };
    }, [path, size]);
    if (state.error) return html`<p class="text-secondary">${state.error}</p>`;
    if (state.text === undefined) return html`<${Spinner} />`;
    return html`<pre class="files-text">${state.text}</pre>`;
}

/** What the preview panel shows for one file, by its name. */
function FilePreview({ path, entry }) {
    const name = entry.name;
    const url = App.mediaUrl('/browse/raw', { path });
    if (IMAGE.test(name)) {
        return html`<img class="files-preview-image" src=${url} alt=${name} />`;
    }
    if (/\.pdf$/i.test(name)) {
        return html`<iframe class="files-preview-frame" src=${url} title=${name}></iframe>`;
    }
    if (AUDIO.test(name)) return html`<audio controls src=${url} class="w-100"></audio>`;
    if (VIDEO.test(name)) return html`<video controls src=${url} class="w-100"></video>`;
    if (/\.html?$/i.test(name)) {
        const viewer = `viewer.html?path=${encodeURIComponent(path)}`
            + `&title=${encodeURIComponent(name)}&source=browse`;
        return html`<p class="text-secondary">${i18n('files.htmlHint')}</p>
            <a class="btn btn-outline-primary" target="_blank" rel="noopener" href=${viewer}>
                <i class="bi bi-box-arrow-up-right"></i> ${i18n('files.open')}</a>`;
    }
    if (TEXT.test(name)) return html`<${TextPreview} path=${path} size=${entry.size} />`;
    return html`<p class="text-secondary">${i18n('files.noPreview')}</p>`;
}

/** The mount instructions, one block per way of reaching these folders from
 *  another computer. Everything is filled with the folder on screen and with
 *  the address the browser used, so a command is right for this install. */
function Share({ folder, roots, info, enabled, onToggle }) {
    const origin = new URL(App.apiUrl('/'), location.href);
    const host = origin.hostname;
    const user = info?.user || 'myagent';
    const davUrl = new URL(App.apiUrl('/webdav/'), location.href).href;
    const tls = origin.protocol === 'https:';
    const toggle = async () => {
        try {
            await App.api('PUT', '/system/webdav', { enabled: !enabled });
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        onToggle();
    };
    // The WebDAV mount exposes only these: an arbitrary folder (say /etc)
    // would need sshfs or Samba.
    const covered = roots.some(root => root.dav && (folder === root.path
        || folder.startsWith(root.path.replace(/\/+$/, '') + '/')));
    const shareName = 'myagent';
    const smbConf = `[${shareName}]\n`
        + `   path = ${folder}\n`
        + `   browseable = yes\n`
        + `   read only = no\n`
        + `   valid users = ${user}`;

    return html`<${Section} id="files-share" icon="bi-pc-display" title=${i18n('files.share.title')}>
        <p class="form-text mt-0">${i18n('files.share.intro')}</p>
        ${info && info.api_key_set === false && html`<div class="alert alert-warning small">
            <i class="bi bi-exclamation-triangle"></i> ${i18n('files.share.noKey')}
            ${' '}<a href="#/settings/access">${i18n('files.share.keyLink')}</a></div>`}
        ${!tls && html`<p class="form-text text-warning-emphasis">
            <i class="bi bi-shield-exclamation"></i> ${i18n('files.share.tls')}</p>`}

        <h6 class="mt-3"><i class="bi bi-globe2"></i> ${i18n('files.share.webdav')}</h6>
        <div class="form-check form-switch mb-2">
            <input class="form-check-input" type="checkbox" id="webdav-enabled" checked=${enabled}
                   onChange=${toggle} />
            <label class="form-check-label" for="webdav-enabled">${i18n('files.share.webdavEnable')}</label>
        </div>
        <p class="form-text mt-0">${i18n('files.share.webdavIntro')}</p>
        ${!enabled ? html`<p class="form-text">${i18n('files.share.webdavOff')}</p>` : html`
        ${!covered && html`<p class="form-text text-warning-emphasis">
            ${i18n('files.share.webdavRoots')}</p>`}
        <${CopyField} value=${davUrl} small />
        <p class="form-text">${i18n('files.share.webdavAuth')}</p>
        <details class="advanced">
            <summary>${i18n('files.share.howTo')}</summary>
            <${CopyBlock} text=${`sudo mount -t davfs -o ro ${davUrl} /mnt/myagent`} />
            <p class="form-text mt-0">${i18n('files.share.webdavLinux')}</p>
            <${CopyBlock} text=${`net use Z: ${davUrl} /user:any`} />
            <p class="form-text mt-0">${i18n('files.share.webdavWindows')}</p>
            <p class="form-text">${i18n('files.share.webdavFinder')}</p>
        </details>`}

        <h6 class="mt-4"><i class="bi bi-hdd-network"></i> ${i18n('files.share.sshfs')}</h6>
        <p class="form-text mt-0">${i18n('files.share.sshfsIntro')}</p>
        <${CopyBlock} text=${`sshfs ${user}@${host}:'${folder}' ~/myagent-files`} />

        <h6 class="mt-4"><i class="bi bi-pc-display"></i> ${i18n('files.share.samba')}</h6>
        <p class="form-text mt-0">${i18n('files.share.sambaIntro')}</p>
        <${CopyBlock} text=${smbConf} />
        <${CopyBlock} text=${`sudo apt install samba\nsudo smbpasswd -a ${user}\nsudo systemctl restart smbd`} />
        <p class="form-text mt-0">${i18n('files.share.sambaConnect',
            { win: `\\\\${host}\\${shareName}`, smb: `smb://${host}/${shareName}` })}</p>
        <p class="form-text">${i18n('files.share.sambaMac')}</p>
    <//>`;
}

function Files({ query }) {
    const path = query.path || '';
    const shown = query.file || '';
    const hidden = query.hidden === '1';
    const [term, setTerm] = useState('');
    const [sharing, setSharing] = useState(false);
    const preview = useRef(/** @type {HTMLElement | null} */ (null));
    const crumbsEl = useRef(/** @type {HTMLElement | null} */ (null));
    const rootsEl = useRef(/** @type {HTMLElement | null} */ (null));

    const params = new URLSearchParams();
    if (path) params.set('path', path);
    if (hidden) params.set('hidden', '1');
    const listingUrl = '/browse' + (params.toString() ? '?' + params.toString() : '');
    const [listing, reload, failed] = useApi(listingUrl);
    const [info, reloadInfo] = useApi('/system/info');
    const [agents] = useApi('/agents');

    // The shortcuts: the shared workspace, every agent's own folder, the
    // home and the root. The same list tells Share which folders WebDAV
    // covers (root.dav), so the two cannot drift apart.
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

    const entry = shown ? (listing?.entries || []).find(item => item.name === shown) : undefined;
    const absolute = listing && shown ? childPath(listing.path, shown) : '';
    const visible = (listing?.entries || []).filter(item => !term || matchesFilter(item.name, term));

    useEffect(() => {
        if (shown) preview.current?.scrollIntoView({ block: 'nearest' });
    }, [shown, listing]);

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

    // A filter belongs to the folder it was typed in, not to the next one.
    useEffect(() => setTerm(''), [path]);

    if (failed) return html`<p class="text-danger">${failed.message}</p>`;

    return html`<div>
        <div class="d-flex flex-wrap gap-2 justify-content-between align-items-center mb-3">
            <h3 class="mb-0"><i class="bi bi-folder2-open"></i> ${i18n('files.title')}</h3>
            <div class="d-flex gap-2">
                <a class=${'btn ' + (hidden ? 'btn-secondary' : 'btn-outline-secondary')}
                   href=${filesLink(path || current, shown, !hidden)} aria-pressed=${hidden}
                   title=${i18n('files.hidden')} aria-label=${i18n('files.hidden')}>
                    <i class=${'bi ' + (hidden ? 'bi-eye-slash' : 'bi-eye')}></i>
                    <span class="d-none d-sm-inline ms-1">${i18n('files.hidden')}</span></a>
                <button type="button" class=${'btn ' + (sharing ? 'btn-secondary' : 'btn-outline-secondary')}
                        aria-expanded=${sharing} aria-controls="files-share" onClick=${() => setSharing(!sharing)}
                        title=${i18n('files.share.title')} aria-label=${i18n('files.share.title')}>
                    <i class="bi bi-pc-display"></i>
                    <span class="d-none d-sm-inline ms-1">${i18n('files.share.title')}</span></button>
                <button type="button" class="btn btn-outline-secondary" onClick=${reload}
                        title=${i18n('files.reload')} aria-label=${i18n('files.reload')}>
                    <i class="bi bi-arrow-clockwise"></i></button>
            </div>
        </div>

        ${sharing && listing && info && html`<${Share} folder=${listing.path} roots=${roots} info=${info}
            enabled=${!!info.webdav_enabled} onToggle=${reloadInfo} />`}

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
        </div>

        ${listing === undefined && html`<${Spinner} />`}
        ${listing && !listing.readable && html`<p class="text-warning-emphasis">
            <i class="bi bi-lock"></i> ${i18n('files.unreadable')}</p>`}

        ${shown && html`<section class="page-section" id="files-preview" ref=${preview}>
            <div class="d-flex flex-wrap gap-2 align-items-center justify-content-between mb-2">
                <h5 class="mb-0 text-break"><i class=${'bi ' + (entry ? fileIcon(entry) : 'bi-file-earmark')}></i> ${shown}</h5>
                <div class="d-flex flex-wrap gap-2">
                    <a class="btn btn-sm btn-outline-secondary" href=${filesLink(current, '', hidden)}
                       aria-label=${i18n('common.close')} title=${i18n('common.close')}>
                        <i class="bi bi-x-lg"></i></a>
                    ${entry && !entry.dir && html`<a class="btn btn-sm btn-outline-secondary" target="_blank" rel="noopener"
                        href=${App.mediaUrl('/browse/raw', { path: absolute })}>
                        <i class="bi bi-box-arrow-up-right"></i> ${i18n('files.open')}</a>`}
                    ${entry && !entry.dir && html`<a class="btn btn-sm btn-primary"
                        href=${App.mediaUrl('/browse/raw', { path: absolute, download: 1 })}>
                        <i class="bi bi-download"></i> ${i18n('files.download')}</a>`}
                </div>
            </div>
            ${entry ? html`<div class="form-text mb-3">
                    ${formatBytes(entry.size)} · ${fileDate(entry.mtime)}${entry.link ? ' · ' + i18n('files.symlink') : ''}
                </div>
                ${entry.dir ? html`<p class="text-secondary">${i18n('files.isFolder')}</p>`
                    : html`<${FilePreview} path=${absolute} entry=${entry} />`}`
                : html`<p class="text-secondary">${i18n('files.missing')}</p>`}
        </section>`}

        ${listing && (listing.entries.length > 8 || term) && html`<div class="mb-2">
            <${SearchBox} value=${term} onInput=${setTerm} /></div>`}
        ${listing && !visible.length && html`<p class="text-secondary">
            ${listing.entries.length ? i18n('common.noMatch') : i18n('files.empty')}</p>`}
        ${listing && visible.length > 0 && html`<div class="list-rows mb-4">
            ${visible.map(item => html`<div class="list-row" key=${item.name}>
                <a class="list-row-main d-flex align-items-center column-gap-3"
                   href=${item.dir ? filesLink(childPath(listing.path, item.name), '', hidden)
                       : filesLink(listing.path, item.name, hidden)}>
                    <i class=${'bi ' + fileIcon(item) + ' fs-5'}></i>
                    <div class="list-row-text">
                        <div class="list-row-head"><strong class="text-break">${item.name}</strong></div>
                        <div class="list-row-detail small text-secondary">
                            ${item.dir ? i18n('files.folder') : formatBytes(item.size)} · ${fileDate(item.mtime)}
                        </div>
                    </div>
                </a>
            </div>`)}
        </div>`}
    </div>`;
}

Pages.define(Files);
}
