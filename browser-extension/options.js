'use strict';
/* The address of MyAgent, the page the side panel opens. */
const text = key => chrome.i18n.getMessage(key);
for (const node of document.querySelectorAll('[data-i18n]')) node.textContent = text(node.dataset.i18n);

const input = document.getElementById('server');
const status = document.getElementById('status');
savedServer().then(server => { input.value = server; });

document.getElementById('save').addEventListener('click', async () => {
    let url = null;
    try {
        url = new URL(input.value.trim());
    } catch { /* told below */ }
    if (!url || (url.protocol !== 'http:' && url.protocol !== 'https:')) {
        status.textContent = text('badAddress');
        return;
    }
    await chrome.storage.local.set({ server: url.href.replace(/\/+$/, '') });
    status.textContent = text('saved');
});
