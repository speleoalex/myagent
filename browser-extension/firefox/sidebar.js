'use strict';
/* Firefox has one sidebar for each window, not a panel for each tab: a panel
 * set for a tab (sidebarAction.setPanel) is loaded again at every change of
 * tab, and an answer in progress would lose its tools. So the sidebar holds a
 * frame of sidepanel.html for each tab it was opened on and shows the one of
 * the tab in front: the others go on working, as Chrome's panels do. */
const WEB_SITES = { origins: ['<all_urls>'] };
const openButton = document.getElementById('open');
const allowButton = document.getElementById('allow');
openButton.textContent = chrome.i18n.getMessage('open');
allowButton.textContent = chrome.i18n.getMessage('allowSites');

const panels = new Map();
let shownTab;

function show(tabId) {
    shownTab = tabId;
    for (const [id, panel] of panels) panel.hidden = id !== tabId;
    openButton.hidden = panels.has(tabId);
}

function openPanel(tabId) {
    if (!panels.has(tabId)) {
        const panel = document.createElement('iframe');
        panel.title = 'MyAgent';
        // Passed on to the chat's frame, as sidepanel.html does.
        panel.allow = 'microphone; camera; geolocation; display-capture; clipboard-write';
        panel.src = 'sidepanel.html?tab=' + tabId;
        panels.set(tabId, panel);
        document.body.append(panel);
    }
    show(tabId);
}

function closePanel(tabId) {
    panels.get(tabId)?.remove();
    panels.delete(tabId);
    if (tabId === shownTab) show(tabId);
}

const showAllow = async () => { allowButton.hidden = await chrome.permissions.contains(WEB_SITES); };

async function start() {
    const [{ id, windowId }] = await chrome.tabs.query({ active: true, currentWindow: true });
    chrome.tabs.onActivated.addListener(active => { if (active.windowId === windowId) show(active.tabId); });
    chrome.tabs.onRemoved.addListener(closePanel);
    // Moved to another window: that window's sidebar is another document.
    chrome.tabs.onDetached.addListener(closePanel);
    chrome.runtime.onMessage.addListener(async ({ openPanel: tabId }) => {
        if (tabId && (await chrome.tabs.get(tabId)).windowId === windowId) openPanel(tabId);
    });
    openPanel(id);
}

openButton.addEventListener('click', () => openPanel(shownTab));
allowButton.addEventListener('click', () => chrome.permissions.request(WEB_SITES));
chrome.permissions.onAdded.addListener(showAllow);
chrome.permissions.onRemoved.addListener(showAllow);
showAllow();
start();
