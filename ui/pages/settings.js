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
    const apply = () => {
        ThemeManager.setTheme(look.theme);
        setApplied(look);
        // Redraws the page: last, so what follows is said in the new language.
        if (look.locale !== I18n.locale) I18n.setLocale(look.locale);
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
                    ${Object.keys(I18n.translations).map(code => html`<option value=${code}>${languageName(code)}</option>`)}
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
        const path = await App.pickFolder(settings.workspace_dir || '');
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
    return html`<${SettingsPage} tab="#/settings" s=${s} ready=${ready} onSave=${save} onDiscard=${discard}
            dirty=${s.dirty || look.dirty}>
        ${ready && html`
            <${InstallApp} />
            <${Appearance} look=${look} />
            <${ThisServer} s=${s} info=${info} />`}
    <//>`;
}

Pages.define(Settings);
}
