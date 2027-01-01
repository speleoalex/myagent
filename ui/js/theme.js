/**
 * Theme Manager
 * Light/dark/auto theme switching with localStorage persistence.
 *
 * MyAgent is built on Bootstrap 5.3, whose components and the app's own CSS
 * both read the native `--bs-*` variables. So instead of a custom variable
 * system we simply toggle Bootstrap's `data-bs-theme` attribute on <html>:
 * every component and every `var(--bs-*)` in style.css adapts automatically.
 *
 * Loaded early (before Bootstrap/app scripts) to avoid a flash of the wrong
 * theme on first paint.
 *
 * In a VS Code tab the editor's theme replaces all this (applyEditor,
 * css/vscode.css).
 */

/** The colors and fonts of VS Code, as the extension's page reads them.
 *  @typedef {{ light: boolean, variables: Record<string, string> }} EditorTheme */

const ThemeManager = {
    STORAGE_KEY: 'myagent-theme',
    LIGHT: 'light',
    DARK: 'dark',
    AUTO: 'auto',
    /** The name the extension's page gives this frame: the theme, so that the
     *  first paint has it. Any later one comes as a message (lib/vscode.js). */
    EDITOR_NAME: 'myagent-vscode:',
    /** Whether the page wears VS Code's theme. */
    editor: false,

    init() {
        if (window.parent !== window && window.name.startsWith(this.EDITOR_NAME)) {
            try { return this.applyEditor(JSON.parse(window.name.slice(this.EDITOR_NAME.length))); } catch (e) { /* not ours */ }
        }
        this.applyTheme(this.resolve(this.getPreference()));
        // In auto mode follow OS changes live; an explicit light/dark choice
        // (Settings screen -> setTheme) pins the theme instead.
        if (window.matchMedia) {
            window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
                if (!this.editor && this.getPreference() === this.AUTO) this.applyTheme(this.resolve(this.AUTO));
            });
        }
    },

    /** The user's choice: 'light', 'dark' or 'auto' (no stored key = auto). */
    getPreference() {
        let saved = null;
        try { saved = localStorage.getItem(this.STORAGE_KEY); } catch (e) { /* storage blocked */ }
        return (saved === this.LIGHT || saved === this.DARK) ? saved : this.AUTO;
    },

    /** Concrete theme for a preference. Auto follows the OS, defaulting to
     *  dark when the OS states nothing (MyAgent shipped dark by default). */
    resolve(preference) {
        if (preference !== this.AUTO) return preference;
        if (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) {
            return this.LIGHT;
        }
        return this.DARK;
    },

    /** Wear VS Code's theme. css/vscode.css picks among its variables; the
     *  accent ones are written here, where App._applyAccent writes the
     *  instance's, because CSS cannot take a color apart into a triplet.
     *  @param {EditorTheme} theme */
    applyEditor({ light, variables }) {
        this.editor = true;
        const root = document.documentElement;
        root.dataset.vscode = '';
        root.dataset.accent = '';
        this.applyTheme(light ? this.LIGHT : this.DARK);
        // A theme does not name every color: one left by the theme before
        // would stay.
        [...root.style].filter(name => name.startsWith('--vscode-')).forEach(name => root.style.removeProperty(name));
        for (const [name, value] of Object.entries(variables)) {
            if (name.startsWith('--vscode-')) root.style.setProperty(name, value);
        }
        const triplet = (/** @type {string} */ color) => {
            const probe = new Option().style;
            probe.color = color;
            return (probe.color.match(/[\d.]+/g) || ['128', '128', '128']).slice(0, 3).join(',');
        };
        // The high contrast themes give a button no color.
        const accent = variables['--vscode-button-background'] || variables['--vscode-focusBorder'] || '';
        root.style.setProperty('--accent', accent);
        root.style.setProperty('--accent-rgb', triplet(accent));
        root.style.setProperty('--accent-hover', variables['--vscode-button-hoverBackground'] || accent);
        root.style.setProperty('--accent-contrast', variables['--vscode-button-foreground'] || '#fff');
        root.style.setProperty('--accent-link-rgb', triplet(variables['--vscode-textLink-foreground'] || accent));
    },

    applyTheme(theme) {
        document.documentElement.setAttribute('data-bs-theme', theme);
    },

    setTheme(preference) {
        if (![this.LIGHT, this.DARK, this.AUTO].includes(preference)) return;
        try {
            // Auto is stored as the absence of a choice, so installs that never
            // touched the setting keep following the OS.
            if (preference === this.AUTO) localStorage.removeItem(this.STORAGE_KEY);
            else localStorage.setItem(this.STORAGE_KEY, preference);
        } catch (e) { /* storage blocked: still apply for this page */ }
        this.applyTheme(this.resolve(preference));
    }
};

// Initialize immediately to prevent a flash of the wrong theme.
ThemeManager.init();
