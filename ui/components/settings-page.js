/* What the tabs of #/settings share: the pill row, the frame of a tab and the
 * server's settings as a draft. A tab is a page of its own (pages/settings.js
 * and pages/settings/), so its URL decides what is shown.
 */
const SETTINGS_TABS = [
    ['#/settings', 'settings.general', 'bi-sliders'],
    ['#/settings/models', 'nav.models', 'bi-box'],
    ['#/settings/access', 'settings.apiKey', 'bi-key'],
    ['#/settings/updates', 'settings.updatesAndPlugins', 'bi-arrow-repeat'],
    ['#/settings/restore', 'settings.restorePoints', 'bi-clock-history'],
    ['#/settings/diagnostics', 'settings.diagnostics', 'bi-activity'],
];

const Spinner = ({ text }) => html`<div><span class="spinner-border spinner-border-sm"></span> ${text}</div>`;

/** How many of `keys` differ from where the server starts, for the "changed"
 *  count of a closed Advanced block. */
const countChanged = (settings, keys, defaults = {}) =>
    keys.filter(key => (settings[key] || defaults[key] || '') !== (defaults[key] || '')).length;

/** The server's settings: `stored` as the server has them (undefined while
 *  loading, null when it did not answer) and `draft` as the page shows them.
 *  `saves` counts the saves, for what must ask the server again after one.
 *  Every tab saves the whole object, as PUT /system/settings takes it. */
function useSettings() {
    const [stored, setStored] = useState();
    const [draft, setDraft] = useState();
    const [saves, setSaves] = useState(0);
    useEffect(() => {
        App.api('GET', '/system/settings').then(
            data => { setStored(data); setDraft(data); },
            () => setStored(null));
    }, []);
    const save = async () => {
        // Typed values keep their spaces while being typed, not when stored.
        const payload = Object.fromEntries(Object.entries(draft)
            .map(([key, value]) => [key, typeof value === 'string' ? value.trim() : value]));
        try {
            // The server normalizes some values (a path with ~): show what it stored.
            const saved = await App.api('PUT', '/system/settings', payload);
            setStored(saved);
            setDraft(saved);
            setSaves(saves + 1);
            return true;
        } catch (error) {
            App.toast(error.message, 'danger');
            return false;
        }
    };
    return {
        stored, draft, saves, save,
        dirty: JSON.stringify(draft) !== JSON.stringify(stored),
        set: (key, value) => setDraft(current => ({ ...current, [key]: value })),
        discard: () => setDraft(stored),
    };
}

/** One tab of #/settings: the pills, the tab's name as title, its content.
 *  `tab` is its address in SETTINGS_TABS. A tab that edits the settings gives
 *  `s` (useSettings) and `onSave`, and is a form like every other: nothing is
 *  written before Save. One made of actions (the API key, updates, restore
 *  points) gives neither, and has no Save. `ready` false = still loading. */
function SettingsPage({ tab, s, ready = true, dirty = s?.dirty, onSave, onDiscard = s?.discard, children }) {
    const [, label, icon] = SETTINGS_TABS.find(([href]) => href === tab);
    const title = html`<i class=${'bi ' + icon}></i> ${i18n(label)}`;
    const body = s?.stored === null ? html`<p class="text-danger mt-3">${i18n('settings.loadFailed')}</p>`
        : !ready ? html`<div class="mt-3"><${Spinner} text=${i18n('common.loading')} /></div>`
        : children;
    return html`<div class="page-narrow">
        <${Tabs} items=${SETTINGS_TABS} />
        ${s ? html`<${FormPage} title=${title} dirty=${!!dirty} onSave=${onSave} onDiscard=${onDiscard}>${body}<//>`
            : html`<h3 class="mb-0">${title}</h3>${body}`}
    </div>`;
}
