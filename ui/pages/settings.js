/* #/settings — the first tab: this browser (the app, language, theme) and
 * this server (name, working folder, time zone). The other tabs are the files
 * under pages/settings/; what they share is components/settings-page.js.
 */
'use strict';   // keeps the functions below local to this block
{
/** Language and theme as this browser has them: they never reach the server. */
const browserLook = () => ({ locale: I18n.locale, theme: ThemeManager.getPreference() });

/** The same draft for the browser's two: `applied` is a state, not read from
 *  the browser at each draw, because applying a theme redraws nothing. */
function useLook() {
    const [applied, setApplied] = useState(browserLook);
    const [look, setLook] = useState(applied);
    const apply = async () => {
        ThemeManager.setTheme(look.theme);
        setApplied(look);
        // Redraws the page: last, so what follows is said in the new language.
        // A language whose dictionary cannot be fetched (offline, first time)
        // is fetched here and now: until it arrives the page keeps the old one.
        if (look.locale !== I18n.locale) await I18n.setLocale(look.locale);
    };
    return { look, apply, dirty: look.locale !== applied.locale || look.theme !== applied.theme,
             set: patch => setLook(current => ({ ...current, ...patch })), discard: () => setLook(applied) };
}

function Appearance({ look }) {
    const languageName = code => new Intl.DisplayNames([code], { type: 'language' }).of(code);
    return html`<${Section} icon="bi-palette" title=${i18n('settings.appearance')} advanced=${html`<${ServerAddress} />`}>
        <div class="row g-3">
            <${Field} class="col-sm-6" label=${i18n('settings.language')}>
                <select class="form-select" value=${look.look.locale} onChange=${e => look.set({ locale: e.target.value })}>
                    ${I18n.LANGUAGES.map(code => html`<option value=${code}>${languageName(code)}</option>`)}
                </select>
            <//>
            <${Field} class="col-sm-6" label=${i18n('settings.theme')}>
                <select class="form-select" value=${look.look.theme} onChange=${e => look.set({ theme: e.target.value })}>
                    <option value="auto">${i18n('settings.themeAuto')}</option>
                    <option value="light">${i18n('settings.themeLight')}</option>
                    <option value="dark">${i18n('settings.themeDark')}</option>
                </select>
            <//>
        </div>
    <//>`;
}

/** Install the UI as an app, first on the page: inside the installed app
 *  there is nothing left to offer. One state at a time, never a dead button:
 *  where the browser gives no prompt, the line says how, or that the app is
 *  already installed when the browser is known to have it. */
function InstallApp() {
    const [, redraw] = useState(0);
    // The install prompt often arrives after the page has rendered.
    useEffect(() => {
        PWA.onchange = () => redraw(n => n + 1);
        return () => { PWA.onchange = null; };
    }, []);
    if (PWA.installed) return null;
    const offered = PWA.supported && PWA.deferred;
    // Almost always plain http on a LAN address: the browser hides both the
    // worker and the install prompt, without saying why.
    const line = !PWA.supported ? i18n('settings.installInsecure')
        : offered ? i18n('settings.installHint')
        : PWA.installedHere ? html`<i class="bi bi-check-circle text-success"></i> ${i18n('settings.installed')}`
        // Safari and Firefox never offer the prompt.
        : PWA.isIos ? i18n('settings.installIos') : i18n('settings.installManual');
    return html`<${Section} icon="bi-phone" title=${i18n('settings.install')}>
        <p class=${offered ? '' : 'mb-0'}>${line}</p>
        ${offered && html`<button type="button" class="btn btn-primary btn-lg" onClick=${() => PWA.install()}>
            <i class="bi bi-download"></i> ${i18n('settings.installAction')}</button>`}
    <//>`;
}

/** Which server this UI talks to, for a UI hosted away from the API. Applied
 *  with a button and a reload: a half-typed address must not take effect, and
 *  everything already on screen came from the old server. */
function ServerAddress() {
    const input = useRef();
    const apply = () => {
        const address = App.normalizeServerBase(input.current.value);
        if (address && !/^https?:\/\//.test(address)) {
            return App.toast(i18n('settings.serverBaseInvalid'), 'danger');
        }
        if (address) localStorage.setItem('myagent_server', address);
        else localStorage.removeItem('myagent_server');
        location.reload();
    };
    return html`<${Field} label=${i18n('settings.serverBase')} hint=${i18n('settings.serverBaseHint')}>
        <div class="input-group">
            <input type="text" class="form-control" ref=${input} value=${App.serverBase}
                   placeholder=${i18n('settings.serverBasePlaceholder')} />
            <button type="button" class="btn btn-outline-primary" onClick=${apply}>${i18n('settings.serverBaseApply')}</button>
        </div>
    <//>`;
}

function ThisServer({ s, info }) {
    const settings = s.draft;
    // Pinned by MYAGENT_WORKSPACE: read-only, like the API key.
    const pinned = !!info?.workspace_pinned;
    const browse = async () => {
        const path = await pickPath({ start: settings.workspace_dir || '' });
        if (path !== null) s.set('workspace_dir', path);
    };

    // A color input always holds a value, hence the switch: off = none stored.
    const color = settings.instance_color || '';
    const advanced = html`
        <${Switch} label=${i18n('settings.instanceColorOn')} checked=${!!color}
                   onChange=${on => s.set('instance_color', on ? '#0d6efd' : '')}>
            ${color && html`<input type="color" class="form-control form-control-color mt-2" value=${color}
                                   aria-label=${i18n('settings.instanceColor')}
                                   onInput=${e => s.set('instance_color', e.target.value)} />`}
        <//>
        <${Switch} label=${i18n('settings.aiMarking')} hint=${i18n('settings.aiMarkingHint')}
                   checked=${settings.ai_marking} onChange=${on => s.set('ai_marking', on)} />`;

    return html`<${Section} icon="bi-hdd-network" title=${i18n('settings.thisServer')}
            advanced=${advanced} changed=${countChanged(settings, ['instance_color', 'ai_marking'])}>
        <${Field} label=${i18n('settings.instanceName')} hint=${i18n('settings.identityHint')}>
            <input type="text" class="form-control" maxlength="40" value=${settings.instance_name || ''}
                   placeholder=${info?.hostname || i18n('settings.instanceNamePlaceholder')}
                   onInput=${e => s.set('instance_name', e.target.value)} />
        <//>
        <${Field} label=${i18n('settings.workspace')}
                  hint=${i18n(pinned ? 'settings.workspacePinned' : 'settings.workspaceHint')}>
            <div class="input-group">
                <input type="text" class="form-control" readonly=${pinned}
                       value=${(pinned ? info.workspace_dir : settings.workspace_dir) || ''}
                       placeholder=${info?.workspace_default || ''}
                       onInput=${e => s.set('workspace_dir', e.target.value)} />
                <button type="button" class="btn btn-outline-secondary" disabled=${pinned} onClick=${browse}>
                    <i class="bi bi-folder2-open"></i> ${i18n('settings.workspaceBrowse')}</button>
            </div>
        <//>
        <${Field} label=${i18n('settings.timezone')} hint=${i18n('settings.timezoneHint')}>
            <input type="text" class="form-control" list="timezones" value=${settings.timezone || ''}
                   placeholder=${info?.timezone_name || i18n('settings.timezonePlaceholder')}
                   onInput=${e => s.set('timezone', e.target.value)} />
            <datalist id="timezones" dangerouslySetInnerHTML=${{ __html: App.timezoneOptions() }}></datalist>
        <//>
        <${Switch} label=${i18n('settings.checkUpdates')} hint=${i18n('settings.checkUpdatesHint')}
                   checked=${settings.check_updates} onChange=${on => s.set('check_updates', on)} />
    <//>`;
}

/** @typedef {{ name: string, language: string, size: number }} InstalledVoice
 *  @typedef {{ name: string, language: string, quality: string, size: number | null, sample: string }} CatalogVoice */

const VOICE_QUALITY = { x_low: 'settings.voiceQualityXLow', low: 'settings.voiceQualityLow',
                        medium: 'settings.voiceQualityMedium', high: 'settings.voiceQualityHigh' };

/** it_IT-paola-medium -> "Paola"; a voice dropped in by hand keeps its name.
 *  @param {string} name */
const voiceTitle = name => {
    const speaker = name.split('-')[1];
    return speaker ? speaker.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase()) : name;
};

/** it_IT-paola-medium -> "italiano (Italia) · media · 60.3 MB".
 *  @param {string} name @param {number | null} size */
function voiceDetail(name, size) {
    const [locale, , quality] = name.split('-');
    let language = '';
    try {
        language = new Intl.DisplayNames([I18n.locale], { type: 'language' }).of(locale.replace('_', '-')) || '';
    } catch { /* not a Piper name */ }
    return [language, VOICE_QUALITY[quality] && i18n(VOICE_QUALITY[quality]), size && formatBytes(size)]
        .filter(Boolean).join(' · ');
}

/** The voices the server reads replies with: the installed ones, which one
 *  reads each language (a setting, saved with the page), and new ones from
 *  the catalog on Hugging Face, asked for only when the button is pressed.
 *  @param {{ s: ReturnType<typeof useSettings> }} props */
function Voices({ s }) {
    const [state, reload] = useApi('/system/voices');
    const [catalog, setCatalog] = useState(/** @type {CatalogVoice[] | null} */ (null));
    const [asking, setAsking] = useState(false);
    const [language, setLanguage] = useState(I18n.locale);
    const player = useRef(/** @type {HTMLAudioElement | null} */ (null));
    const seen = useRef('');
    const job = state?.download || {};
    const running = job.state === 'running';
    useInterval(reload, running ? 1000 : 0);
    useEffect(() => {
        if (seen.current === 'running' && job.state === 'done') App.toast(i18n('settings.voiceDownloaded', { name: job.name }));
        seen.current = job.state;
    }, [job.state]);
    if (!state) return null;

    /** @type {InstalledVoice[]} */
    const installed = state.installed;
    const chosen = s.draft.voices || {};
    // voice_for() in server/app/voices.py, on the draft: the chosen voice,
    // else the first by name.
    const reads = (/** @type {InstalledVoice} */ voice) => {
        const names = installed.filter(other => other.language === voice.language).map(other => other.name);
        return voice.name === (names.includes(chosen[voice.language]) ? chosen[voice.language] : names[0]);
    };
    const play = async (/** @type {string} */ source) => {
        player.current?.pause();
        const audio = player.current = new Audio(source);
        if (source.startsWith('blob:')) audio.onended = () => URL.revokeObjectURL(source);
        await audio.play().catch(error => App.toast(error.message, 'danger'));
    };
    // A sentence in the voice's own language when the UI has one.
    const tryVoice = async (/** @type {string} */ name) => {
        const text = I18n.translations[name.split('_')[0]]?.['settings.voiceSample'] || i18n('settings.voiceSample');
        try {
            const response = await fetch(App.apiUrl('/chat/speak'), {
                method: 'POST', headers: { 'Content-Type': 'application/json', ...App.authHeaders() },
                body: JSON.stringify({ text, voice: name }),
            });
            if (!response.ok) throw new Error(App.errorText(await response.text()) || `HTTP ${response.status}`);
            await play(URL.createObjectURL(await response.blob()));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
    };
    const remove = async (/** @type {string} */ name) => {
        if (!await confirmDialog({ text: i18n('settings.voiceConfirmDelete', { name }), action: i18n('common.delete'), danger: true })) return;
        await App.api('DELETE', `/system/voices/${encodeURIComponent(name)}`).catch(error => App.toast(error.message, 'danger'));
        reload();
    };
    const download = async (/** @type {string} */ name) => {
        await App.api('POST', '/system/voices/download', { name }).catch(error => App.toast(error.message, 'danger'));
        reload();
    };
    const toggleCatalog = async () => {
        if (catalog) return setCatalog(null);
        setAsking(true);
        try {
            setCatalog(await App.api('GET', '/system/voices/catalog'));
        } catch (error) {
            App.toast(error.message, 'danger');
        }
        setAsking(false);
    };

    const progress = job.total ? `${Math.floor(job.done * 100 / job.total)} %` : job.done ? formatBytes(job.done) : '';
    const languageName = (/** @type {string} */ code) => new Intl.DisplayNames([I18n.locale], { type: 'language' }).of(code) || code;
    const languages = catalog ? [...new Set(catalog.map(voice => voice.language))]
        .sort((a, b) => languageName(a).localeCompare(languageName(b))) : [];
    const shown = catalog?.filter(voice => voice.language === language) || [];
    const has = (/** @type {string} */ name) => installed.some(voice => voice.name === name);

    return html`<${Section} icon="bi-soundwave" title=${i18n('settings.voice')}>
        <p class="form-text mt-0">${i18n(state.available ? 'settings.voiceHint' : 'settings.voiceNoPiper')}</p>
        ${state.available && html`
            <${PackageList} empty=${i18n('settings.voiceNone')} rows=${installed.map(voice => html`
                <${PackageRow} key=${voice.name} title=${voiceTitle(voice.name)} detail=${voiceDetail(voice.name, voice.size)}
                        badge=${reads(voice) && ['success', 'settings.voiceReads']}>
                    ${!reads(voice) && html`<button type="button" class="btn btn-outline-primary"
                            onClick=${() => s.set('voices', { ...chosen, [voice.language]: voice.name })}>${i18n('settings.voiceUse')}</button>`}
                    <button type="button" class="btn btn-outline-secondary" onClick=${() => tryVoice(voice.name)}>
                        <i class="bi bi-play-fill"></i> ${i18n('settings.voiceTry')}</button>
                    <button type="button" class="btn btn-outline-danger" aria-label=${i18n('common.delete')} title=${i18n('common.delete')}
                            onClick=${() => remove(voice.name)}><i class="bi bi-trash"></i></button>
                <//>`)} />
            ${running && html`<p class="small">${i18n('settings.voiceDownloading', { name: job.name, progress })}</p>`}
            ${job.state === 'error' && html`<p class="small text-danger">${job.name}: ${job.error}</p>`}
            <div class="d-flex flex-wrap align-items-center gap-2">
                <button type="button" class="btn btn-outline-primary" disabled=${asking} onClick=${toggleCatalog}>
                    <i class=${'bi ' + (catalog ? 'bi-x-lg' : 'bi-plus-lg')}></i> ${i18n(catalog ? 'common.close' : 'settings.voiceAdd')}</button>
                ${asking ? html`<${Spinner} />`
                    : !catalog && html`<span class="form-text mt-0">${i18n('settings.voiceAddHint')}</span>`}
            </div>
            ${catalog && html`<div class="inset mt-3">
                <${Field} label=${i18n('settings.language')}>
                    <select class="form-select" value=${language} onChange=${e => setLanguage(e.target.value)}>
                        ${!languages.includes(language) && html`<option value=${language}>${languageName(language)}</option>`}
                        ${languages.map(code => html`<option value=${code}>${languageName(code)}</option>`)}
                    </select>
                <//>
                <${PackageList} empty=${i18n('settings.voiceNoneInLanguage')} rows=${shown.map(voice => html`
                    <${PackageRow} key=${voice.name} title=${voiceTitle(voice.name)} detail=${voiceDetail(voice.name, voice.size)}
                            badge=${has(voice.name) && ['success', 'settings.voiceInstalled']}>
                        <button type="button" class="btn btn-outline-secondary" onClick=${() => play(voice.sample)}>
                            <i class="bi bi-play-fill"></i> ${i18n('settings.voiceListen')}</button>
                        ${!has(voice.name) && (running && job.name === voice.name
                            ? html`<span class="small">${progress}</span>`
                            : html`<button type="button" class="btn btn-outline-primary" disabled=${running}
                                    onClick=${() => download(voice.name)}><i class="bi bi-download"></i> ${i18n('settings.voiceDownload')}</button>`)}
                    <//>`)} />
            </div>`}`}
    <//>`;
}

function Settings() {
    const s = useSettings();
    const look = useLook();
    const [info] = useApi('/system/info');
    const ready = !!s.stored && info !== undefined;
    const save = async () => {
        const identity = ['instance_name', 'instance_color'].some(key => s.draft[key] !== s.stored[key]);
        if (s.dirty && !await s.save()) return;
        // The navbar is what the name and the color are for.
        if (identity) App.loadInstance();
        look.apply();
        App.toast(i18n('common.saved'));
    };
    const discard = () => {
        s.discard();
        look.discard();
    };
    return html`<${SettingsPage} s=${s} ready=${ready} onSave=${save} onDiscard=${discard}
            dirty=${s.dirty || look.dirty}>
        ${ready && html`
            <${InstallApp} />
            <${Appearance} look=${look} />
            <${ThisServer} s=${s} info=${info} />
            <${Voices} s=${s} />`}
    <//>`;
}

Pages.define(Settings);
}
