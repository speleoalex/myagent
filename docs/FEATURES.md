# Features

The whole list, one row each, with a link to the page that explains it. The
[README](../README.md) has the short version.

| Feature | Description |
| ------- | ----------- |
| **Any LLM backend** | llama.cpp, Ollama, any OpenAI-compatible API, the Anthropic API spoken natively, and the Claude Code CLI (a Claude subscription instead of an API key); the context window is *probed*, not guessed |
| **Built for small local models** | tool calls parsed from plain text for models without native function calling, loop protection, malformed-call retries, and tool schemas sent only when the model asks for them, so they stop eating half a 16k context ([why](DESIGN.md)) |
| **Offline library** | Wikipedia ZIM archives and your own documents in `~/myagent/library/` (PDF, Word, Excel, PowerPoint, Markdown), searched full-text; full articles and documents deliverable into the chat as files ([details](../library/README.md)) |
| **Semantic search** | opt-in: pick a local embedding model and your own documents are matched by meaning as well as by words, across languages; the index builds in the background and never leaves the machine ([details](CONFIGURATION.md#semantic-search-optional)) |
| **Atomic agents** | an agent is just `model + system prompt + tools`, editable from the UI and stored as a JSON file |
| **Autonomous agents** | scheduled tasks, unattended runs, checks that need no model, agents that schedule their own future work and notify you ([details](AUTONOMY.md)) |
| **Agent delegation** | agents call other agents, with per-agent permissions |
| **Long-term memory** | opt-in: old turns are archived and replaced by compact summaries, so an agent remembers without blowing a small model's context |
| **Tools are folders** | a `tool.json` plus an executable `run` in any language, hot-reloaded, no restart; the AI can write its own ([details](TOOLS.md)) |
| **Skills** | instructions for a kind of job in a `SKILL.md` folder (the Claude Code layout): the agent sees one line each and loads the rest only when the job comes up, or you start one yourself with `/name` ([details](SKILLS.md)) |
| **One tool reads every file** | `file_read` turns PDF (scans by OCR), Word, Excel, PowerPoint, web pages, pictures (iPhone HEIC too) and audio into text, and opens the files inside ZIP and tar archives; a long file comes as far as the model's context allows, with the call that reads the rest; a new format is a reader folder ([details](READERS.md)) |
| **Add-ons** | tools, skills and readers kept outside the app in `contrib/`, installed from a catalog in the UI ([details](ADDONS.md)) |
| **Changes itself, safely** | the MyAgent Manager agent creates agents, tools and automations and edits MyAgent's own code, behind a restore point; a code change runs on a timed trial and goes back on its own if the server does not start or you do not keep it; one made while nobody is there is only proposed; none of this can be asked for from a messaging channel ([details](CONFIGURATION.md#restore-points)) |
| **Masking for cloud models** | opt-in per model or per chat: names, addresses, mail, phone numbers, IBAN, tax codes and every stored secret reach the model as placeholders like `[NAME_1]`, and the answer comes back with the real values; the dictionary and the regular-expression rules of your own cover the codes no format names ([details](PRIVACY.md#masking-personal-data-for-a-model)) |
| **Temporary chat** | a web chat that is not saved, writes no memory and no trace, and deletes its own files when it ends ([details](PRIVACY.md#temporary-chat)) |
| **Sandbox per agent** | opt-in: the tools of a single agent run confined (bubblewrap on Linux, sandbox-exec on macOS) ([details](SECURITY.md#sandboxed-agents)) |
| **Web publishing** | agents write web pages and small apps into `public_html`, which your web server exposes, optionally with PHP for forms ([details](WEB-PUBLISHING.md)) |
| **Image generation** | an image model of your own (stable-diffusion.cpp, AUTOMATIC1111 or an OpenAI-shaped API) draws and edits pictures in the chat; a third tool cuts a subject out of its background with no image model at all ([details](CONFIGURATION.md#image-generation-optional)) |
| **Files into the chat** | tools deliver images, HTML pages and downloads into the conversation by reference, never through the model; agents build self-contained pages and reports this way, following the `html-page` skill ([details](TOOLS.md#returning-files-to-the-user-resources)) |
| **A file browser** | the **Files** page browses the server's disk read-only, with previews and downloads; the working folder, the home and the agents' folders mount on your PC over WebDAV ([details](CONFIGURATION.md#files-page-and-mounting-a-folder)) |
| **MCP servers** | stdio and HTTP servers join the tool list; paste a Claude Desktop config to import ([details](MCP.md)) |
| **IoT & home automation** | agents call your devices' local HTTP APIs (Home Assistant, Shelly, Tasmota, ESPHome, Hue …) over the LAN ([details](AGENTS.md#local-devices--home-automation)) |
| **Devices with their own tools** | a device you program (a medical monitor, a sensor board) lists its tools and answers their calls over plain HTTP; a *Device* channel names the agents that use them, with no change to MyAgent ([details](AGENTS.md#devices-that-offer-their-own-tools)) |
| **A computer's desktop** | over VNC, an agent on a vision model looks at another computer's screen, clicks, drags, scrolls and types, pointing or naming the text to click; only in turns somebody watches ([details](AGENTS.md#a-computers-desktop-over-vnc)) |
| **Network scan** | `network_scan` lists what on the local network and on this machine MyAgent could integrate (devices, databases, model servers, shares, cameras, microphones, printers), each with what it needs ([details](AGENTS.md#finding-what-to-integrate)) |
| **Device tools** | with your consent, an agent looks at the screen, reads the position or takes a photo on the device you are chatting from, or on a satellite ([details](SECURITY.md#device-tools)) |
| **Browser extension** | the chat in the browser's side panel, with the tab as its tools: the agent opens pages, reads them, clicks links and fills in forms. The panel keeps a chat of its own ([details](TOOLS.md#the-browser-extension)) |
| **VS Code extension** | the chat in editor tabs, several at a time, each opening the project by itself; the selection goes to the chat with a shortcut, and the agent can read it and the errors VS Code shows; the tabs come back with VS Code and can be followed and written from your phone, with VS Code closed too ([details](../vscode-extension/README.md)) |
| **Live chat** | token streaming; generation goes on when you leave, and you re-attach to it; stop, regenerate, prompt editing; history with archived chats still searchable; the same chat on several devices, each following what the others write, browser panels included, and with your consent using the PC's device tools from the phone; export of a chat as one HTML file, without reasoning or tool calls; any file attached |
| **Voice in the chat** | messages from the microphone, transcribed on your server (a model that takes audio also hears the recording); replies read aloud as they stream, in the language you spoke, by Piper on your server or the browser's voice; a hands-free conversation where talking over the reply interrupts it |
| **Thinking models** | chain-of-thought is separated as it streams and shown collapsed: it never reaches the reply, the next prompt, or a speaker |
| **Telegram, email and voice** | bridge an agent to a Telegram bot or a mailbox ([connectors](../connectors/README.md)) or to a voice satellite, with speech recognised on your own server ([satellite](../satellite/README.md)) |
| **Installable UI** | installs as an app and is cached, so it opens with the network down; in English, Italian, French, German and Spanish |
