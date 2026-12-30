'use strict';
/* The settings: the addresses of MyAgent, and the one the side panel opens.
 * Read by the side panel and the options page. */
const SERVER_DEFAULT = 'http://127.0.0.1:8888';

/** The saved instances and the one in use. Version 0.1.0 kept only
 *  `server`: alone, it is the whole list. */
async function savedServers() {
    const { server = SERVER_DEFAULT, servers } = await chrome.storage.local.get(['server', 'servers']);
    return { server, servers: servers?.length ? servers : [server] };
}

/** An address as a person tells it from the others: without its scheme. */
const shortAddress = address => address.replace(/^https?:\/\//, '');
