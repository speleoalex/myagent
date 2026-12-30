'use strict';
/* The toolbar button opens the sidebar, which starts on the tab in front. One
 * already open is told the tab, to give it a panel (sidebar.js). */
chrome.action.onClicked.addListener(({ id: tabId }) => {
    // Not awaited: open() is allowed only while the click is being handled.
    chrome.sidebarAction.open();
    // Nobody listens while the sidebar is closed.
    chrome.runtime.sendMessage({ openPanel: tabId }).catch(() => null);
});
