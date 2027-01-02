# Open MyAgent

***English** · [Italiano](README.it.md)*

MyAgent is a personal AI assistant that lives on a small computer of your own
(a Jetson Orin, a mini PC, a Mac), not in someone else's cloud. It is built for
a small AI model, 4 billion parameters, running on that same computer, so it
works with no internet connection. With a larger model, local or in the cloud,
the same assistant takes on harder work.

![MyAgent — a local AI agent in a rugged, silent, reliable box](docs/images/myagent-case.jpg)

## Who it is for

- **Your home.** It talks to the devices on your network, runs checks and
  reminders, and writes to you when something happens
  ([devices](docs/AGENTS.md#local-devices--home-automation)).
- **Your company.** Model, documents and conversations stay on your own
  machines, with no internet connection needed once installed. One model server,
  such as a Mac mini, can serve several people, each with their own instance
  ([several users](docs/INSTALL.md#several-users-on-one-machine)). With a cloud
  model, masking replaces the personal data it recognizes before the text leaves
  ([what it does not protect](docs/PRIVACY.md#what-masking-does-not-protect)).
- **From a 4B model up.** Agents, tools and documents stay the same when you
  change model, and each agent can use its own: a small local one for everyday
  work, a large one for the hard tasks.

MyAgent is meant for dedicated hardware that is always on. Each instance
belongs to one user of the operating system, and its agents can do what that
user may do, no more ([why](docs/DESIGN.md#one-instance-one-system-user)).

## What it does

- **Works offline, on modest hardware.** On a Jetson Orin Nano Super with 8 GB
  of memory, or a laptop GPU with 4 GB, it writes 18 to 20 tokens per second,
  faster than most people read ([hardware](docs/INSTALL.md#hardware)).
- **Answers from a library on your disk.** A full Wikipedia, manuals on
  medicine, first aid, repair and agriculture, and your own documents, quoted
  with their source ([the library](library/README.md)).
- **Several agents, each with its own job.** A librarian, a coder, a system
  administrator, an illustrator and the ones you create, each with its own
  instructions, tools and model. They can hand long work to one another in the
  background while you keep talking ([agents](docs/AGENTS.md)).
- **Cloud models when you need them, with personal data masked.** llama.cpp,
  Ollama, an OpenAI-compatible service or Claude. With masking on, names,
  addresses, phone numbers, tax codes, IBANs and stored secrets reach the model
  as placeholders, and the answer comes back with the real values. They are
  found on your own machine, for Italian text also by
  [rizzo-pii](https://github.com/Rizzo-AI-Academy/rizzo-pii)
  ([privacy](docs/PRIVACY.md#masking-personal-data-for-a-model)).
- **Works while you are away.** Reminders, recurring jobs and checks that
  write to you when something happens ([autonomous agents](docs/AUTONOMY.md)).
- **Knows your network.** It scans it, tells you what it could connect to, and
  talks to your smart-home devices: Home Assistant, Shelly, Tasmota, a
  thermostat, a sensor
  ([devices](docs/AGENTS.md#local-devices--home-automation)).
- **Talks to you where you are.** In the browser, as an installed app, on
  Telegram, by email, or by voice through a small box with a microphone and a
  speaker ([connectors](connectors/README.md),
  [voice satellite](satellite/README.md)).
- **Shows its files.** The **Files** page browses the server's disk read-only,
  with previews and downloads, and folders mount on your PC
  ([files](docs/CONFIGURATION.md#files-page-and-mounting-a-folder)).
- **Draws.** With an image model on the same machine it creates and edits
  pictures in the chat
  ([image generation](docs/CONFIGURATION.md#image-generation-optional)).
- **Grows.** A new ability is a small program in any language, called a tool.
  The assistant can write tools and change its own code, and every change can be
  undone ([tools](docs/TOOLS.md),
  [restore points](docs/CONFIGURATION.md#restore-points)).

The whole list is in [docs/FEATURES.md](docs/FEATURES.md).

## Try these first

With **Auto** selected in the chat, each message goes to the agent that fits
it, shown here in brackets:

```text
How much disk space is left on this machine?                    (System Administrator)
Who was Ada Lovelace?                                           (Librarian, once the library is filled)
Every weekday at 8:00 remind me to check the boiler pressure    (Master, a scheduled task)
Write and run a script that lists the ten largest files here    (Coder)
Draw a lighthouse in a storm                                    (Illustrator, with an image model)
What is on my network that you could use?                       (Master, a network scan)
```

![The Librarian agent answering from the offline library](docs/images/chat-librarian.png)

*An answer from the offline library, with its sources. Nothing in that path
touches the network.*

![The Illustrator agent drawing a picture in the chat](docs/images/chat-illustrator.png)

*A picture drawn by the image model on the same machine.*

## See it at work

Each task twice: with a cloud model, and with the 4B model on a laptop GPU.
The band at the top names the model and how much each stretch is sped up.

### In your browser

The [browser extension](browser-extension/README.md) puts the chat in the
browser's side panel and lends it the open tab: the agent searches, reads,
types and clicks there. The panel has a chat of its own.

https://github.com/user-attachments/assets/f30b1892-9642-491e-b674-3ac41051afc7

*DeepSeek V4.1 Flash, in the cloud: finds the Lighthouse of Genoa with
Wikipedia's search box, then gives its height and the year the current tower
was first lit.*

https://github.com/user-attachments/assets/2a24b3a4-7a7a-48d0-8861-acf391e392d9

*Qwen3.5 4B, on the laptop: the same search, and the height.*

### In Visual Studio Code

The [VS Code extension](vscode-extension/README.md) opens chats in editor tabs,
several at a time, each starting on the project open there. Its folder must be on
the machine MyAgent runs on.

### On another computer's screen

The [Desktop channel](docs/AGENTS.md#a-computers-desktop-over-vnc) gives an
agent the screen, mouse and keyboard of another computer over VNC. It needs a
model that reads images, and works only while somebody watches the chat.

https://github.com/user-attachments/assets/7e190a88-f26a-4c4f-8cf2-d132652ce188

*DeepSeek V4.1 Flash: opens the Wikipedia article on Portofino in the remote
computer's Chrome and reads the population from the infobox.*

https://github.com/user-attachments/assets/4543d56f-f7eb-4852-b084-2e8f4fe5ecb7

*Qwen3.5 4B: clicks "Economy" in the contents of the page already open.*

These are chosen takes. On a desktop both models sometimes miss, the 4B more
often: its take above is the one good one out of five.

## Quickstart

You need **Python 3.10+** and **one AI model server**. If you have neither,
[Ollama](https://ollama.com) is the shortest path:

```bash
ollama pull qwen3.5:4b     # 3.3 GB; any model that can use tools will do

curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
```

That line downloads MyAgent into `./myagent` and installs it. Open the address
it prints (**<http://127.0.0.1:8888>** unless the port was taken), pick an
agent and write: nothing to configure first. It needs no administrator rights,
installs in your home, runs as you and starts at login.

Then fill the library, which is what makes it useful offline:

```bash
library/fetch.py --list                 # the catalog, with current sizes
library/fetch.py --preset base          # ~1.4 GB starting set
```

Requirements, other ways to install (by hand, for a whole machine, Docker) and
troubleshooting: **[docs/INSTALL.md](docs/INSTALL.md)**.

## Privacy

No account, no telemetry. Conversations, documents and device commands stay on
your machine; something goes out only when you use a feature that needs the
network, such as a cloud model, web search, Telegram or email
([the full list](docs/SECURITY.md#what-leaves-the-machine)). So MyAgent is
usable where a connection is missing or not allowed: a boat, a mountain hut, a
lab cut off from the network, a practice whose documents must not leave the
building.

With a cloud model, masking can keep personal data out of it. A temporary chat
leaves nothing behind on your machine when it ends ([details](docs/PRIVACY.md)).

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

## Next to similar projects

MyAgent is a small project with one maintainer. OpenClaw, Hermes Agent,
OpenJarvis, Agent Zero, Project NOMAD and Khoj are larger, and each is stronger
at what it is built for: more messaging channels, phone apps, registries of
ready-made skills, a community. What MyAgent puts together is a tested minimum
(a 4B model, on an 8 GB board or a 4 GB GPU), an offline path that includes the
library and the pictures, and very little to install.

**Measured on a 4B:** 28 simple file tasks in ten series, five on an abliterated
Qwen3.5-4B and five on the original, same sampling for all.

| Harness | Abliterated | Original |
|---|---:|---:|
| MyAgent, minimal agent | 140/140 | 140/140 |
| OpenClaw | 122/140 | 127/140 |
| OpenJarvis | 115/140 | 125/140 |

It is not a ranking: a perfect score mostly says that the tasks are easy for
that agent. `Master`, the agent an installation ships, passed 48 of 58 turns at
its own sampling. [Method and limits](docs/BENCHMARK.md).

Project by project, with what MyAgent lacks:
[docs/DESIGN.md](docs/DESIGN.md#next-to-similar-projects).

## Documentation

**Getting it running:** [installing](docs/INSTALL.md) ·
[configuration](docs/CONFIGURATION.md) · [security](docs/SECURITY.md) ·
[responsibility and the EU AI Act](docs/COMPLIANCE.md)

**Using it:** [features](docs/FEATURES.md) · [the library](library/README.md) ·
[agents and devices](docs/AGENTS.md) · [autonomous agents](docs/AUTONOMY.md) ·
[privacy](docs/PRIVACY.md) · [MCP servers](docs/MCP.md) · [publishing web apps](docs/WEB-PUBLISHING.md) ·
[Telegram and email](connectors/README.md) ·
[voice satellite](satellite/README.md)

**Understanding and extending it:** [design rationale](docs/DESIGN.md) ·
[benchmark](docs/BENCHMARK.md) ·
[tools](docs/TOOLS.md) · [readers](docs/READERS.md) · [skills](docs/SKILLS.md) · [add-ons](docs/ADDONS.md) ·
[plugins](docs/PLUGINS.md) · [architecture](docs/ARCHITECTURE.md)

## Contributing

Issues and pull requests are welcome. A first contribution can be small: a
tool, a skill, a model provider, a UI language, or the log of a turn where a
small model went wrong. Where each one goes:
[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md). What is missing and where help is
wanted: [ROADMAP.md](ROADMAP.md).

## Support the project

MyAgent is free and open source. If it is useful to you, you can support its
development with a [donation through PayPal](https://www.paypal.com/donate/?business=TKQWLKGENEP7L&no_recurring=0&item_name=MyAgent&currency_code=EUR):
follow the link, or scan the code with your phone.

<a href="https://www.paypal.com/donate/?business=TKQWLKGENEP7L&amp;no_recurring=0&amp;item_name=MyAgent&amp;currency_code=EUR"><img src="docs/images/donate-qr.png" width="200" alt="QR code to donate through PayPal"></a>

## Credits

Created by **Alessandro Vernassa**
([@speleoalex](https://github.com/speleoalex)).

Thanks to **Simone Rizzo** ([Rizzo AI Academy](https://www.rizzoaiacademy.com/))
for [rizzo-pii](https://github.com/Rizzo-AI-Academy/rizzo-pii), the open model
for Italian personal data that the privacy masking can run on the CPU. MyAgent
offers the original and a version with a tag for passwords and keys added by us,
[rizzo-pii-0.3B-secret](https://huggingface.co/speleoalex/rizzo-pii-0.3B-secret),
until the official model has one ([details](docs/PRIVACY.md#what-to-recognize)).

## License

[MIT](LICENSE). The UI bundles [Bootstrap](https://getbootstrap.com) and
Bootstrap Icons (MIT), and the fonts Atkinson Hyperlegible Next and Mono and
Source Sans 3 (SIL Open Font License 1.1, license next to each font in
`ui/vendor/fonts/`).
