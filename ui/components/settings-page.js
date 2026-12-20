/* What the tabs of #/settings share: the pill row, the frame of a tab and the
 * server's settings as a draft. A tab is a page of its own (pages/settings.js
 * and pages/settings/), so its URL decides what is shown.
 */
/** @type {TabItem[]} */
const SETTINGS_TABS = [
    ['#/settings', 'settings.general', 'bi-sliders'],
    ['#/settings/models', 'nav.models', 'bi-box'],
    ['#/settings/access', 'settings.apiKey', 'bi-key'],
    ['#/settings/privacy', 'privacy.tab', 'bi-incognito'],
    ['#/settings/updates', 'settings.updatesAndPlugins', 'bi-arrow-repeat'],
    ['#/settings/restore', 'settings.restorePoints', 'bi-clock-history'],
    ['#/settings/diagnostics', 'settings.diagnostics', 'bi-activity'],
];

/** How many of `keys` differ from where the server starts, for the "changed"
 *  count of a closed Advanced block.
 *  @param {Record<string, any>} settings
 *  @param {string[]} keys
 *  @param {Record<string, any>} [defaults] */
const countChanged = (settings, keys, defaults = {}) =>
    keys.filter(key => (settings[key] || defaults[key] || '') !== (defaults[key] || '')).length;

/** The server's settings: `stored` as the server has them (undefined while
 *  loading, null when it did not answer) and `draft` as the page shows them.
 *  `saves` counts the saves, for what must ask the server again after one.
 *  Every tab saves the whole object, as PUT /system/settings takes it;
 *  `save` resolves to whether the server took it. */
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
        // Nothing loaded is nothing to save: a server that did not answer
        // left `stored` null and `draft` undefined, two different strings.
        dirty: !!stored && JSON.stringify(draft) !== JSON.stringify(stored),
        set: (key, value) => setDraft(current => ({ ...current, [key]: value })),
        discard: () => setDraft(stored),
    };
}

/** One tab of #/settings: the pills, then its content. A tab that edits
 *  something gives `onSave`, and is a form like every other: nothing is
 *  written before Save. Editing the settings, it gives `s` (useSettings);
 *  one with a store of its own (privacy) gives `dirty`, `onDiscard` and
 *  `failed` itself, and `home` (FormPage) if it has views. One made of actions (the API key, updates, restore
 *  points) gives none, and has no Save. `ready` false = still loading.
 *  @param {{ s?: ReturnType<typeof useSettings>, ready?: boolean, failed?: boolean, dirty?: boolean, home?: string,
 *            onSave?: () => unknown, onDiscard?: () => void, children?: Child }} props */
function SettingsPage({ s, ready = true, failed = s?.stored === null, dirty = s?.dirty, home, onSave, onDiscard = s?.discard, children }) {
    const body = failed ? html`<p class="text-danger">${i18n('settings.loadFailed')}</p>`
        : !ready ? html`<${Spinner} text=${i18n('common.loading')} />`
        : children;
    return onSave ? html`<${FormPage} tabs=${SETTINGS_TABS} dirty=${!!dirty} home=${home} onSave=${onSave} onDiscard=${onDiscard}>${body}<//>`
        : html`<div><${Tabs} items=${SETTINGS_TABS} />${body}</div>`;
}
