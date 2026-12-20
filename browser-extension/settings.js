'use strict';
/* The one setting: where MyAgent answers. Read by the side panel and the
 * options page. */
const SERVER_DEFAULT = 'http://127.0.0.1:8888';

async function savedServer() {
    return (await chrome.storage.local.get({ server: SERVER_DEFAULT })).server;
}
