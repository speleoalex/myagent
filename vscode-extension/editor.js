'use strict';
/* What only the editor knows, as tools of the chat's turn: the chat declares
 * them with its messages like its other device tools (ui/lib/device-tools.js),
 * and a call comes back here. They read, and change nothing: the agents have
 * the server's tools for that.
 *
 * The descriptions and the answers are what the MODEL reads: English and minimal.
 */
const vscode = require('vscode');
const path = require('path');

const TOOLS = [
    {
        name: 'editor_selection',
        description: 'The file the user has open in VS Code and the text selected in it.',
        parameters: { type: 'object', properties: {} },
    },
    {
        name: 'editor_problems',
        description: 'The errors and warnings VS Code shows in a file, or in all the files it has checked.',
        parameters: { type: 'object', properties: { path: { type: 'string', description: 'the file; none for all' } } },
    },
];

// The server cuts an answer at 4000 characters (RESULT_LIMIT in
// server/app/engine/device_tools.py) without a word: cut here, it is said.
const ROOM = 3600;
// A file just opened, or just changed on the disk, is checked in a while and in
// more than one go: read once nothing has changed for QUIET. Nothing at all may
// mean a clean file or a checker still starting, as when the file was not open.
const QUIET = 1500;
const AT_LEAST = 2500;
const AT_MOST = 10000;

const SEVERITY = ['error', 'warning'];
const isFile = document => document.uri.scheme === 'file' || document.uri.scheme === 'vscode-remote';

/** The editor used last. With the cursor in the chat none is active.
 *  @type {vscode.TextEditor | undefined} */
let lastEditor;

/** @param {vscode.ExtensionContext} context */
function followEditor(context) {
    const follow = editor => {
        if (editor && isFile(editor.document)) lastEditor = editor;
    };
    vscode.window.visibleTextEditors.forEach(follow);
    follow(vscode.window.activeTextEditor);
    context.subscriptions.push(vscode.window.onDidChangeActiveTextEditor(follow));
}

/** The lines a selection covers, from 1, as file_read takes them. One of whole
 *  lines ends at the start of the next.
 *  @param {vscode.Selection} selection */
function selectedLines(selection) {
    const first = selection.start.line + 1;
    const last = selection.end.character === 0 && !selection.isEmpty ? selection.end.line : selection.end.line + 1;
    return last > first ? `lines ${first}-${last}` : `line ${first}`;
}

function selection() {
    if (!lastEditor || lastEditor.document.isClosed) return { error: 'no file is open' };
    const { document, selection: selected } = lastEditor;
    if (selected.isEmpty) return { result: `${document.uri.fsPath}\nNothing selected, the cursor is at ${selectedLines(selected)}.` };
    const text = document.getText(selected);
    return {
        result: `${document.uri.fsPath} (${selectedLines(selected)})\n` + text.slice(0, ROOM)
            + (text.length > ROOM ? '\n(cut: read the rest with file_read)' : ''),
    };
}

const hasTab = uri => vscode.window.tabGroups.all.some(group => group.tabs.some(
    tab => tab.input instanceof vscode.TabInputText && tab.input.uri.toString() === uri.toString()));

/** Wait until the problems of that file stand still.
 *  @param {vscode.Uri} uri
 *  @param {boolean} justOpened */
function checked(uri, justOpened) {
    return new Promise(resolve => {
        const started = Date.now();
        let changed = justOpened ? started + AT_MOST : started;
        const listener = vscode.languages.onDidChangeDiagnostics(event => {
            if (event.uris.some(each => each.toString() === uri.toString())) changed = Date.now();
        });
        const timer = setInterval(() => {
            const now = Date.now();
            if (now - started < AT_MOST && (now - started < AT_LEAST || now - changed < QUIET)) return;
            clearInterval(timer);
            listener.dispose();
            resolve();
        }, 200);
    });
}

/** @param {{ path?: string }} args
 *  @param {string} folder what a relative path starts from */
async function problems(args, folder) {
    let found;
    const asked = String(args.path || '').trim();
    if (asked) {
        const uri = vscode.Uri.file(path.resolve(folder || '/', asked));
        try {
            await vscode.workspace.openTextDocument(uri);
        } catch {
            return { error: `cannot open ${uri.fsPath}` };
        }
        // Some checkers (TypeScript's) skip a file with no tab, and its errors
        // would read as none: it gets one, behind the chat.
        const open = hasTab(uri);
        if (!open) await vscode.commands.executeCommand('vscode.open', uri, { background: true, preserveFocus: true, preview: false });
        await checked(uri, !open);
        found = [[uri, vscode.languages.getDiagnostics(uri)]];
    } else {
        found = vscode.languages.getDiagnostics();
    }
    const rows = found.flatMap(([uri, all]) => all.filter(each => each.severity < SEVERITY.length)
        .map(each => ({ file: uri.fsPath, line: each.range.start.line + 1, severity: each.severity, text: each.message.replace(/\s+/g, ' ') })));
    const where = asked ? found[0][0].fsPath : 'the files VS Code has checked';
    if (!rows.length) return { result: `VS Code shows no errors or warnings in ${where}.` };
    // Errors first: they are what is cut last.
    rows.sort((a, b) => a.severity - b.severity || a.file.localeCompare(b.file) || a.line - b.line);
    const counts = SEVERITY.map((name, severity) => {
        const count = rows.filter(row => row.severity === severity).length;
        return `${count} ${name}${count === 1 ? '' : 's'}`;
    }).join(', ');
    let text = `${counts} in ${where}.`;
    for (const [index, row] of rows.entries()) {
        const line = `\n${asked ? '' : row.file + ' '}line ${row.line}: ${SEVERITY[row.severity]}: ${row.text}`;
        if (text.length + line.length > ROOM) {
            text += `\n(${rows.length - index} more not shown)`;
            break;
        }
        text += line;
    }
    return { result: text };
}

/** Answers `{result}` or `{error}`: the shape of POST /api/chat/device-result.
 *  @param {string} name
 *  @param {object} args
 *  @param {string} folder */
async function runTool(name, args, folder) {
    if (name === 'editor_selection') return selection();
    if (name === 'editor_problems') return problems(args || {}, folder);
    return { error: 'unknown tool' };
}

module.exports = { TOOLS, followEditor, runTool, selectedLines };
