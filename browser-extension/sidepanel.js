'use strict';
/* The side panel: MyAgent's chat in a frame, and the tools of the user's tab
 * it lends that chat. The chat declares them with its messages like its own
 * device tools (ui/lib/device-tools.js); a call comes back here through the
 * MessagePort handed over at the handshake and runs on the tab: chrome.tabs
 * opens and captures, page.js reads, clicks and writes.
 *
 * The chat is the panel's OWN (`?slot=`, see server/app/routers/chat_scope.py):
 * opening the panel never takes the conversation open in a MyAgent tab with it.
 *
 * The descriptions are what the MODEL reads: English and minimal.
 */

// A page that never finishes loading (a stream, a long poll) is read anyway.
const LOAD_TIMEOUT = 15000;
// The longer side of a picture sent to the model, as for the chat's own
// pictures (FRAME_SIDE in ui/lib/device-tools.js).
const FRAME_SIDE = 1280;

const element = { type: 'integer', description: 'its number in [ ] from read_page' };
const TOOLS = [
    {
        name: 'open_page', description: "Open a web address in the user's browser tab, then read the page.",
        parameters: { type: 'object', properties: { url: { type: 'string' } }, required: ['url'] },
    },
    {
        name: 'go_back', description: 'Go back to the page the tab showed before this one, then read it.',
        parameters: { type: 'object', properties: {} },
    },
    {
        name: 'read_page',
        description: "The page open in the user's browser tab: its text, with links, buttons and fields numbered [1], [2]...",
        parameters: {
            type: 'object', properties: {
                part: { type: 'integer', description: 'a long page comes in parts: 2 for the second' },
                find: { type: 'string', description: 'only the lines with this text' },
            },
        },
    },
    {
        name: 'click', description: 'Click a numbered link, button or box of the page. Answers with the page after it, or the new state of a box.',
        parameters: { type: 'object', properties: { element }, required: ['element'] },
    },
    {
        name: 'type_text', description: 'Write text in a numbered field, or choose an option of a numbered list by its text.',
        parameters: {
            type: 'object', properties: {
                element, text: { type: 'string' },
                submit: { type: 'boolean', description: 'true: send it, as Enter does, then read the page' },
            }, required: ['element', 'text'],
        },
    },
    {
        name: 'look_at_page', description: "A picture of the part of the page shown in the user's browser tab.",
        returns: 'image', view: true, parameters: { type: 'object', properties: {} },
    },
];

// chrome://, the extension stores, a PDF viewer: what Chrome keeps extensions
// out of.
const CLOSED = 'the browser does not let extensions into this page';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

/** The tab the agent works on: the one shown in the panel's window. Opened
 *  as a tab of its own (a detached window), the panel works on the page the
 *  user looked at last. */
async function targetTab() {
    const own = tab => tab.url?.startsWith(location.origin);
    const [shown] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (shown && !own(shown)) return shown;
    const others = (await chrome.tabs.query({})).filter(tab => !own(tab));
    return others.sort((a, b) => (b.lastAccessed || 0) - (a.lastAccessed || 0))[0];
}

/** Run one of page.js's actions in the tab. */
async function inPage(tab, action, args) {
    if (!tab) return { error: 'no page is open' };
    const target = { tabId: tab.id };
    try {
        await chrome.scripting.executeScript({ target, files: ['page.js'] });
        const [{ result }] = await chrome.scripting.executeScript({
            target, func: (name, values) => window.__myagentPage[name](values), args: [action, args],
        });
        return result || { error: 'no answer from the page' };
    } catch (error) {
        console.warn('MyAgent: cannot run in', tab.url, error);
        // Chrome's own text is the only sign of a page that did not load.
        if (/error page/i.test(error.message)) return { error: 'the page did not load: ' + tab.url };
        return { error: CLOSED };
    }
}

/** The page after an action, once it has loaded: the agent reads what it
 *  did. The tab is asked again, since a click may have opened another. */
async function pageAfter() {
    await sleep(500);
    let tab, page;
    // Twice: a redirect takes the page away while it is being read.
    for (let attempt = 0; attempt < 2; attempt++) {
        tab = await targetTab();
        let now = tab;
        for (const end = Date.now() + LOAD_TIMEOUT; now && Date.now() < end; await sleep(250)) {
            now = await chrome.tabs.get(tab.id).catch(() => null);
            if (!now || now.status === 'complete') break;
        }
        // The address has not answered and the tab still shows the page
        // before: read as it was, that page came back as OK.
        if (now?.pendingUrl) return { error: `no answer from ${now.pendingUrl}: the tab still shows ${now.url}` };
        page = await inPage(tab, 'read', {});
        const after = page.error && tab && await chrome.tabs.get(tab.id).catch(() => null);
        if (!after || (after.status === 'complete' && after.url === now?.url)) break;
    }
    if (page.error !== CLOSED) return page;
    // The action was done, and only its page cannot be read. Told ERROR after
    // open_page had taken the tab to the extension store, a model spent 25
    // more calls trying to get there.
    // A page of the browser itself has no address an extension may see.
    const { url = 'about:blank' } = await chrome.tabs.get(tab.id);
    return { result: `OK\nURL: ${url}\nNOT readable: ${CLOSED}` };
}

function webAddress(text) {
    const value = String(text || '').trim();
    try {
        const whole = /^[a-z][a-z0-9+.-]*:\/\//i.test(value);
        const url = new URL(whole ? value : 'https://' + value);
        // A bare word is not an address: "true" was opened as https://true.
        if (!whole && url.hostname !== 'localhost' && !url.hostname.includes('.')) return null;
        return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
    } catch {
        return null;
    }
}

async function scaled(dataUrl) {
    const bitmap = await createImageBitmap(await (await fetch(dataUrl)).blob());
    const scale = Math.min(1, FRAME_SIDE / Math.max(bitmap.width, bitmap.height));
    if (scale === 1) return dataUrl;
    const canvas = new OffscreenCanvas(Math.round(bitmap.width * scale), Math.round(bitmap.height * scale));
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.85 });
    return new Promise(resolve => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.readAsDataURL(blob);
    });
}

/** Each tool answers `{result}`, `{image}` or `{error}`: the shape of
 *  POST /api/chat/device-result. */
const RUN = {
    async open_page({ url }) {
        const address = webAddress(url);
        if (!address) return { error: 'not a web address: ' + url };
        const tab = await targetTab();
        await (tab ? chrome.tabs.update(tab.id, { url: address }) : chrome.tabs.create({ url: address }));
        return pageAfter();
    },
    async go_back() {
        const tab = await targetTab();
        if (!tab) return { error: 'no page is open' };
        try {
            await chrome.tabs.goBack(tab.id);
        } catch {
            return { error: 'no page before this one' };
        }
        return pageAfter();
    },
    read_page: async args => inPage(await targetTab(), 'read', args),
    async click(args) {
        const tab = await targetTab();
        const done = await inPage(tab, 'click', args);
        if (done.error || done.result) return done;
        if (done.open) await chrome.tabs.create({ url: done.open, openerTabId: tab.id });
        return pageAfter();
    },
    async type_text(args) {
        const done = await inPage(await targetTab(), 'type', args);
        return done.error || !(args.submit === true || args.submit === 'true') ? done : pageAfter();
    },
    async look_at_page() {
        const tab = await targetTab();
        if (!tab) return { error: 'no page is open' };
        try {
            return { image: await scaled(await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'jpeg', quality: 85 })) };
        } catch (error) {
            // Chrome refuses the picture of a closed page with a sentence about
            // the activeTab permission, which a model read as lost access.
            if (/permission/i.test(error.message)) return { error: CLOSED };
            throw error;
        }
    },
};

const frame = document.getElementById('chat');
let serverOrigin = '';

/** Hand the chat its tools and the port their calls come through; each call
 *  brings a port of its own for the answer. */
function lendTools() {
    const channel = new MessageChannel();
    channel.port1.onmessage = async ({ data, ports: [reply] }) => {
        const run = RUN[data?.name];
        let answer;
        try {
            answer = run ? await run(data.args || {}) : { error: 'unknown tool' };
        } catch (error) {
            answer = { error: error.message || String(error) };
        }
        reply?.postMessage(answer);
    };
    // To MyAgent's origin only: a page the frame navigated to gets nothing.
    frame.contentWindow.postMessage({ type: 'myagent-extension', tools: TOOLS }, serverOrigin, [channel.port2]);
}

// The chat says it is ready at every load of its page.
window.addEventListener('message', event => {
    if (event.source === frame.contentWindow && event.origin === serverOrigin && event.data?.type === 'myagent-ready') lendTools();
});

const picker = document.getElementById('servers');
picker.setAttribute('aria-label', chrome.i18n.getMessage('switchLabel'));
picker.addEventListener('change', () => chrome.storage.local.set({ server: picker.value }));

/** The panel's own chat: the slot it names in the chat's address, so opening
 *  the panel never takes the conversation in a MyAgent tab with it. Generated
 *  once and kept, so the panel carries on where it left off between openings;
 *  two browsers are two chats. The charset is what the server accepts for a
 *  slot (app/ids.py). One promise, so two calls before the first write cannot
 *  mint two names and leave a chat behind. */
let slotPending = null;
function chatSlot() {
    slotPending ??= (async () => {
        const { slot } = await chrome.storage.local.get('slot');
        if (slot) return slot;
        const made = 'panel-' + [...crypto.getRandomValues(new Uint32Array(2))]
            .map(part => part.toString(36)).join('');
        await chrome.storage.local.set({ slot: made });
        return made;
    })();
    return slotPending;
}

async function openChat() {
    const { server, servers } = await savedServers();
    picker.hidden = servers.length < 2;
    picker.replaceChildren(...servers.map(address => new Option(shortAddress(address), address, false, address === server)));
    const chat = server.replace(/\/+$/, '') + '/#/chat?slot=' + encodeURIComponent(await chatSlot());
    // Only the list changed: the chat in the frame goes on.
    if (frame.src === chat) return;
    serverOrigin = new URL(server).origin;
    frame.src = chat;
}

chrome.storage.onChanged.addListener(changes => {
    if (changes.server || changes.servers) openChat();
});
openChat();
