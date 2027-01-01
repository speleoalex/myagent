'use strict';
/* The chat inside a VS Code tab (vscode-extension/). The extension's page
 * frames this one and says which project is open and what to write in the box;
 * this one says how the chat is going, asks for the files to be saved before a
 * message leaves, and calls the editor's tools for the turn
 * (ui/lib/device-tools.js).
 *
 * A key pressed in a frame never reaches the editor around it: its shortcuts
 * (command palette, close the tab) are handed over, so that they work with the
 * cursor in the message box.
 *
 * It also dresses the page as VS Code (ThemeManager.applyEditor): no navbar,
 * whose work is done by the buttons at the top of the tab. An extension too old
 * to send its theme gets the page as a browser shows it.
 */
const VSCode = {
    /** The extension's origin, '' anywhere else. */
    origin: '',
    /** The folder open in the editor, when MyAgent runs on the same machine. */
    folder: '',
    /** That folder is on another machine: no agent can reach it. */
    elsewhere: '',
    /** Text the user sent here from the editor, for the chat to take.
     *  @type {string[]} */
    inserts: [],
    /** What the chat does for the tab's buttons, by name.
     *  @type {Record<string, () => void>} */
    commands: {},
    /** The chat's, called when one of the above changed.
     *  @type {(() => void) | null} */
    onchange: null,
    /** What is waiting for the extension's answer, by call.
     *  @type {Map<number, (answer: any) => void>} */
    _calls: new Map(),
    _lastCall: 0,

    /** @param {object} message */
    _tell(message) {
        if (this.origin) window.parent.postMessage(message, this.origin);
    },
    /** What the tab shows of its chat.
     *  @param {{ title: string, busy: boolean }} status */
    status(status) {
        this._tell({ type: 'myagent-status', ...status });
    },
    /** This slot's chat is open on another device: the tab opens on another,
     *  and what was for the box goes there. */
    leaveSlot() {
        this._tell({ type: 'myagent-visited', inserts: this.inserts.splice(0) });
    },
    /** The project's files saved: the agents read the disk, not the editor. An
     *  editor that does not answer does not hold the message back.
     *  @returns {Promise<void>} */
    save() {
        if (!this.origin) return Promise.resolve();
        return Promise.race([this.call('save'), new Promise(resolve => { setTimeout(resolve, 3000); })]);
    },
    /** Have the extension do something.
     *  @param {string} name 'save', or one of its tools
     *  @param {object} [args]
     *  @returns {Promise<any>} */
    call(name, args = {}) {
        const id = ++this._lastCall;
        return new Promise(resolve => {
            this._calls.set(id, resolve);
            this._tell({ type: 'myagent-call', id, name, args });
        });
    },
};

const TEXT_KEYS = ['a', 'c', 'v', 'x', 'y', 'z'];
/** A shortcut the page did not use, and not one that edits text.
 *  @param {KeyboardEvent} event */
function isEditorShortcut(event) {
    if (event.defaultPrevented || event.isComposing || event.getModifierState('AltGraph')) return false;
    if (/^F\d+$/.test(event.key)) return true;
    if (!event.ctrlKey && !event.metaKey && !event.altKey) return false;
    const key = event.key.toLowerCase();
    return !TEXT_KEYS.includes(key) || event.altKey || (event.shiftKey && key !== 'z' && key !== 'v');
}

/** MyAgent's other pages open in the browser: here there is no menu to come
 *  back from them, and a tab is narrow for a form.
 *  @param {MouseEvent} event */
function openOutside(event) {
    const link = /** @type {Element} */ (event.target).closest('a[href^="#/"]');
    const page = link?.getAttribute('href');
    if (!page || page.startsWith('#/chat') || event.defaultPrevented) return;
    event.preventDefault();
    VSCode._tell({ type: 'myagent-open', page });
}

// Only VS Code's own pages have this origin: a web page that frames the chat
// writes nothing in it, and is told nothing.
if (window.parent !== window) {
    window.addEventListener('message', ({ source, origin, data }) => {
        if (source !== window.parent || !origin.startsWith('vscode-webview://')) return;
        if (data?.type === 'myagent-answer') {
            VSCode._calls.get(data.id)?.(data.answer);
            VSCode._calls.delete(data.id);
            return;
        }
        if (data?.type === 'myagent-command') return VSCode.commands[data.name]?.();
        if (data?.type === 'myagent-theme') return ThemeManager.applyEditor(data.theme);
        if (data?.type === 'myagent-insert') VSCode.inserts.push(String(data.text));
        else if (data?.type === 'myagent-vscode' && !VSCode.origin) {
            Object.assign(VSCode, { origin, folder: data.folder || '', elsewhere: data.elsewhere || '' });
            DeviceTools.lend('editor', data.tools || []);
            if (data.theme) {
                ThemeManager.applyEditor(data.theme);
                window.addEventListener('click', openOutside);
            }
            window.addEventListener('keydown', event => {
                if (!isEditorShortcut(event)) return;
                const { key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey, repeat } = event;
                VSCode._tell({ type: 'myagent-key', key: { key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey, repeat } });
            });
        } else return;
        VSCode.onchange?.();
    });
}
