# MyAgent for Visual Studio Code

The chat of your own [MyAgent](https://github.com/speleoalex/myagent) server in
editor tabs, several at a time. Each tab has a chat of its own, and VS Code
brings the tabs back with their chats when it starts again.

![A chat on the project open in VS Code](https://raw.githubusercontent.com/speleoalex/myagent/main/vscode-extension/images/chat.png)

## Before you start

The extension is the window, **your MyAgent server does the work**: the agents, their
tools and the models (local with Ollama or llama.cpp, or an API of your choice) are
there. Install it first, on Linux or macOS
([how](https://github.com/speleoalex/myagent#readme)), on the machine your
project's files are on. It must be as recent as the extension: an older one
refuses to be shown in VS Code.

The extension sends nothing anywhere but to that server. What leaves the server
depends on the model you choose there.

If MyAgent is not at `http://127.0.0.1:8888`, write its address in the setting
`myagent.server`. With an API key set on the server, the first tab asks for it.

## Use

Click **MyAgent** in the status bar, the chat icon at the top right of an
editor, or run *MyAgent: New chat* from the command palette.

- The chat wears **VS Code's theme**: its colors, fonts and sizes, and changes with
  them. The agent, the model and how full the context is are in the message box.
- The buttons at the top right of the tab: a new chat, the **history**, the link for
  another device, and the **settings**, which open in your browser like every other
  page of MyAgent. Under **…**: a temporary chat in this tab, and the chat exported
  as HTML.
- A closed tab's chat is in MyAgent's history. An answer still coming goes on.
- **From your phone** or another computer: open MyAgent there and pick the chat in
  the history, or use *MyAgent: Copy the link for another device* (the phone icon), after writing in `myagent.publicUrl` the address
  that device opens MyAgent at. Both sides follow the chat, and the link works
  with VS Code closed too. The server must be reachable from there, with an API
  key ([INSTALL.md](https://github.com/speleoalex/myagent/blob/main/docs/INSTALL.md)).
- A new chat **opens the folder open in VS Code** by itself: it sends `/project`
  with that folder, and the agent reads the project's own rules (`AGENTS.md`,
  `CLAUDE.md`), says what it is and waits for what to do. It changes nothing
  until you ask. This is one answer of the model for each new chat; what you
  write meanwhile goes after it.
- The agent is **Coder**, or Master where Coder was deleted; you can choose
  another for the next messages.
- The agents work with the tools of the **server**, so the folder must be on the
  machine MyAgent runs on. When `myagent.server` is another machine, the chat
  says so and starts without the project.
- **Add to the chat** (right click in the editor or on a file, or `Ctrl+Alt+M`,
  `Cmd+Alt+M` on a Mac) writes the file, with the lines selected, in the box of
  the chat used last.
- A message saves the project's changed files first: the agents read the disk.
- The tab's icon has a ring while the agent works, and a red dot when it
  answered while you were elsewhere.
- **What the editor knows**: with the label *VS Code: selection and errors* above
  the box, the agent can read the text you have selected (`editor_selection`) and
  the errors and warnings VS Code shows (`editor_problems`). A file it asks about
  gets a tab, behind the chat: some checkers skip a file without one. The label
  needs *Can use the tools of the user's device* on in the agent's page; its
  **×** switches the tools off.
- **Remote-SSH**: install the extension on the remote computer. `127.0.0.1` in
  its settings is then that computer, where both the files and MyAgent are.

## Limits

- No microphone: VS Code refuses it to its tabs.
- VS Code in a browser (vscode.dev, code-server) is not supported.
- Tried on Linux only.

## Build it yourself

From a MyAgent checkout, with Node.js 22 or later:

```bash
cd vscode-extension
npx @vscode/vsce package
code --install-extension myagent-0.5.0.vsix
```
