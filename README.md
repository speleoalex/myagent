# Open MyAgent

***English** · [Italiano](README.it.md)*

MyAgent is a self-hosted agent system for one person, meant to live on a small
machine of its own: a Jetson Orin, a mini PC, a Mac. It is designed around a
4B model running on that machine, so agents, tools, scheduled tasks, an offline
library and image generation all work with no internet connection. Give it a
larger model, local or in the cloud, and the same agents take on harder work.

![MyAgent — a local AI agent in a rugged, silent, reliable box](docs/images/myagent-case.jpg)

## What it does

- **Runs agents on a small local model.** The reference setup is a Jetson Orin
  Nano 8 GB with Qwen3.5-4B on llama.cpp. Tool calls, delegation between
  agents, scheduled tasks and memory are built to work at that size
  ([how](#built-for-a-small-model-not-limited-to-one)).
- **Answers from a library on your disk.** A full offline Wikipedia, manuals
  (medicine, first aid, repair, agriculture, electronics) and your own PDFs,
  Office documents and Markdown notes, searched full-text and quoted with
  their source ([the library](library/README.md)).
- **Works while you are away.** Tasks run on a schedule; a check can run with
  no model at all and wake the agent only when there is something to say; the
  result reaches you by Telegram, email or a speaker
  ([autonomous agents](docs/AUTONOMY.md)).
- **Reaches your devices and services.** Agents call the HTTP APIs on your
  network (Home Assistant, Shelly, Tasmota, ESPHome …), use MCP servers, and
  run tools you write: a folder with a `tool.json` and an executable in any
  language ([tools](docs/TOOLS.md)).
- **Talks to you where you are.** A web UI that installs as an app, a Telegram
  bot, a mailbox, and voice satellites: a PC or Raspberry Pi with a microphone
  and a speaker, with speech recognised on your own server
  ([connectors](connectors/README.md), [satellite](satellite/README.md)).
- **Draws.** With an image model of your own (stable-diffusion.cpp,
  AUTOMATIC1111 or an OpenAI-shaped API) it generates and edits pictures in the
  chat ([image generation](docs/CONFIGURATION.md#image-generation-optional)).
- **Changes itself.** The MyAgent Manager agent creates agents, tools and
  automations and edits MyAgent's own code. Every change is preceded by a
  restore point; a change to the code runs on a timed trial and is undone on
  its own if the server does not start or you do not keep it
  ([restore points](docs/CONFIGURATION.md#restore-points)).
- **Uses the model you choose.** llama.cpp, Ollama, any OpenAI-compatible API,
  the Anthropic API and the Claude Code CLI. Each agent has its own model, so
  local and cloud models can be mixed.

There is no account and no telemetry. What uses the network is listed under
[What leaves the machine](#what-leaves-the-machine).

## What it runs on

Linux and macOS. Windows only under WSL2, because tools are executables found
by their shebang. MyAgent itself is light (Python 3.10+, four runtime
dependencies, state in plain JSON files): what sizes the machine is the model.

| Machine | Model | Measured |
| ------- | ----- | -------- |
| Jetson Orin Nano Super 8 GB, the reference minimum | Qwen3.5-4B (Q4_K_M) on llama.cpp, 32k context | about 18.5 tokens/s writing, 550 tokens/s reading the prompt. Pictures with FLUX.2 Klein 4B, 768 px in about 25 s, by swapping the two models in memory ([how](contrib/jetson-orin-8gb/README.md)) |
| Laptop with an Intel Arc A370M (4 GB of VRAM) | the same model, llama.cpp on Vulkan | about 19.5 tokens/s writing, 250 tokens/s reading the prompt |
| A server with no GPU | a remote or cloud model | nothing to measure: the model is elsewhere |

Both measured in December 2026. The writing speed is the one after a short
prompt; after a prompt of 4,000 tokens both machines write at about 17.5
tokens/s.

A Raspberry Pi is tested as a [voice satellite](satellite/README.md); as the
server it needs its model on another machine. On macOS `install.sh` registers
a LaunchAgent; we have no measurements of our own there yet.

## Built for a small model, not limited to one

Most agent platforms assume a frontier model and say nothing about the
smallest one that works. Here the 4B model is the test case, and each of these
exists because something broke without it:

- Tool calls are read from plain text when the model has no native function
  calling, and a call that does not parse is handed back for a retry instead
  of becoming the answer.
- Tool schemas and skills cost one line each until the model asks for them, so
  they do not fill a small context.
- The context window is probed from the backend, not typed in; as it fills,
  old tool results are shortened first.
- What must happen is done by the server, not left to the model: a skill
  started with `/name`, a check that needs no model, a file delivered to the
  chat by reference.
- Limits on iterations and tool calls are set per agent. They guard against a
  runaway loop and can be raised: nothing here caps a larger model.

The reasons, case by case: [docs/DESIGN.md](docs/DESIGN.md).

## Try these first

With **Auto** selected in the chat, each message goes to the agent that fits
it, shown here in brackets:

```text
How much disk space is left on this machine?                    (System Administrator)
Who was Ada Lovelace?                                           (Librarian, once the library is filled)
Every weekday at 8:00 remind me to check the boiler pressure    (Master, a scheduled task)
Write and run a script that lists the ten largest files here    (Coder)
Draw a lighthouse in a storm                                    (Illustrator, with an image model)
Create a tool that reads http://192.168.1.62/sensor/temp and
an agent that tells me the kitchen temperature                  (MyAgent Manager)
/html-page a page with this week's expenses                     (a skill, started by name)
```

![The Librarian agent answering from the offline library](docs/images/chat-librarian.png)

*A local model answering from the offline library: the Librarian searches, opens
the best hits and answers from them, showing the figures they contain. Nothing
in that path touches the network.*

![The Illustrator agent drawing a picture in the chat](docs/images/chat-illustrator.png)

*Image generation in the chat: the Illustrator calls the local image model and
the picture is delivered into the conversation by reference, never through the
language model.*

## Next to similar projects

As of December 2026, going by each project's own README. These are larger
projects, each stronger than MyAgent at what it is built for:

| Project | Strongest at | MyAgent, by comparison |
| ------- | ------------ | ---------------------- |
| [OpenClaw](https://github.com/openclaw/openclaw) | reach: more than twenty messaging channels, companion apps for phone and desktop, a public skill registry | Telegram, email and voice satellites only, and a small add-on catalog. It states a minimum model and is tested on it |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | a learning loop: the agent writes and refines its own skills from experience; several execution backends (Docker, SSH, serverless) | a simpler, opt-in memory (summaries by topic). Self-change reaches its own code, behind restore points |
| [Agent Zero](https://github.com/agent0ai/agent-zero) | gives the agent a whole Linux desktop in a container, with a browser, shared documents and rollback | runs on the host without Docker; each agent gets a list of tools instead of a container |
| [Project NOMAD](https://github.com/Crosstalk-Solutions/project-nomad) | an offline knowledge server: Kiwix, school courses, maps, chat over documents | the same kind of library (ZIM archives), with agents that act on it: tools, schedules, devices. No maps, no courses |
| [Khoj](https://github.com/khoj-ai/khoj) | a second brain over your notes, with clients for Obsidian, Emacs and WhatsApp | about acting on a machine and its network more than about retrieving notes |

What MyAgent does not have: a community (it has one maintainer), a skill
registry, more than two messaging channels, mobile apps (the UI installs as a
web app), Windows support outside WSL2, a UI in languages other than English
and Italian, a sandbox that is on by default.

What is uncommon to find together: a stated minimum that is tested (a 4B model
on an 8 GB board), an offline path that includes the library and the pictures,
tools that are plain folders in any language, no Docker, Node or database
needed by the core, and changes to its own code that can be undone.

## What leaves the machine

MyAgent has no account, no analytics and no update check until you press the
button in Settings. Traffic to the outside comes only from:

- a remote model, if you configure one: the prompts go to that provider;
- the web tools of the **Web Researcher** agent (search and page reading).
  Disable or delete that agent on a box that must stay offline;
- the Telegram and email channels, and remote MCP servers, if you add them;
- downloads you start: library archives, add-ons, updates.

Conversations, documents and device commands stay in `~/myagent/` on the
machine. This is what makes it usable where a connection is missing or not
allowed: a boat, a mountain hut, an air-gapped lab, a practice whose documents
must not leave the building.

## Features

| Feature | Description |
| ------- | ----------- |
| **Any LLM backend** | llama.cpp, Ollama, any OpenAI-compatible API, the Anthropic API spoken natively, and the Claude Code CLI (a Claude subscription instead of an API key); the context window is *probed*, not guessed |
| **Built for small local models** | tool calls parsed from plain text for models without native function calling, loop protection, malformed-call retries, and tool schemas sent only when the model asks for them, so they stop eating half a 16k context ([why](docs/DESIGN.md)) |
| **Offline library** | Wikipedia ZIM archives and your own documents in `~/myagent/library/` (PDF, Word, Excel, PowerPoint, Markdown), searched full-text; full articles and documents deliverable into the chat as files ([details](library/README.md)) |
| **Semantic search** | opt-in: pick a local embedding model and your own documents are matched by meaning as well as by words, across languages — the index builds in the background and never leaves the machine ([details](docs/CONFIGURATION.md#semantic-search-optional)) |
| **Atomic agents** | an agent is just `model + system prompt + tools`, editable from the UI and stored as a JSON file |
| **Autonomous agents** | scheduled tasks, unattended runs, checks that need no model, agents that schedule their own future work and notify you ([details](docs/AUTONOMY.md)) |
| **Agent delegation** | agents call other agents, with per-agent permissions |
| **Long-term memory** | opt-in: old turns are archived and replaced by compact summaries, so an agent remembers without blowing a small model's context |
| **Tools are folders** | a `tool.json` plus an executable `run` in any language, hot-reloaded, no restart; the AI can write its own ([details](docs/TOOLS.md)) |
| **Skills** | instructions for a kind of job in a `SKILL.md` folder (the Claude Code layout): the agent sees one line each and loads the rest only when the job comes up, or you start one yourself with `/name` ([details](docs/SKILLS.md)) |
| **Add-ons** | tools and skills kept outside the app in `contrib/`, installed from a catalog in the UI ([details](docs/ADDONS.md)) |
| **Changes itself, safely** | the MyAgent Manager agent creates agents, tools and automations and edits MyAgent's own code; every change is preceded by a restore point, a change to the code runs on a timed trial and goes back on its own if the server does not start or you do not keep it, and nothing of this can be asked for from a messaging channel ([details](docs/CONFIGURATION.md#restore-points)) |
| **Sandbox per agent** | opt-in: the tools of a single agent run confined (bubblewrap on Linux, sandbox-exec on macOS) ([details](docs/SECURITY.md#sandboxed-agents)) |
| **Web publishing** | agents write web pages and small apps into `public_html`, which your web server exposes, optionally with PHP for forms ([details](docs/WEB-PUBLISHING.md)) |
| **Image generation** | an image model of your own (stable-diffusion.cpp, AUTOMATIC1111 or an OpenAI-shaped API) draws and edits pictures in the chat; a third tool cuts a subject out of its background with no image model at all ([details](docs/CONFIGURATION.md#image-generation-optional)) |
| **Files into the chat** | tools deliver images, HTML pages and downloads into the conversation by reference, never through the model; agents build self-contained pages and reports this way, following the `html-page` skill ([details](docs/TOOLS.md#returning-files-to-the-user-resources)) |
| **MCP servers** | stdio and HTTP servers join the tool list; paste a Claude Desktop config to import ([details](docs/MCP.md)) |
| **IoT & home automation** | agents call your devices' local HTTP APIs (Home Assistant, Shelly, Tasmota, ESPHome, Hue …) over the LAN ([details](docs/AGENTS.md#local-devices--home-automation)) |
| **Device tools** | with your consent, an agent looks at the screen, reads the position or takes a photo on the device you are chatting from, or on a satellite ([details](docs/SECURITY.md#device-tools)) |
| **Live chat** | token streaming, background generation you can leave and re-attach to, stop button, history, regenerate, prompt editing, voice messages from the microphone (transcribed on your server; a model that takes audio also hears the recording), replies read aloud as they stream (Piper on your server, or the browser's voice) |
| **Thinking models** | chain-of-thought is separated as it streams and shown collapsed: it never reaches the reply, the next prompt, or a speaker |
| **Telegram, email and voice** | bridge an agent to a Telegram bot or a mailbox ([connectors](connectors/README.md)) or to a voice satellite, with speech recognised on your own server ([satellite](satellite/README.md)) |
| **Installable UI** | installs as an app and is cached, so it opens with the network down; English and Italian out of the box |

## Quickstart

You need **Python 3.10+** and **one LLM backend**. If you have neither,
[Ollama](https://ollama.com) is the shortest path:

```bash
ollama pull qwen3          # any tool-capable model will do

curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
```

That one line clones the repo into `./myagent` and installs from it, which is
the same thing as doing it by hand:

```bash
git clone https://github.com/speleoalex/myagent.git
cd myagent
./install.sh
```

Open the URL it prints (**<http://127.0.0.1:8888>** unless the port was taken),
pick an agent and chat. No sudo: `install.sh` registers MyAgent as a service
that runs *as you*, starts at login and keeps to your own home — several users
on one machine each get their own instance
([how that works](docs/INSTALL.md#several-users-on-one-machine)). It reports which backend it found
and offers to install the optional pieces that are missing, and MyAgent answers
on whichever local model is reachable — so the first message works before you
have configured anything. Machine-wide installs, a dedicated service account and
running it by hand (`./install.sh --dev`) are in [INSTALL.md](docs/INSTALL.md).
To try it without installing anything there is a
[Docker image](docs/INSTALL.md#docker), built with `docker compose up -d --build`.

Then fill the library, which is what makes it useful offline:

```bash
library/fetch.py --list                 # the catalog, with current sizes
library/fetch.py --preset base          # ~1.4 GB starting set
```

Full requirements, optional dependencies, running as a service and
troubleshooting: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Security

> **MyAgent includes tools that execute shell commands as the server user, and
> by default nothing confines them** (a sandbox can be switched on for single
> agents). By default the API has no authentication and binds to
> `127.0.0.1` — keep it that way unless the network is trusted. Before exposing
> it, set an API key in *Settings → API key* (or pin one with
> `MYAGENT_API_KEY`); over plain http, keep the traffic inside a VPN or let
> MyAgent serve HTTPS itself. Treat access to the API as equivalent to a shell
> on the machine.

Threat model, where the secrets live, and how to expose it safely:
**[docs/SECURITY.md](docs/SECURITY.md)**.

## What it is for, and what it is not

MyAgent is a **general-purpose personal assistant**: it searches documents you
own, runs tools on your machine, talks to devices on your network, and answers
in natural language. That is its intended purpose, and the rest follows from it.

It answers **from reference material, as a reference tool**. When the network is
gone and you consult the first-aid, medicine, repair or agriculture archives,
MyAgent does what a shelf of books does — find the page and quote it, with its
source. It is **not** a medical device, and it offers no medical, legal or
financial advice: a language model can be confidently wrong, and nothing it
produces is a professional opinion or a substitute for one.

It is also not built to decide things about people. Screening job applicants,
scoring creditworthiness, ranking students, triaging patients, dispatching
emergency services — all **outside its intended purpose**. Those uses are
regulated (in the EU, high-risk under the AI Act), and configuring MyAgent to
perform one makes *you* the provider of a high-risk system, with the obligations
that come with it.

Who is responsible for what, which parts of the EU AI Act apply, and what is
already built in to help: **[docs/COMPLIANCE.md](docs/COMPLIANCE.md)**.

## Not there yet

- **Setting itself up on a new network.** The plan is a first-run recipe that
  looks at the network MyAgent is on and proposes tools and integrations for
  what it finds (IoT devices, databases). Today you list your devices in the
  Home Automation agent, or ask the MyAgent Manager to write a tool for one.
- **How far a 4B model gets when changing MyAgent's code.** The mechanism
  (restore point, timed trial, undo) is the same for every model; which
  changes a small model completes on its own is still being measured.

## Documentation

### Getting it running

- [Installing](docs/INSTALL.md) — requirements, optional dependencies, service,
  installing the UI as an app, hosting it elsewhere, troubleshooting
- [Configuration](docs/CONFIGURATION.md) — environment variables, the
  `~/myagent/` layout, what to back up
- [Security](docs/SECURITY.md) — threat model, API key, transport, secrets
- [Responsibility and the EU AI Act](docs/COMPLIANCE.md) — intended purpose,
  who counts as provider or deployer, transparency, what is built in

### Using it

- [The library](library/README.md) — what offline knowledge is worth having,
  how to download it, how agents search it
- [Agents and devices](docs/AGENTS.md) — the bundled agents, the agent form,
  wiring up your home automation
- [Autonomous agents](docs/AUTONOMY.md) — scheduled tasks, live agents, guard
  rails
- [MCP servers](docs/MCP.md) — adding them, granting them, their limits
- [Publishing web apps](docs/WEB-PUBLISHING.md) — `public_html`, nginx, an
  optional PHP pool
- [Connectors](connectors/README.md) — Telegram bots, channels, address book
- [Voice satellite](satellite/README.md) — the speaker/microphone client

### Understanding and extending it

- [Design rationale](docs/DESIGN.md) — why it's built this way, and what is
  deliberately absent
- [Writing tools](docs/TOOLS.md) — anatomy of a tool, the `run` contract, a
  worked example
- [Writing skills](docs/SKILLS.md) — instructions on disk, read on demand
- [Add-ons](docs/ADDONS.md) — tools and skills outside the app, installed from
  the catalog (`contrib/`)
- [Writing plugins](docs/PLUGINS.md) — the plugin contract, isolation rules
- [Architecture](docs/ARCHITECTURE.md) — request flow, executor, providers,
  context-window probing, storage

## Contributing

Issues and pull requests are welcome. The pieces are small on purpose, so a
first contribution does not need the whole codebase:

- **A tool**: a folder with a `tool.json` and an executable, in the language
  you prefer ([contract](docs/TOOLS.md)). One that needs an account or special
  hardware goes in `contrib/` as an [add-on](docs/ADDONS.md).
- **A model provider**: one module in `server/app/engine/providers/`, found
  without being registered
  ([guide](docs/ARCHITECTURE.md#model-providers)).
- **A messaging channel or a plugin**: [the plugin contract](docs/PLUGINS.md).
- **A UI language**: the strings are in `ui/js/i18n/`.
- **A report from a small model.** With debug on in Settings,
  `~/myagent/logs/api.log.md` holds every call to the model word for word:
  the turn where a small model went wrong is the most useful thing to attach
  to an issue.

Keep the stack boring: Python standard library + FastAPI on the backend,
Preact + htm and Bootstrap on the frontend, loaded as plain files with no
build step.

## Credits

Created by **Alessandro Vernassa**
([@speleoalex](https://github.com/speleoalex)).

## License

[MIT](LICENSE). The UI bundles [Bootstrap](https://getbootstrap.com) and
Bootstrap Icons (MIT).
