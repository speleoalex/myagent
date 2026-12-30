'use strict';
/* The side panel: MyAgent's chat in a frame, and the tools of the user's tab
 * it lends that chat. The chat declares them with its messages like its own
 * device tools (ui/lib/device-tools.js); a call comes back here through the
 * MessagePort handed over at the handshake and runs on the tab: chrome.tabs
 * opens and captures, page.js reads, clicks and writes.
 *
 * Each tab has a panel of its own (chrome/background.js, firefox/sidebar.js),
 * and the agent stays on it.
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

// chrome:// and about:, the extension stores, a PDF viewer: what browsers keep
// extensions out of.
const CLOSED = 'the browser does not let extensions into this page';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// The tab this panel belongs to: the agent works there, also
// while the user looks at another one.
const TAB_ID = Number(new URLSearchParams(location.search).get('tab'));
const ownTab = () => chrome.tabs.get(TAB_ID).catch(() => null);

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
        // The only signs of a page that did not load: Chrome's own text, and
        // the icon of Firefox's error pages.
        if (/error page/i.test(error.message) || tab.favIconUrl?.startsWith('chrome://global/')) return { error: 'the page did not load: ' + tab.url };
        return { error: CLOSED };
    }
}

/** The page after an action, once it has loaded: the agent reads what it
 *  did. `before` is the address the tab showed until then. */
async function pageAfter(before) {
    await sleep(500);
    let tab, page;
    // Twice: a redirect takes the page away while it is being read.
    for (let attempt = 0; attempt < 2; attempt++) {
        tab = await ownTab();
        let now = tab;
        for (const end = Date.now() + LOAD_TIMEOUT; now && Date.now() < end; await sleep(250)) {
            now = await chrome.tabs.get(tab.id).catch(() => null);
            if (!now || now.status === 'complete') break;
        }
        // The address has not answered and the tab still shows the page
        // before: read as it was, that page came back as OK.
        if (now?.pendingUrl) return { error: `no answer from ${now.pendingUrl}: the tab still shows ${now.url}` };
        // Firefox has no pendingUrl: still loading, on the address of before.
        if (chrome.sidebarAction && now?.status === 'loading' && now.url === before) {
            return { error: `no answer: the tab still shows ${now.url}` };
        }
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
        const tab = await ownTab();
        if (!tab) return { error: 'no page is open' };
        await chrome.tabs.update(tab.id, { url: address });
        return pageAfter(tab.url);
    },
    async go_back() {
        const tab = await ownTab();
        if (!tab) return { error: 'no page is open' };
        try {
            await chrome.tabs.goBack(tab.id);
        } catch {
            return { error: 'no page before this one' };
        }
        return pageAfter(tab.url);
    },
    read_page: async args => inPage(await ownTab(), 'read', args),
    async click(args) {
        const tab = await ownTab();
        const done = await inPage(tab, 'click', args);
        if (done.error || done.result) return done;
        // A link meant for a new tab: opened in this one, where the agent is.
        if (done.open) await chrome.tabs.update(tab.id, { url: done.open });
        return pageAfter(tab.url);
    },
    async type_text(args) {
        const tab = await ownTab();
        const done = await inPage(tab, 'type', args);
        return done.error || !(args.submit === true || args.submit === 'true') ? done : pageAfter(tab.url);
    },
    async look_at_page() {
        const tab = await ownTab();
        if (!tab) return { error: 'no page is open' };
        try {
            const picture = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'jpeg', quality: 85 });
            // The browser takes the tab on show, whichever it is. Asked after the
            // picture: a tab changed in the meantime must not leave with it.
            if (!(await ownTab())?.active) return { error: 'the user is on another tab, no picture: use read_page' };
            return { image: await scaled(picture) };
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

// The chat says it is ready at every load of its page. Only then has it been
// asked for an empty chat: with the server down, the next opening asks again.
window.addEventListener('message', event => {
    if (event.source !== frame.contentWindow || event.origin !== serverOrigin || event.data?.type !== 'myagent-ready') return;
    lendTools();
    tabChat(shownServer, { fresh: false });
});

const picker = document.getElementById('servers');
picker.setAttribute('aria-label', chrome.i18n.getMessage('switchLabel'));
// The instance picked here is this tab's alone, for as long as the browser runs.
// A tab that picked none follows the options page.
const PICKED = 'server-' + TAB_ID;
picker.addEventListener('change', () => chrome.storage.session.set({ [PICKED]: picker.value }));

// The server the frame shows.
let shownServer = '';

/** This tab's chat on that server: the slot named in the chat's address, and
 *  whether it is still to be started. A tab starts on an empty chat and keeps
 *  it. It takes over a slot no open tab holds, whose chat goes to the history:
 *  a new name for every tab would leave the server an active chat for each tab
 *  there ever was. The charset is what the server accepts (app/ids.py).
 *  Locked: two panels opening together must not take the same slot. */
function tabChat(server, change = {}) {
    return navigator.locks.request('slots', async () => {
        const { slots = [] } = await chrome.storage.local.get('slots');
        // Tab ids last as long as the browser runs, and so does this.
        const { chats = {} } = await chrome.storage.session.get('chats');
        const open = new Set((await chrome.tabs.query({})).map(tab => String(tab.id)));
        const held = Object.fromEntries(Object.entries(chats).filter(([key]) => open.has(key.split(' ')[0])));
        const key = TAB_ID + ' ' + server;
        let chat = held[key];
        if (!chat) {
            const taken = new Set(Object.values(held).map(each => each.slot));
            let slot = slots.find(each => !taken.has(each));
            if (!slot) {
                slot = 'panel-' + [...crypto.getRandomValues(new Uint32Array(2))].map(part => part.toString(36)).join('');
                await chrome.storage.local.set({ slots: [...slots, slot] });
            }
            chat = { slot, fresh: true };
        }
        held[key] = { ...chat, ...change };
        await chrome.storage.session.set({ chats: held });
        return held[key];
    });
}

async function openChat() {
    const { server: chosen, servers } = await savedServers();
    const { [PICKED]: picked } = await chrome.storage.session.get(PICKED);
    // One removed from the options since is no longer there to open.
    const server = servers.includes(picked) ? picked : chosen;
    picker.hidden = servers.length < 2;
    picker.replaceChildren(...servers.map(address => new Option(shortAddress(address), address, false, address === server)));
    // Only the list changed: the chat in the frame goes on.
    if (server === shownServer) return;
    shownServer = server;
    const { slot, fresh } = await tabChat(server);
    serverOrigin = new URL(server).origin;
    frame.src = server.replace(/\/+$/, '') + '/#/chat?slot=' + encodeURIComponent(slot) + (fresh ? '&fresh=1' : '');
}

chrome.storage.onChanged.addListener(changes => {
    if (changes.server || changes.servers || changes[PICKED]) openChat();
});
openChat();
