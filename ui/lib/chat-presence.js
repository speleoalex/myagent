'use strict';
/* The chat page's line to the server (server/app/routers/presence.py): it
 * hears that another device started a turn in this chat or opened another
 * one, and gets the calls to the tools this page lends. It opens again by itself, and losing it is no news for the user: the
 * page works without, and whether the server is there is the requests' to say.
 */

/** Names this page to the server, so that it is not told what it did itself. */
const PAGE_ID = Array.from(crypto.getRandomValues(new Uint8Array(8)), byte => byte.toString(16).padStart(2, '0')).join('');

/** The close code of a wrong key: trying again would not help. */
const PRESENCE_WRONG_KEY = 4401;

/** @typedef {Object} PresenceEvent
 *  @property {'state' | 'changed' | 'slots' | 'lent' | 'device_call'} type
 *  @property {string} [chat] the chat the slot holds
 *  @property {string} [updated_at] `state` only
 *  @property {boolean} [active] `state` only: a turn is running there
 *  @property {string[]} [lent] `state` and `lent`: the tools other pages lend to the turns of this one
 *  @property {object} [data] `device_call`: as on the turn's stream */

/** @param {string} slot
 *  @param {(event: PresenceEvent) => void} onEvent
 *  @returns {{ readonly open: boolean, hello: () => void, close: () => void }} `hello` tells what is lent now */
function chatPresence(slot, onEvent) {
    /** @type {WebSocket | null} */
    let socket = null;
    let delay = 1000, closed = false;
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let retry;
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let silence;

    const hello = () => {
        if (socket?.readyState !== WebSocket.OPEN) return;
        socket.send(JSON.stringify({ type: 'hello', key: App.apiKey || '', slot, page: PAGE_ID, device: DeviceTools.lending() }));
    };
    const connect = () => {
        clearTimeout(retry);
        const address = new URL(App.apiUrl('/chat/presence'), location.href);
        address.protocol = address.protocol.replace('http', 'ws');
        const mine = socket = new WebSocket(address);
        mine.onopen = hello;
        mine.onmessage = event => {
            clearTimeout(silence);
            delay = 1000;
            if (socket === mine) onEvent(JSON.parse(event.data));
        };
        mine.onclose = event => {
            if (socket !== mine) return;
            socket = null;
            if (closed || event.code === PRESENCE_WRONG_KEY) return;
            retry = setTimeout(connect, delay);
            delay = Math.min(delay * 2, 30000);
        };
    };
    const reconnect = () => {
        const old = socket;
        socket = null;
        old?.close();
        connect();
    };
    // A phone back from sleep: what happened meanwhile, and whether the line
    // is still there, which the browser may not know yet.
    const shown = () => {
        if (document.hidden) return;
        if (socket?.readyState !== WebSocket.OPEN) return reconnect();
        hello();
        clearTimeout(silence);
        silence = setTimeout(reconnect, 5000);
    };
    document.addEventListener('visibilitychange', shown);
    connect();
    return {
        hello,
        get open() {
            return socket?.readyState === WebSocket.OPEN;
        },
        close() {
            closed = true;
            clearTimeout(retry);
            clearTimeout(silence);
            document.removeEventListener('visibilitychange', shown);
            socket?.close();
        },
    };
}
