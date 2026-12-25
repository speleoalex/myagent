/**
 * Internationalization (i18n) Module
 * One dictionary per language in js/i18n/{locale}.js; English is the
 * reference and answers any key a language lacks. Settings lists LANGUAGES:
 * a language is its file plus one entry in that list.
 * Usage: i18n('key') or i18n('key', { var: 'value' })
 *
 * Only ONE dictionary is downloaded per visit. index.html lists en.js (the
 * fallback, and what answers any key) and the block at the end of this file
 * writes the tag of the language in use while the parser is still in <body>,
 * so it is defined before any page script runs. The other four are about
 * 156 KB gzipped of text nobody reads: they arrive only when that language is
 * chosen in Settings (setLocale, which fetches before switching).
 *
 * Load order matters: this file must load BEFORE js/i18n/*.js (which assign
 * onto I18n.translations) and before the page/app scripts.
 */
const I18n = {
    locale: 'en',
    STORAGE_KEY: 'myagent_locale',
    /** Every language shipped, English first: the picker in Settings reads
     *  this, not the dictionaries loaded, which are one. */
    LANGUAGES: ['en', 'it', 'fr', 'de', 'es'],
    /** The ?v= of the four dictionaries loaded on demand: one stamp for all of
     *  them, because only one is ever fetched per visit and a change to any
     *  must reach the browsers that cached it. English keeps its own, in
     *  index.html. */
    VERSION: 45,
    translations: {},
    // Texts the app ships in English (the native agents' names and
    // descriptions), translated: see native().
    nativeTexts: {},

    init() {
        const saved = this._stored();
        if (saved && this.translations[saved]) {
            this.locale = saved;
        } else {
            // First visit: follow the browser language when we support it.
            const nav = (navigator.language || 'en').slice(0, 2).toLowerCase();
            if (this.translations[nav]) this.locale = nav;
        }
        document.documentElement.lang = this.locale;
    },

    /** The language saved by this browser, or null when it cannot be read
     *  (private windows and blocked site data throw rather than return null). */
    _stored() {
        try { return localStorage.getItem(this.STORAGE_KEY); } catch (e) { return null; }
    },

    /** The language this visit should speak, before any dictionary besides
     *  English is loaded: what is saved, else the browser's, else English. */
    _wanted() {
        const nav = (navigator.language || 'en').slice(0, 2).toLowerCase();
        return [this._stored(), nav].find(code => this.LANGUAGES.includes(code)) || 'en';
    },

    /** Fetch the dictionary of `lang`, once. Resolves false when the file
     *  cannot be had (offline, a release that dropped a language). */
    _load(lang) {
        if (this.translations[lang]) return Promise.resolve(true);
        return new Promise(resolve => {
            const script = document.createElement('script');
            script.src = `js/i18n/${lang}.js?v=${this.VERSION}`;
            script.onload = () => resolve(true);
            script.onerror = () => { script.remove(); resolve(false); };
            document.head.append(script);
        });
    },

    t(key, vars) {
        let text = this.translations[this.locale]?.[key]
            || this.translations['en']?.[key]
            || key;

        if (vars) {
            Object.entries(vars).forEach(([k, v]) => {
                text = text.replace(new RegExp(`\\{${k}\\}`, 'g'), v);
            });
        }
        return text;
    },

    /** A text the app ships, in the UI language while it is still the
     *  original. The dictionary is keyed by the English text itself, every
     *  version ever shipped: an install keeps the copy it was seeded with, and
     *  a text the user edited finds no entry and is shown as written. Only for
     *  display: the model keeps reading the stored English. */
    native(text) {
        const dict = this.nativeTexts[this.locale];
        return dict && Object.hasOwn(dict, text) ? dict[text] : text;
    },

    /** Merge translations that arrive at runtime ({en: {key: text}, it: …}),
     *  such as the ones an installed channel ships in its manifest. Never over
     *  an existing key: an extension must not be able to reword the core. */
    extend(dicts) {
        Object.entries(dicts || {}).forEach(([lang, entries]) => {
            const target = this.translations[lang];
            if (!target || typeof entries !== 'object') return;
            Object.entries(entries || {}).forEach(([key, text]) => {
                if (!(key in target)) target[key] = String(text);
            });
        });
    },

    /** Switch language, fetching its dictionary first when this visit did not
     *  load it. A language that cannot be fetched is not switched to: better a
     *  page that stays in the language it shows than one whose labels are
     *  keys. Resolves true when the switch happened. */
    async setLocale(lang) {
        if (!this.LANGUAGES.includes(lang)) return false;
        if (!(await this._load(lang))) return false;
        this.locale = lang;
        try { localStorage.setItem(this.STORAGE_KEY, lang); } catch (e) { /* private window */ }
        document.documentElement.lang = lang;

        // Re-translate static chrome and re-render the current page.
        if (typeof App !== 'undefined') {
            App.applyStaticI18n?.();
            App.route?.();
        }
        return true;
    },

    getDateLocale() {
        return this.locale;
    }
};

/**
 * Shorthand translation function.
 */
function i18n(key, vars) {
    return I18n.t(key, vars);
}

// The dictionary of the language in use, written in place: index.html lists
// only en.js, so this is what puts `it` (or any other) on the page before the
// app scripts run with the wrong words. document.write while the parser is
// inside <body> inserts a blocking script at the current position — the same
// order the five <script> tags used to give, for one file instead of five.
// English needs nothing: its tag is already in the markup, and it is the
// fallback for any key a language lacks.
{
    const wanted = I18n._wanted();
    if (wanted !== 'en') {
        document.write(`<script src="js/i18n/${wanted}.js?v=${I18n.VERSION}"><\/script>`);
    }
}
