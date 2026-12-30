'use strict';
/* The toolbar button opens a side panel that belongs to the tab it was clicked
 * on: Chrome hides it on the other tabs, and it is back with its tab.
 *
 * There is no panel for every tab (no `side_panel` in the manifest), so the
 * first click on a tab arrives here. Once the tab has its panel, the click is
 * Chrome's own and opens or closes it. */
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });

chrome.action.onClicked.addListener(({ id: tabId }) => {
    // Not awaited: open() is allowed only while the click is being handled.
    chrome.sidePanel.setOptions({ tabId, path: 'sidepanel.html?tab=' + tabId, enabled: true });
    chrome.sidePanel.open({ tabId });
});
