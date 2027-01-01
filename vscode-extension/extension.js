'use strict';
/* MyAgent's chat in editor tabs. Each tab frames the web UI (chat.html) and has
 * a chat of its OWN on the server, named by its slot
 * (server/app/routers/chat_scope.py), so several go on at the same time.
 */
const vscode = require('vscode');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const VIEW_TYPE = 'myagent.chat';
// The slots this project's tabs have used, and those of the tabs open now. A new
// tab takes a free one, whose chat goes to the history: a new name every time
// would leave the server an active chat for each tab there ever was. Kept per
// workspace: a folder is open in one window only, so no two windows compete.
const SLOTS = 'slots';
const OPEN = 'openSlots';

/** The address in the settings, or null when it is not a web address. */
function serverAddress() {
    try {
        const url = new URL(vscode.workspace.getConfiguration('myagent').get('server').trim());
        return url.protocol === 'http:' || url.protocol === 'https:' ? url : null;
    } catch {
        return null;
    }
}

class Chats {
    constructor(context) {
        this.context = context;
        this.state = context.workspaceState;
        this.template = fs.readFileSync(path.join(context.extensionPath, 'chat.html'), 'utf8');
        /** @type {Map<vscode.WebviewPanel, {slot: string, fresh: boolean}>} */
        this.panels = new Map();
        // VS Code restores a tab only when it is shown: until then OPEN alone
        // knows its slot. With no tab at all, what OPEN says is left over.
        const restoring = vscode.window.tabGroups.all.some(group => group.tabs.some(
            tab => tab.input instanceof vscode.TabInputWebview && tab.input.viewType.endsWith(VIEW_TYPE)));
        if (!restoring) this.state.update(OPEN, []);
    }

    /** @param {vscode.ViewColumn} column */
    async create(column) {
        const open = this.state.get(OPEN, []);
        const slots = this.state.get(SLOTS, []);
        let slot = slots.find(each => !open.includes(each));
        if (!slot) {
            slot = 'vscode-' + crypto.randomBytes(8).toString('hex');
            this.state.update(SLOTS, [...slots, slot]);
        }
        const panel = vscode.window.createWebviewPanel(VIEW_TYPE, 'MyAgent', column, { retainContextWhenHidden: true });
        await this.show(panel, { slot, fresh: true });
    }

    /** @param {vscode.WebviewPanel} panel
     *  @param {{slot: string, fresh: boolean}} chat `fresh`: still to be started empty */
    async show(panel, chat) {
        this.panels.set(panel, chat);
        this.state.update(OPEN, [...new Set([...this.state.get(OPEN, []), chat.slot])]);
        panel.iconPath = vscode.Uri.joinPath(this.context.extensionUri, 'icon.png');
        panel.webview.options = { enableScripts: true, localResourceRoots: [] };
        panel.onDidDispose(() => {
            this.panels.delete(panel);
            this.state.update(OPEN, this.state.get(OPEN, []).filter(each => each !== chat.slot));
        });
        panel.webview.onDidReceiveMessage(message => {
            if (message.type === 'started') chat.fresh = false;
            if (message.type === 'settings') vscode.commands.executeCommand('workbench.action.openSettings', 'myagent.server');
        });
        await this.render(panel);
    }

    async render(panel) {
        const chat = this.panels.get(panel);
        const address = serverAddress();
        // On a remote (SSH) this runs THERE, and 127.0.0.1 is that machine:
        // VS Code forwards the port and says where it is on this one.
        const reached = address && new URL((await vscode.env.asExternalUri(vscode.Uri.parse(address.href))).toString(true));
        if (!this.panels.has(panel)) return;    // closed meanwhile
        const values = {
            nonce: crypto.randomBytes(16).toString('hex'),
            origin: reached ? reached.origin : "'none'",
            config: JSON.stringify({
                chat, origin: reached?.origin,
                page: reached && reached.href.replace(/\/*$/, '/'),
                failed: address
                    ? vscode.l10n.t('MyAgent does not answer at {0}. It may be off, or too old to be shown in VS Code: update it.', address.href)
                    : vscode.l10n.t('The MyAgent address in the settings is not a web address (http:// or https://).'),
            }).replace(/</g, '\\u003c'),
            title: vscode.l10n.t('MyAgent chat'),
            retry: vscode.l10n.t('Try again'),
            settings: vscode.l10n.t('Open the settings'),
        };
        panel.webview.html = this.template.replace(/\{\{(\w+)\}\}/g, (_, name) => values[name]);
    }

    renderAll() {
        for (const panel of this.panels.keys()) this.render(panel);
    }
}

function activate(context) {
    const chats = new Chats(context);
    const button = vscode.window.createStatusBarItem('myagent.newChat', vscode.StatusBarAlignment.Right);
    button.name = 'MyAgent';
    button.text = '$(comment-discussion) MyAgent';
    button.tooltip = vscode.l10n.t('New MyAgent chat');
    button.command = 'myagent.newChat';
    button.show();
    context.subscriptions.push(
        button,
        vscode.commands.registerCommand('myagent.newChat', () => chats.create(vscode.ViewColumn.Active)),
        vscode.window.registerWebviewPanelSerializer(VIEW_TYPE, {
            async deserializeWebviewPanel(panel, chat) {
                // A tab closed before its page ran left nothing to go back to.
                if (!chat?.slot) return panel.dispose();
                await chats.show(panel, { slot: chat.slot, fresh: chat.fresh === true });
            },
        }),
        vscode.workspace.onDidChangeConfiguration(event => {
            if (event.affectsConfiguration('myagent.server')) chats.renderAll();
        }),
    );
}

module.exports = { activate };
