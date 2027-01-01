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
const { TOOLS, followEditor, runTool, selectedLines } = require('./editor');

const VIEW_TYPE = 'myagent.chat';
// The slots this project's tabs have used, and those of the tabs open now. A new
// tab takes a free one, whose chat goes to the history: a new name every time
// would leave the server an active chat for each tab there ever was. Kept per
// workspace: a folder is open in one window only, so no two windows compete.
const SLOTS = 'slots';
const OPEN = 'openSlots';
// The tab's buttons the chat itself answers to (ui/pages/chat.js, VSCode.commands).
const CHAT_COMMANDS = ['history', 'temporaryChat', 'exportChat'];

/** An address in the settings, or null when it is not a web address.
 *  @param {'server' | 'publicUrl'} setting */
function savedAddress(setting) {
    try {
        const url = new URL(vscode.workspace.getConfiguration('myagent').get(setting).trim());
        return url.protocol === 'http:' || url.protocol === 'https:' ? url : null;
    } catch {
        return null;
    }
}

const hostOf = address => address.hostname.replace(/^\[|\]$/g, '').toLowerCase();
const isLoopback = address => /^(localhost|::1|127\..*)$/.test(hostOf(address));

/** Whether that address is this machine, the one the project's files are on. On
 *  another one the same path could be another project. */
function isThisMachine(address) {
    const host = hostOf(address);
    return isLoopback(address) || host === os.hostname().toLowerCase()
        || Object.values(os.networkInterfaces()).flat().some(each => each.address === host);
}

/** One of MyAgent's pages, in the browser.
 *  @param {string} page its address after the server's, from the # on */
function openPage(page) {
    const address = savedAddress('server');
    // A string, not a Uri: that one would encode the "?" and "=" after the #.
    if (address && page.startsWith('#/')) vscode.env.openExternal(address.href.replace(/\/*$/, '/') + page);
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
    return `${name} (${selectedLines(selection)})`;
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
        const slot = this.freeSlot();
        const panel = vscode.window.createWebviewPanel(VIEW_TYPE, 'MyAgent', column, { retainContextWhenHidden: true });
        await this.show(panel, { slot, fresh: true, folder });
        return panel;
    }

    /** @param {string[]} [visited] those another device turned out to be on */
    freeSlot(visited = []) {
        const taken = [...this.state.get(OPEN, []), ...visited];
        const slots = this.state.get(SLOTS, []);
        let slot = slots.find(each => !taken.includes(each));
        if (!slot) {
            slot = 'vscode-' + crypto.randomBytes(8).toString('hex');
            this.state.update(SLOTS, [...slots, slot]);
        }
        return slot;
    }

    /** The chat this tab was to take over is open on another device. */
    changeSlot(panel, chat) {
        const left = chat.slot;
        chat.visited = [...chat.visited || [], left];
        chat.slot = this.freeSlot(chat.visited);
        chat.fresh = true;
        this.state.update(OPEN, [...this.state.get(OPEN, []).filter(each => each !== left), chat.slot]);
        panel.webview.postMessage({ type: 'slot', slot: chat.slot });
    }

    /** Copy the address that opens the chat used last on another device, as a
     *  guest: both follow it, and the turn goes on with VS Code closed. */
    async copyLink() {
        const chat = this.panels.get(this.last);
        if (!chat) return vscode.window.showInformationMessage(vscode.l10n.t('Open a MyAgent chat first.'));
        // 127.0.0.1 on a phone is the phone.
        const server = savedAddress('server');
        const base = savedAddress('publicUrl') || (server && !isLoopback(server) ? server : null);
        if (!base) {
            const settings = vscode.l10n.t('Open the settings');
            const chosen = await vscode.window.showWarningMessage(
                vscode.l10n.t('Write in the settings the address another device opens MyAgent at: 127.0.0.1 is only this computer.'), settings);
            if (chosen) vscode.commands.executeCommand('workbench.action.openSettings', 'myagent.publicUrl');
            return;
        }
        await vscode.env.clipboard.writeText(`${base.href.replace(/\/*$/, '/')}#/chat?slot=${encodeURIComponent(chat.slot)}&guest=1`);
        vscode.window.showInformationMessage(vscode.l10n.t('Link copied: open it on the other device to follow this chat there.'));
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
        const project = `/project ${path.basename(chat.folder)}`;
        panel.title = (title.startsWith(project) ? title.slice(project.length).trim() : title) || 'MyAgent';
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
            if (message.type === 'myagent-open') openPage(String(message.page));
            if (message.type === 'myagent-visited') this.changeSlot(panel, chat);
            if (message.type === 'myagent-call') {
                const answer = await (message.name === 'save' ? saveProject() : runTool(message.name, message.args, chat.folder))
                    // A file that cannot be saved: VS Code says so, the message goes.
                    .catch(error => ({ error: error.message || String(error) }));
                panel.webview.postMessage({ type: 'answer', id: message.id, answer });
            }
            if (message.type === 'started') chat.fresh = false;
            if (message.type === 'settings') vscode.commands.executeCommand('workbench.action.openSettings', 'myagent.server');
        });
        await this.render(panel);
    }

    async render(panel) {
        const chat = this.panels.get(panel);
        const address = savedAddress('server');
        // On a remote (SSH) this runs THERE, and 127.0.0.1 is that machine:
        // VS Code forwards the port and says where it is on this one.
        const reached = address && new URL((await vscode.env.asExternalUri(vscode.Uri.parse(address.href))).toString(true));
        if (!this.panels.has(panel)) return;    // closed meanwhile
        const values = {
            nonce: crypto.randomBytes(16).toString('hex'),
            origin: reached ? reached.origin : "'none'",
            config: JSON.stringify({
                chat: { slot: chat.slot, fresh: chat.fresh, folder: chat.folder },
                tools: TOOLS,
                reachable: !!address && isThisMachine(address),
                origin: reached?.origin,
                title: vscode.l10n.t('MyAgent chat'),
                page: reached && reached.href.replace(/\/*$/, '/'),
                failed: address
                    ? vscode.l10n.t('MyAgent does not answer at {0}. It may be off, or too old to be shown in VS Code: update it.', address.href)
                    : vscode.l10n.t('The MyAgent address in the settings is not a web address (http:// or https://).'),
            }).replace(/</g, '\\u003c'),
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
    followEditor(context);
    const button = vscode.window.createStatusBarItem('myagent.newChat', vscode.StatusBarAlignment.Right);
    button.name = 'MyAgent';
    button.text = '$(comment-discussion) MyAgent';
    button.tooltip = vscode.l10n.t('New MyAgent chat');
    button.command = 'myagent.newChat';
    button.show();
    context.subscriptions.push(
        button,
        vscode.commands.registerCommand('myagent.newChat', () => chats.create(vscode.ViewColumn.Active)),
        vscode.commands.registerCommand('myagent.copyLink', () => chats.copyLink()),
        vscode.commands.registerCommand('myagent.configure', () => openPage('#/settings')),
        ...CHAT_COMMANDS.map(name => vscode.commands.registerCommand('myagent.' + name,
            () => chats.last?.webview.postMessage({ type: 'command', name }))),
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
