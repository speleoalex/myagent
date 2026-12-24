# Installing MyAgent

The short version is in the [README](../README.md#quickstart): one `curl` line,
or clone and run `./install.sh`, then open the URL it prints. This page covers
everything around it — getting the code, requirements, optional dependencies,
the install modes (per-user, service account, root, macOS, development), the
Docker alternative, installing the UI as an app, and hosting that UI somewhere
else.

## Getting the code

```bash
curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
```

Run with no sources around it, `install.sh` fetches them first: it clones the
repository into `./myagent` and hands over to that checkout's own `install.sh`,
passing along any options you gave it. The result is exactly what `git clone`
would have left you, in the same place — which matters, because
[`update.sh`](#updating) and [`uninstall.sh`](#uninstalling) are run from that
checkout later. If the directory is already a MyAgent checkout it is used as
is, never overwritten. With no `git` on the machine it falls back to a source
snapshot, says so, and warns that `update.sh` will not work until you install
git and re-clone. `MYAGENT_SRC_DIR` puts the checkout somewhere else.

Piped into `bash` the script still asks its questions, by reading the terminal
directly — and still asks nothing at all when there is no terminal, so a
scripted or container install keeps answering no to everything.

## Requirements

- **Python 3.10+** (3.12 recommended). `./install.sh` refuses anything older
  before it installs a thing — on 3.9 the failure would otherwise arrive much
  later, as a pydantic traceback. It also checks the two prerequisites a bare
  machine is missing *invisibly* — `python3-venv` (on Debian and openSUSE the
  venv cannot bootstrap pip without it) and `rsync` — and prints the single
  command that installs both, rather than dying three steps later about
  something else:

  ```text
  Missing prerequisites: python3-venv (pip inside the virtualenv), rsync (copies the code into /home/you/myagent/bin)
    Command: sudo apt-get install -y python3-venv rsync
    Install them now? [y/N]
  ```
- **At least one LLM backend.** For a fully offline setup, a local one:
  - llama.cpp server (`http://localhost:8080`), or
  - Ollama (`http://localhost:11434`), or
  - any remote OpenAI-compatible API with a key — OpenAI, OpenRouter, Groq,
    Mistral, a vLLM box on the LAN … *(needs internet)*, or
  - the Anthropic API (Claude), spoken natively *(needs internet)*, or
  - the Claude Code CLI, installed and logged in for the user the server
    runs as: it answers with that Claude subscription, no API key
    *(needs internet)*
- **`libzim`** — to search offline Wikipedia archives. Installed by `install.sh`
  into its own virtualenv, so there is nothing to do.
- **Node.js + Chrome/Chromium** *(optional)* — for the online web tools. Chrome
  alone also renders the PDFs of `write_pdf`.

`install.sh` offers to install the missing system packages, then reports what
it found, backend included:

```text
  Optional system dependencies:
    Missing: PDF text extraction, OCR
    Command: sudo apt-get install -y poppler-utils tesseract-ocr
    Install them now? [y/N] y
[5/5] LLM backend and optional features:
  [ok] LLM backend          (Ollama, 4 model(s))
  [ok] web browsing/search  (Node + Chrome/Chromium)
  [ok] offline library      (7 archive(s) in /home/you/myagent/library)
```

The prompt defaults to **no** and always prints the command, so you can install
it later by hand. With no terminal to answer on — a container build, a scripted
deploy — nothing is asked and nothing is installed. `--yes` accepts everything
(also `MYAGENT_ASSUME_YES=1`), `--no-optional` never asks.

Two things `install.sh` deliberately leaves alone: **Chrome/Chromium**, because on
Ubuntu the apt package is a snap shim that fails inside containers and a
headless server often wants no browser at all, and the **library archives**,
which are gigabytes onto a disk only you can pick (see below).

## Hardware

Linux and macOS. Windows only under WSL2, because tools are executables found
by their shebang. MyAgent itself is light (Python, four runtime dependencies,
state in plain JSON files): what sizes the machine is the model.

| Machine | Model | Measured |
| ------- | ----- | -------- |
| Jetson Orin Nano Super 8 GB, the reference minimum | Qwen3.5-4B (Q4_K_M) on llama.cpp, 32k context ([setup](../contrib/jetson-orin-8gb/README.md#the-chat-model-llamacpp)) | about 18.5 tokens/s writing, 550 tokens/s reading the prompt. Pictures with FLUX.2 Klein 4B, 768 px in about 25 s, by swapping the two models in memory ([how](../contrib/jetson-orin-8gb/README.md)) |
| Laptop with an Intel Arc A370M (4 GB of VRAM) | the same model, llama.cpp on Vulkan | about 19.5 tokens/s writing, 250 tokens/s reading the prompt |
| A server with no GPU | a remote or cloud model | nothing to measure: the model is elsewhere |

Both measured in December 2026. The writing speed is the one after a short
prompt; after a prompt of 4,000 tokens both machines write at about 17.5
tokens/s.

A Raspberry Pi is tested as a [voice satellite](../satellite/README.md); as the
server it needs its model on another machine. On macOS `install.sh` registers
a LaunchAgent; we have no measurements of our own there yet.

## Optional features

The core install needs only Python. Extra tools light up when their system
dependencies are present:

| Feature | Tools | Needs |
|---|---|---|
| Web search & browsing | `web_search`, `browse_web`, `web_research`, `browser` | Node.js + Chrome/Chromium (`PUPPETEER_EXECUTABLE_PATH` honored). `browser` keeps its profile in `~/myagent/state/browser` |
| Reading files of every format ([readers](READERS.md)) | `file_read` | `poppler-utils` (PDF), `tesseract` (scans, text in pictures), `pandoc` (web pages), `libreoffice` (.doc, .xls, .ppt, OpenDocument), `imagemagick` (picture size); each optional, a reader without its program says so |
| Clicking on-screen text by name in a [Desktop channel](AGENTS.md#a-computers-desktop-over-vnc) | the channel's `<id>_desktop`, argument `target` | `tesseract` on the MyAgent host; without it the model points with x, y |
| Covering the names written in a picture before a masked call sends it ([masking](PRIVACY.md#pictures)) | every model call whose *Privacy masking* is on | `tesseract` + `pillow` (both installed by `install.sh`, `pillow` with `onnxruntime`), and `pillow-heif` for the HEIC photos of an iPhone (also installed by `install.sh`). Without them, a masked chat sends no picture rather than an uncovered one, and says so under the reply |
| Sandbox for an agent's tools (*Run its tools in a sandbox*) | every tool the agent calls | Linux: `bubblewrap`. macOS: nothing, `sandbox-exec` is built in. See [SECURITY.md](SECURITY.md#sandboxed-agents) |
| Offline Wikipedia archives | `local_search`, `local_read` | `libzim`, installed by `install.sh` (`.zim` files only — Markdown/text notes need nothing). To repair it by hand: `server/.venv/bin/pip install libzim` |
| Speech to text (audio files, the chat's microphone, Telegram voice notes, voice satellites) | `file_read` (the Audio reader) | `ffmpeg` + `faster-whisper` (installed with the connectors plugin). The microphone button appears only when both are there, and only on `https://` or `localhost`: browsers open the microphone in a secure context only. |
| Spoken replies in the chat (*read replies* switch, *listen* button) | none, server side | `piper-tts` in the venv, installed by `install.sh`, and a voice in `~/myagent/cache/voices/` (`<name>.onnx` + `<name>.onnx.json` from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices)), offered by `install.sh` for the machine's language. More voices, and which one reads each language, in Settings → General → Voice. The chat reads in the language the user spoke (else the UI's); without a voice for it, the browser's own voice reads instead. |
| Image generation and editing | `generate_image`, `edit_image` | an image endpoint chosen in Settings → *Image generation*: a local `sd-server` (stable-diffusion.cpp) or AUTOMATIC1111 on this machine or another one you trust, or OpenAI's Images API. Nothing to install here — the model runs wherever the endpoint runs. |
| Background removal (cut the subject out onto a transparent, uniform or new background) | `remove_background` | `onnxruntime` + `pillow` in the venv, installed by `install.sh`; the 178 MB segmentation model is offered by `install.sh` or fetched on first use into `~/myagent/cache/models/`. Runs on the CPU, no image model needed. |

Missing dependencies never block startup: the tool simply fails when called,
and `./install.sh` tells you which ones are dark.

The same list is in **Settings → Diagnostics → Libraries**, once the server is
running: each feature with a green tick or a red cross, what is missing, and
the fix beside it. A Python package (`pillow`, `faster-whisper`, `libzim`,
`onnxruntime`, `numpy`, `fastembed`, `opencv-python-headless` for the faces in
a picture) is installed by the server itself with its own python — the button,
then a restart, because the module that wanted it was imported without it. A
system program is a package of the distribution and the page shows the command
to run with sudo, under the name that distribution gives it (`poppler-utils`,
`poppler` or `poppler-tools`, `tesseract` or `tesseract-ocr`), chosen for the
platform it recognizes (`apt`, `dnf`, `pacman`, `zypper`, Homebrew); when it
recognizes none it prints the names alone rather than a guess. A browser is
named and never installed for you: on Ubuntu apt's `chromium` is a snap shim
that fails in containers, and a headless server often wants none.

## First run

On first start MyAgent seeds `~/myagent/` with the bundled agents, models and
tools. Nothing is overwritten on later runs, so upgrading is safe and your
edits survive.

Every bundled agent runs on the model chosen in **Settings**. If that model
isn't answering, MyAgent runs the turn on whichever local backend *is*
reachable and says so above the answer — so the first message works even
before you have matched the default to your setup. It never rewrites the
setting, and never falls back onto a model with an API key.

What your local Ollama or llama.cpp serves and no model points at yet is
listed at the bottom of **Models**, under *On local servers*: **Add** registers
it, as a chat model you can then open and change.

## Install modes

`./install.sh` is the one installer: Python venv, tool dependencies, service
registration. *What* it installs follows who runs it — it never takes sudo on
its own:

| How you run it | Code | State (`MYAGENT_HOME`) | Service | Runs as |
|---|---|---|---|---|
| `./install.sh` (Linux, no sudo) | `~/myagent/bin` | `~/myagent` | systemd **user** unit | you |
| `sudo ./install.sh` → **[1]** service account *(default)* | `/home/myagent/myagent/bin` | `/home/myagent/myagent` | system unit, `User=myagent` | `myagent` |
| `sudo ./install.sh` → **[2]**, or `--as-root` | `/opt/myagent` | `/root/myagent` | system unit, `User=root` | root |
| `./install.sh` (macOS) | the checkout | `~/myagent` | LaunchAgent | you |
| `./install.sh --dev` | the checkout | `~/myagent` | none — `server/.venv/bin/python server/main.py` | you, by hand |

`MYAGENT_INSTALL_DIR` overrides the code location in the first three modes;
`--port N` (or `MYAGENT_PORT`) picks the port, otherwise the first free one
from 8888 up is used and kept on later runs. Every mode is safe to re-run:
runtime state lives under the service user's `~/myagent`, never inside the code.

**Per-user (no sudo).** The service runs as you, so it can do exactly what you
can — and nothing more: several users on one machine each get their own
instance, on their own port, and ordinary file permissions keep one user's
agents out of another's home (see
[Several users on one machine](#several-users-on-one-machine)). A user unit stops at logout; to keep it running
across logouts and reboots: `loginctl enable-linger $USER` (may need sudo —
`install.sh` says whether it is already on). Commands: `systemctl --user status
myagent`, `journalctl --user -u myagent -f`.

**Service account (sudo, default).** `install.sh` creates a system account
`myagent` (no login shell) and runs the service as it; `--service-user [NAME]`
picks this mode without the prompt (and, with `NAME`, another account). This is the OS-level
boundary for a shared machine: the agents' shell and file tools cannot reach
any real user's files. The admin who ran the install is added to group
`myagent`, and the state tree is group-writable (with `UMask=0002` in the
unit), so `/home/myagent/myagent` can be read and edited without sudo after the
next login — secrets stay `0600`, as they should. Anything that must run *as
the service user* (plugins, `library/fetch.py`) goes through
`sudo -u myagent …`; the installer prints the exact commands.

**Root (sudo, `--as-root`).** For a box that is MyAgent's alone. The service
has every power on the machine, and so does every agent holding `shell_exec`
or a file tool: keep `MYAGENT_HOST=127.0.0.1`.

**Configuring the service.** The unit file is rewritten on every install (and
`./update.sh` reinstalls automatically), so never edit it directly — your
changes would be lost. Put environment overrides (`MYAGENT_HOST`,
`MYAGENT_API_KEY`, TLS, debug) in a drop-in, which installs leave untouched:

```bash
systemctl --user edit myagent        # per-user install
sudo systemctl edit myagent          # service account or root
# [Service]
# Environment=MYAGENT_HOST=0.0.0.0
# Environment=MYAGENT_ALLOWED_HOSTS=pc.lan,myagent.example.com
systemctl --user restart myagent     # or: sudo systemctl restart myagent
```

`MYAGENT_ALLOWED_HOSTS` is the list of names the server answers to. It already
answers `localhost`, `127.0.0.1`, `::1` and this machine's own name; add
anything else you open it by, and **always** the name a reverse proxy forwards
(the browser's `Host` reaches the server unchanged). This is what stops a web
page from reaching a server on `127.0.0.1` through DNS rebinding — see
[Security](SECURITY.md). A `403 Unknown Host` in the browser is this check.

An instance reachable under many names — several proxies, a LAN address, a VPN
address — writes `MYAGENT_ALLOWED_HOSTS=*` and stops thinking about it: the
check is then off, and the API key is the boundary, which is what an install on
`0.0.0.0` with no list does anyway. Listing names is worth it only where they
are few and stable. Note that a server bound to ONE address (`MYAGENT_HOST=`
an IP) answers to that address and to the names above, so a domain proxied to
it belongs in the list.

On macOS the LaunchAgent is `~/Library/LaunchAgents/com.myagent.agent.plist`
(logs in `~/Library/Logs/myagent.log`); it too is rewritten on every install,
so set overrides by re-running `install.sh` with the environment you want.

Windows is not supported natively — the tool `run` scripts are extensionless
and rely on shebangs, which Windows does not honor. Use WSL2.

The connectors plugin and the voice satellite have their own installers and are
deliberately not shipped by `install.sh`: see
[connectors/README.md](../connectors/README.md) and
[satellite/README.md](../satellite/README.md).

## Several users on one machine

MyAgent has no user accounts inside the app. Several people on one machine
means **one instance per system user**: each runs `./install.sh` without sudo,
as themselves, and gets a separate service.

**Separate for each user:** the service (`systemctl --user`), the port (the
first free one from 8888, kept on later runs; `install.sh` prints it), the
state tree in their own `~/myagent` (agents, model list, API key, conversations,
memory, workspace, connector bots) and the updates. The navbar shows the
instance name and the account it runs as, so it is clear whose instance a
browser tab is talking to.

**The boundary is the operating system.** The agents' shell and file tools run
as that user, so they reach what that user can reach and no more. That is only
as strong as the home directories' permissions: check that they are not
world-readable (`ls -ld /home/*`, `chmod 750 ~`).

**Shared by everyone:**

- *The model backend.* Every instance talks to the same Ollama or llama.cpp
  server by default (`localhost:11434`, `localhost:8080`). Nothing breaks, but
  there is one GPU: concurrent requests from different users queue on it.
- *The library, if you want.* ZIM archives are large and read-only, so they can
  live once in a common folder (e.g. `/srv/myagent-library`, readable by all).
  Each user points their instance at it with `MYAGENT_LIBRARY` in a drop-in
  (`systemctl --user edit myagent`). The semantic index stays per user, in
  `~/myagent/cache`.

**Each user does it for themselves:**

- `loginctl enable-linger $USER` (may need sudo), or their instance stops at
  logout.
- Exposure on the LAN and the API key, in their own drop-in and Settings.
- Connector bots. One bot token must never be configured in two instances:
  Telegram delivers each message to only one of them, with no error.
- Their own clone of the repo. `install.sh` copies the code from the checkout,
  and another user's home is normally not readable.

**The service-account mode is not multi-user.** `sudo ./install.sh` makes ONE
instance under the `myagent` account. Everyone who has its API key is the same
user: same agents, same conversations, same memory. Use it when one person, or
a team that trusts each other, wants the agents kept out of real users' files.
When people must not see each other's chats, use per-user installs.

## Docker

The native install above stays the reference: a dedicated account whose home
is all the agents can touch, or your own user, knowing that the agents can then
change whatever you can. The container is an alternative, for trying MyAgent
without installing anything or for a setup that needs it: a machine where
nothing may be installed, a host with no supported service manager, a tighter
box around the shell tools.

```bash
git clone https://github.com/speleoalex/myagent.git
cd myagent
docker compose up -d --build
```

Then open <http://localhost:8888>. The image is built from the clone by
`install.sh --dev` and carries what the bundled tools shell out to (Node,
Chromium, poppler, tesseract, pandoc, ffmpeg). It holds no model: the LLM
backend runs outside the container, as in every other setup.

What differs from a native install:

- **State** is the volume `myagent-home`, the container's `~/myagent`. It
  survives `docker compose down` and a rebuild, and `docker compose down -v`
  deletes it. A native install on the same machine has its own `~/myagent`:
  the two share nothing.
- **The agents see the container, not your machine.** They run as an
  unprivileged user (uid 1000) and their shell and file tools reach the volume
  and nothing else. To give them a host folder, mount it: there is a commented
  example in `docker-compose.yml`.
- **Network.** The compose file uses the host's network, so MyAgent listens on
  the host's `127.0.0.1:8888` and finds Ollama or llama.cpp on `localhost`
  with nothing to configure. That needs Linux, or Docker Desktop with *Enable
  host networking* turned on. Without it, switch to the commented lines in
  `docker-compose.yml`: the port is published on the host's loopback, an API
  key becomes mandatory (`MYAGENT_API_KEY=... docker compose up -d`), and the
  backend is at `http://host.docker.internal:<port>`, to be set under
  **Models** and **Settings**. On a Linux host the backend must then listen on
  more than `127.0.0.1`, or the container cannot reach it.
- **Clock.** Scheduled tasks follow the container's clock, UTC unless you set
  `TZ` (`TZ=Europe/Rome docker compose up -d`, or a `.env` file next to the
  compose file).
- **Updating** is rebuilding: `git pull && docker compose up -d --build`.
  `update.sh` and *Settings → Updates and plugins* do not apply.
- **Plugins** installed from Settings keep their code in the volume, but their
  Python requirements go into the image's virtualenv and are gone after a
  rebuild: install the plugin again.
- **The library** is fetched inside the container:
  `docker compose exec myagent library/fetch.py --preset base`.

## Updating

From the git checkout, `./update.sh` fetches GitHub and compares by git
ancestry, never by date: only when GitHub is strictly ahead does it
fast-forward the checkout and re-run `install.sh` against the installed
service it finds (your user unit, or the system-wide one — with sudo, in the
same mode it was installed). If the checkout has commits GitHub does not have, or
uncommitted edits to tracked files, **nothing is overwritten** — the script
explains why and exits with code 2. `--check` reports what would happen
without changing anything; `--no-deploy` updates the checkout only. When the
checkout is already up to date but the installed copy is older (an install
step that stopped, or `--no-deploy`), it reinstalls. After a reinstall it also
refreshes the connectors plugin when it is installed under your own
`~/myagent`, or, run with sudo, under the service account's.

Run it as the checkout's owner, or with sudo: `sudo ./update.sh` is the way
for a service-account install whose checkout belongs to `myagent` — git then
runs as the owner (so `.git` never gets root-owned files) and only the
reinstall runs as root.

The same is available from the UI, under *Settings → Updates and plugins*:
*Check for updates* runs `update.sh --check`, and *Install the update* runs
`update.sh` and reloads the page once the service is back. With *Check for
updates at startup* on (*Settings → General → This server*, off by default:
it is a `git fetch` to GitHub), the server runs the same check once it is up,
and a newer version shows as a red dot on the *Configuration* menu with an
entry that leads to the page. The installed copy
knows its checkout because `install.sh` records it in the unit
(`MYAGENT_SOURCE_DIR`), so re-run `install.sh` once on an older install. The
install button needs the checkout to belong to the user the service runs as,
and one of:

- a per-user install (`systemctl --user`): the update runs as a
  `systemd-run --user` unit of its own, so it outlives the restart it causes,
  and reinstalls the unit too;
- a system unit that does not run as root (the service account, or a user
  without a systemd session): `update.sh --code-only` refreshes the code and
  its dependencies as that user, leaves the unit as it is, and the server then
  restarts itself in place, once no answer is being generated. A version that
  changes the unit cannot go in that way: the page says so and shows
  `sudo ./update.sh`, which installs it, unit included.

A service running as root, or on macOS, gets the check and the command to
run. The output goes to `~/myagent/logs/update.log`.

## Uninstalling

`./uninstall.sh` (from the git checkout) removes the **service and the code,
never your data**. Run it the way you installed: as yourself for a per-user or
macOS install, `sudo ./uninstall.sh` for the service-account or root install.
`--dry-run` prints the plan and changes nothing; `--yes` skips the confirmation.

It reads the installed unit (or LaunchAgent) to find what to remove — the unit
itself with its drop-ins, and the code directory the unit points at (venv,
`node_modules`, copied sources) — and refuses to delete any directory that holds
runtime data (`config/`, `sessions/`, …), whatever the unit says. What stays:
`~/myagent` of the service user (agents, models, API key, sessions, memory,
library, workspace, connector state, plugins), the `myagent` service account and
the LLM backend's models. The script prints the exact commands for the two
things it deliberately leaves to you (`rm -rf` of the data, `userdel -r
myagent`). Reinstalling later with `./install.sh` picks everything up as it was.

## Install it as an app

Open *Settings*: *Install app* is the first thing on the page, and MyAgent
installs like a native application:
its own window, an icon in the launcher or on the home screen, no address bar.
The interface is cached, so it opens even with the network down — the agents
themselves keep needing the server, which is the point of running it on your
own machine.

On iPhone and iPad, Safari has no install button: use *Share → Add to Home
Screen*.

The installed app carries the server's name: *orin*, *Workshop*, whatever is
set as instance name under Settings → *General* → *This server*, or the host name when nothing
is. Two MyAgent servers installed on the same phone thus
get two icons with two names (and the instance color as title bar), instead of
two identical *MyAgent* icons. The name is read when the app is installed;
after renaming a server, remove and reinstall its app to update it.

### Sharing into the app (Android)

Once installed, MyAgent shows up in the phone's share sheet: sharing a file
or a link from another app opens it on the chat with the file attached to the
box, or the link's text and address in the box. Nothing is sent: what the file
is for is yours to say. Only an installed app appears in the sheet, so this
needs the secure connection described below; iOS has no equivalent. If the app
was installed before this feature, remove and reinstall it: like the name, the
share target is read from the manifest at install time.

### Installing from another device

Browsers only offer this over a **secure connection**. `http://localhost:8888`
counts as one, so the default setup works as is — but a LAN or VPN address in
plain http does not, and the browser withholds both the install prompt and the
offline cache without explaining why (Settings says so, instead of showing a
button that does nothing).

MyAgent can serve HTTPS itself, no reverse proxy involved:

```bash
MYAGENT_SSL_CERTFILE=/path/fullchain.pem MYAGENT_SSL_KEYFILE=/path/privkey.pem \
  server/.venv/bin/python server/main.py
```

(Omit `MYAGENT_SSL_KEYFILE` if the certificate file is a combined PEM.)

What matters is that the certificate is **trusted**, not merely present: with a
self-signed one you click through, the origin keeps a certificate error and
Chrome refuses to register the service worker — no install, no offline. Three
ways to get a trusted one for a private address:

- **`tailscale cert`** — a real certificate for your `*.ts.net` name, renewed
  automatically, trusted everywhere without touching any device.
- **Let's Encrypt via DNS-01** — point a domain you own at the private IP
  (`myagent.example.com` → `10.147.0.5`). The DNS challenge needs no inbound
  reachability, so it works for an address only your VPN can reach.
- **[mkcert](https://github.com/FiloSottile/mkcert)** — a local CA, quick on
  your own machines, fiddly to install on a phone.

If you are on Chrome and the traffic is already encrypted by a VPN
(WireGuard, Tailscale, ZeroTier), there is a cheaper route: add the origin to
`chrome://flags/#unsafely-treat-insecure-origin-as-secure`, once per browser.
Safari has no such flag, so an iPhone needs a real certificate.

## Hosting the UI elsewhere

By default MyAgent serves its own UI, and the UI talks to the origin it was
loaded from — nothing to configure. But the UI is plain static HTML (`ui/`),
so any web server can host it, at any path (asset references are relative):
copy the `ui/` folder to an Apache/nginx document root and tell it where the
API lives.

Two pieces make the split work:

1. **Point the UI at the server** — in *Settings → General → Appearance → Advanced → MyAgent server*, or by
   opening the UI once as
   `http://apache-host/myagent/?server=http://myagent-host:8888`
   (stored in the browser and stripped from the URL, like `?api_key=`; an empty
   `?server=` resets it to same-origin).
2. **Let the browser through** — cross-origin calls need the server's CORS
   consent: start MyAgent with `MYAGENT_CORS_ORIGINS=http://apache-host`
   (comma-separated list, `*` for any). Unset, the API stays same-origin only,
   which is the right default for the classic single-server setup.

Remember that the server must also be reachable from the browser's machine
(`MYAGENT_HOST=0.0.0.0` + an API key — see
[Security](../README.md#security)).

## Troubleshooting

- **"No model can answer yet"** on the home page — nothing is listening. Start
  Ollama (`ollama serve`) or a llama.cpp server, then reload.
- **Your backend is on another port or host** — set its address under
  **Models**, or the base URLs under **Settings**.
- **`Address already in use`** — something else has 8888:
  `MYAGENT_PORT=8899 server/.venv/bin/python server/main.py`.
- **`Unknown Host` (403) in the browser** — you opened the server by a name it
  does not answer to (a LAN name, or the public name a reverse proxy
  forwards). Add it to `MYAGENT_ALLOWED_HOSTS`, comma-separated, in the
  drop-in.
- **"Installed, but the service is NOT answering"** — `install.sh` does not
  claim success on a service it cannot reach: after starting the unit it polls
  the port for 20 seconds, and when nothing replies it prints the last 20 log
  lines in place of the usual report. The most common causes are a port taken
  by another process (the installer warns about that earlier too) and a tool
  dependency that fails at import. The full log is
  `journalctl --user -u myagent -e` (`sudo journalctl -u myagent -e` for a
  system-wide install).
- **A tool "works" in a terminal but not from an agent** — check its `run` is
  executable and its shebang points at an interpreter that has its
  dependencies; a service `PATH` is minimal. See
  [TOOLS.md](TOOLS.md).
- **Everything is stale after an upgrade** — the UI shell is cached by the
  service worker. *Settings → Diagnostics* has a "clear the cache and reload"
  button.
