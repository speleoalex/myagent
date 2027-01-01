'use strict';
/* MyAgent's chat in editor tabs. Each tab frames the web UI (chat.html) and has
 * a chat of its OWN on the server, named by its slot
 * (server/app/routers/chat_scope.py), so several go on at the same time.
 */
const vscode = require('vscode');
const crypto = require('crypto');
const fs = require('fs');
const os = require('os');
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

/** Whether that address is this machine, the one the project's files are on. On
 *  another one the same path could be another project. */
function isThisMachine(address) {
    const host = address.hostname.replace(/^\[|\]$/g, '').toLowerCase();
    return host === 'localhost' || host === '::1' || host.startsWith('127.') || host === os.hostname().toLowerCase()
        || Object.values(os.networkInterfaces()).flat().some(each => each.address === host);
}

/** The folder a new chat is about: '' with none open, null when the user was
 *  asked which one and did not say. */
async function projectFolder() {
    const folders = vscode.workspace.workspaceFolders || [];
    const chosen = folders.length > 1 ? await vscode.window.showWorkspaceFolderPick() : folders[0];
    return chosen ? chosen.uri.fsPath : folders.length > 1 ? null : '';
}

/** What goes in the message box for a file, or for the lines selected in it.
 *  "lines 3-8" is how file_read takes them; after a colon it finds no file. */
function reference(file, selection) {
    const name = /[\s"'\\]/.test(file) ? '"' + file.replace(/["\\]/g, '\\$&') + '"' : file;
    if (!selection || selection.isEmpty) return name;
    // A selection of whole lines ends at the start of the next one.
    const last = selection.end.character === 0 ? selection.end.line : selection.end.line + 1;
    const first = selection.start.line + 1;
    return `${name} (${last > first ? `lines ${first}-${last}` : `line ${first}`})`;
}

/** The project's files with changes not saved yet. */
async function saveProject() {
    const changed = vscode.workspace.textDocuments.filter(
        each => each.isDirty && !each.isUntitled && vscode.workspace.getWorkspaceFolder(each.uri));
    await Promise.all(changed.map(each => each.save()));
}

class Chats {
    constructor(context) {
        this.context = context;
        this.state = context.workspaceState;
        this.template = fs.readFileSync(path.join(context.extensionPath, 'chat.html'), 'utf8');
        /** @type {Map<vscode.WebviewPanel, {slot: string, fresh: boolean, folder: string}>} */
        this.panels = new Map();
        /** The chat used last: where the selection goes.
         *  @type {vscode.WebviewPanel | null} */
        this.last = null;
        // VS Code restores a tab only when it is shown: until then OPEN alone
        // knows its slot. With no tab at all, what OPEN says is left over.
        const restoring = vscode.window.tabGroups.all.some(group => group.tabs.some(
            tab => tab.input instanceof vscode.TabInputWebview && tab.input.viewType.endsWith(VIEW_TYPE)));
        if (!restoring) this.state.update(OPEN, []);
    }

    /** @param {vscode.ViewColumn} column
     *  @returns {Promise<vscode.WebviewPanel | null>} null: the user gave up */
    async create(column) {
        const folder = await projectFolder();
        if (folder === null) return null;
        const open = this.state.get(OPEN, []);
        const slots = this.state.get(SLOTS, []);
        let slot = slots.find(each => !open.includes(each));
        if (!slot) {
            slot = 'vscode-' + crypto.randomBytes(8).toString('hex');
            this.state.update(SLOTS, [...slots, slot]);
        }
        const panel = vscode.window.createWebviewPanel(VIEW_TYPE, 'MyAgent', column, { retainContextWhenHidden: true });
        await this.show(panel, { slot, fresh: true, folder });
        return panel;
    }

    /** Write in the message box of the chat used last, or of a new one. */
    async insert(text) {
        const panel = this.last || await this.create(vscode.ViewColumn.Beside);
        if (!panel) return;
        panel.reveal();
        panel.webview.postMessage({ type: 'insert', text });
    }

    icon(name) {
        return vscode.Uri.joinPath(this.context.extensionUri, name);
    }

    /** The title and the icon of the tab, from what the chat says of itself. */
    status(panel, chat, { title, busy }) {
        // Every tab is about this project: its name would hide what differs
        // (title_from, in server/app/storage/sessions.py, writes it so).
        const project = `/project ${path.basename(chat.folder)} `;
        panel.title = (title.startsWith(project) ? title.slice(project.length) : title) || 'MyAgent';
        if (chat.busy && !busy && !panel.active) chat.unread = true;
        chat.busy = busy;
        this.drawIcon(panel, chat);
    }

    drawIcon(panel, chat) {
        panel.iconPath = this.icon(chat.busy ? 'icon-busy.png' : chat.unread ? 'icon-unread.png' : 'icon.png');
    }

    /** @param {vscode.WebviewPanel} panel
     *  @param {{slot: string, fresh: boolean, folder: string}} chat `fresh`: still to be started empty */
    async show(panel, chat) {
        this.last = panel;
        this.panels.set(panel, chat);
        this.state.update(OPEN, [...new Set([...this.state.get(OPEN, []), chat.slot])]);
        this.drawIcon(panel, chat);
        panel.webview.options = { enableScripts: true, localResourceRoots: [] };
        panel.onDidChangeViewState(() => {
            if (!panel.active) return;
            this.last = panel;
            chat.unread = false;
            this.drawIcon(panel, chat);
        });
        panel.onDidDispose(() => {
            this.panels.delete(panel);
            if (this.last === panel) this.last = [...this.panels.keys()].pop() || null;
            this.state.update(OPEN, this.state.get(OPEN, []).filter(each => each !== chat.slot));
        });
        panel.webview.onDidReceiveMessage(async message => {
            if (message.type === 'myagent-status') this.status(panel, chat, message);
            if (message.type === 'myagent-save') {
                // A file that cannot be saved: VS Code says so, the message goes.
                await saveProject().catch(() => null);
                panel.webview.postMessage({ type: 'saved' });
            }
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
                chat: { slot: chat.slot, fresh: chat.fresh, folder: chat.folder },
                reachable: !!address && isThisMachine(address),
                origin: reached?.origin,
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
        // From the file list it comes with the file, from the editor the
        // selection counts.
        vscode.commands.registerCommand('myagent.addToChat', uri => {
            const editor = vscode.window.activeTextEditor;
            const edited = editor && (!uri || editor.document.uri.toString() === uri.toString());
            const file = uri || editor?.document.uri;
            if (file && file.scheme !== 'untitled') chats.insert(reference(file.fsPath, edited ? editor.selection : null));
        }),
        vscode.window.registerWebviewPanelSerializer(VIEW_TYPE, {
            async deserializeWebviewPanel(panel, chat) {
                // A tab closed before its page ran left nothing to go back to.
                if (!chat?.slot) return panel.dispose();
                await chats.show(panel, { slot: chat.slot, fresh: chat.fresh === true, folder: chat.folder ?? vscode.workspace.workspaceFolders?.[0]?.uri.fsPath ?? '' });
            },
        }),
        vscode.workspace.onDidChangeConfiguration(event => {
            if (event.affectsConfiguration('myagent.server')) chats.renderAll();
        }),
    );
}

module.exports = { activate };
