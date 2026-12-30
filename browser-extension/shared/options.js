'use strict';
/* The addresses of MyAgent: added, chosen, removed. Choosing one is saved at
 * once: the side panel follows, and this page follows the panel's list. */
const text = key => chrome.i18n.getMessage(key);
for (const node of document.querySelectorAll('[data-i18n]')) node.textContent = text(node.dataset.i18n);

const list = document.getElementById('servers');
const input = document.getElementById('server');
const status = document.getElementById('status');

async function save(servers, server = SERVER_DEFAULT) {
    await chrome.storage.local.set({ servers, server });
    status.textContent = text('saved');
}

async function show() {
    const { server, servers } = await savedServers();
    list.replaceChildren(...servers.map(address => {
        const choose = Object.assign(document.createElement('input'),
            { type: 'radio', name: 'server', checked: address === server });
        choose.addEventListener('change', () => save(servers, address));
        const label = document.createElement('label');
        label.append(choose, shortAddress(address));
        const remove = Object.assign(document.createElement('button'), { type: 'button', textContent: text('remove') });
        remove.addEventListener('click', () => {
            const rest = servers.filter(each => each !== address);
            save(rest, address === server ? rest[0] : server);
        });
        const row = document.createElement('li');
        row.append(label, remove);
        return row;
    }));
}

// A form, so that Enter in the field adds as the button does.
document.getElementById('add').addEventListener('submit', async event => {
    event.preventDefault();
    let url = null;
    try {
        url = new URL(input.value.trim());
    } catch { /* told below */ }
    if (!url || (url.protocol !== 'http:' && url.protocol !== 'https:')) {
        status.textContent = text('badAddress');
        return;
    }
    const address = url.href.replace(/\/+$/, '');
    const { servers } = await savedServers();
    input.value = '';
    // Added means wanted now: it becomes the one in use.
    save(servers.includes(address) ? servers : [...servers, address], address);
});

chrome.storage.onChanged.addListener(show);
show();
