/**
 * Internationalization (i18n) Module
 * One dictionary per language in js/i18n/{locale}.js; English is the
 * reference and answers any key a language lacks. Settings lists every
 * dictionary loaded: a language is its file plus a <script> in index.html.
 * Usage: i18n('key') or i18n('key', { var: 'value' })
 *
 * Load order matters: this file must load BEFORE js/i18n/*.js (which
 * assign onto I18n.translations) and before the page/app scripts.
 */
const I18n = {
    locale: 'en',
    STORAGE_KEY: 'myagent_locale',
    translations: {},
    // Texts the app ships in English (the native agents' names and
    // descriptions), translated: see native().
    nativeTexts: {},

    init() {
        const saved = localStorage.getItem(this.STORAGE_KEY);
        if (saved && this.translations[saved]) {
            this.locale = saved;
        } else {
            // First visit: follow the browser language when we support it.
            const nav = (navigator.language || 'en').slice(0, 2).toLowerCase();
            if (this.translations[nav]) this.locale = nav;
        }
        document.documentElement.lang = this.locale;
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

    setLocale(lang) {
        if (!this.translations[lang]) return;
        this.locale = lang;
        localStorage.setItem(this.STORAGE_KEY, lang);
        document.documentElement.lang = lang;

        // Re-translate static chrome and re-render the current page.
        if (typeof App !== 'undefined') {
            App.applyStaticI18n?.();
            App.route?.();
        }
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
