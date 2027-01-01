'use strict';
/* The chat inside a VS Code tab (vscode-extension/). A key pressed in a frame
 * never reaches the editor around it: its shortcuts (command palette, close the
 * tab) are handed over, so that they work with the cursor in the message box.
 */
if (window.parent !== window) {
    const TEXT_KEYS = ['a', 'c', 'v', 'x', 'y', 'z'];
    /** A shortcut the page did not use, and not one that edits text.
     *  @param {KeyboardEvent} event */
    const isShortcut = event => {
        if (event.defaultPrevented || event.isComposing || event.getModifierState('AltGraph')) return false;
        if (/^F\d+$/.test(event.key)) return true;
        if (!event.ctrlKey && !event.metaKey && !event.altKey) return false;
        const key = event.key.toLowerCase();
        return !TEXT_KEYS.includes(key) || event.altKey || (event.shiftKey && key !== 'z' && key !== 'v');
    };
    // Only VS Code's own pages have this origin: no web page that frames the
    // chat is told what is typed.
    window.addEventListener('message', event => {
        if (event.source !== window.parent || !event.origin.startsWith('vscode-webview://')
            || event.data?.type !== 'myagent-vscode') return;
        window.addEventListener('keydown', key => {
            if (!isShortcut(key)) return;
            const { code, keyCode, ctrlKey, shiftKey, altKey, metaKey, repeat } = key;
            window.parent.postMessage({ type: 'myagent-key',
                key: { key: key.key, code, keyCode, ctrlKey, shiftKey, altKey, metaKey, repeat } }, event.origin);
        });
    });
}
