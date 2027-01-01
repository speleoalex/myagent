/* #/files — the server's filesystem, read-only: folders and files, a
 * preview, and the way to mount these folders from another computer.
 *
 * Whatever is on screen lives in the URL (#/files?path=/abs&file=name), so
 * back and forward work, a file can be linked, and a folder opens directly.
 * The page reads GET /browse and GET /browse/raw (app/routers/browser.py).
 * Moving around the folders is components/file-browser.js, shared with the
 * path picker. */
'use strict';
{
// Beyond this a text file is not read into the page: the download is the way.
const TEXT_PREVIEW_MAX = 256 * 1024;

/** A command or a config snippet with the button that copies it whole. */
function CopyBlock({ text }) {
    return html`<div class="position-relative mb-2">
        <pre class="files-code mb-0">${text}</pre>
        <button type="button" class="btn btn-sm btn-outline-secondary position-absolute top-0 end-0"
                title=${i18n('common.copy')} aria-label=${i18n('common.copy')} onClick=${() => copyAndTell(text)}>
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
    if (FILE_KINDS.image.test(name)) {
        return html`<img class="files-preview-image" src=${url} alt=${name} />`;
    }
    if (/\.pdf$/i.test(name)) {
        return html`<iframe class="files-preview-frame" src=${url} title=${name}></iframe>`;
    }
    if (FILE_KINDS.audio.test(name)) return html`<audio controls src=${url} class="w-100"></audio>`;
    if (FILE_KINDS.video.test(name)) return html`<video controls src=${url} class="w-100"></video>`;
    if (/\.html?$/i.test(name)) {
        const viewer = `viewer.html?path=${encodeURIComponent(path)}`
            + `&title=${encodeURIComponent(name)}&source=browse`;
        return html`<p class="text-secondary">${i18n('files.htmlHint')}</p>
            <a class="btn btn-outline-primary" target="_blank" rel="noopener" href=${viewer}>
                <i class="bi bi-box-arrow-up-right"></i> ${i18n('files.open')}</a>`;
    }
    if (FILE_KINDS.text.test(name)) return html`<${TextPreview} path=${path} size=${entry.size} />`;
    return html`<p class="text-secondary">${i18n('files.noPreview')}</p>`;
}

/** The mount instructions, one block per way of reaching these folders from
 *  another computer. Everything is filled with the folder on screen and with
 *  the address the browser used, so a command is right for this install. */
function Share({ folder, roots, info, enabled, onToggle, onClose }) {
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

    return html`<${Dialog} id="files-share" icon="bi-pc-display" title=${i18n('files.share.title')} onClose=${onClose}>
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
    const [sharing, setSharing] = useState(false);
    const preview = useRef(/** @type {HTMLElement | null} */ (null));
    const [listing, reload, failed] = useApi(listingUrl(path, hidden));
    const { roots, info, reloadInfo } = useFileRoots();

    const current = listing?.path || '';
    const entry = shown ? (listing?.entries || []).find(item => item.name === shown) : undefined;
    const absolute = listing && shown ? childPath(listing.path, shown) : '';

    useEffect(() => {
        if (shown) preview.current?.scrollIntoView({ block: 'nearest' });
    }, [shown, listing]);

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
                <button type="button" class="btn btn-outline-secondary" aria-haspopup="dialog" onClick=${() => setSharing(true)}
                        title=${i18n('files.share.title')} aria-label=${i18n('files.share.title')}>
                    <i class="bi bi-pc-display"></i>
                    <span class="d-none d-sm-inline ms-1">${i18n('files.share.title')}</span></button>
                <button type="button" class="btn btn-outline-secondary" onClick=${reload}
                        title=${i18n('files.reload')} aria-label=${i18n('files.reload')}>
                    <i class="bi bi-arrow-clockwise"></i></button>
            </div>
        </div>

        ${sharing && listing && info && html`<${Share} folder=${listing.path} roots=${roots} info=${info}
            enabled=${!!info.webdav_enabled} onToggle=${reloadInfo} onClose=${() => setSharing(false)} />`}

        <${PathBar} listing=${listing} roots=${roots} hidden=${hidden} />

        ${listing === undefined && html`<${Spinner} />`}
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

        ${listing && html`<${FileRows} listing=${listing} hidden=${hidden} />`}
    </div>`;
}

Pages.define(Files);
}
