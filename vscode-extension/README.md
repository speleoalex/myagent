# MyAgent for Visual Studio Code

The chat of your own [MyAgent](https://github.com/speleoalex/myagent) server in
editor tabs, several at a time. Each tab has a chat of its own, and VS Code
brings the tabs back with their chats when it starts again.

It needs a MyAgent server as recent as the extension: an older one refuses to be
shown in VS Code.

## Install

From a MyAgent checkout, with Node.js 22 or later:

```bash
cd vscode-extension
npx @vscode/vsce package
code --install-extension myagent-0.1.0.vsix
```

If MyAgent is not at `http://127.0.0.1:8888`, write its address in the setting
`myagent.server`. With an API key set on the server, the first tab asks for it.

## Use

Click **MyAgent** in the status bar, the chat icon at the top right of an
editor, or run *MyAgent: New chat* from the command palette.

- A closed tab's chat is in MyAgent's history. An answer still coming goes on.
- The chat can be followed and written from your phone: open MyAgent there and
  pick it in the history.
- The agents work with the tools of the **server**, on the server's files. To
  work on a project, its folder must be on the machine MyAgent runs on: write
  `/project` and the folder in the chat.
- **Remote-SSH**: install the extension on the remote computer. `127.0.0.1` in
  its settings is then that computer, where both the files and MyAgent are.

## Limits

- No microphone: VS Code refuses it to its tabs.
- VS Code in a browser (vscode.dev, code-server) is not supported.
- Tried on Linux only.
