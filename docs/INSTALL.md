# Installing MyAgent

The [README](../README.md#quickstart) has the short version: one `curl` line,
or clone and run `./install.sh`, then open the URL it prints.

## Getting the code

```bash
curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
```

With no sources, `install.sh` clones the repository into `./myagent`
and hands over to that checkout's `install.sh` with the same options:
what `git clone` would leave, in the same place, and where
[`update.sh`](#updating) and [`uninstall.sh`](#uninstalling) later run. An
existing checkout is used as is, never overwritten. Without `git` it falls back
to a source snapshot and warns that `update.sh` will not work until git is
installed and the repository cloned again. `MYAGENT_SRC_DIR` puts the checkout
somewhere else.

Piped into `bash` it still asks its questions, reading the terminal directly;
without one it asks nothing, so a scripted or container install answers no.

## Requirements

- **Python 3.10+** (3.12 recommended). `./install.sh` refuses anything older
  before installing a thing: on 3.9 the failure would otherwise arrive later,
  as a pydantic traceback. It also checks two prerequisites a bare machine
  lacks, `python3-venv` (Debian and openSUSE cannot bootstrap pip in the venv
  without it) and `rsync`, printing one command that installs both:

  ```text
  Missing prerequisites: python3-venv (pip inside the virtualenv), rsync (copies the code into /home/you/myagent/bin)
    Command: sudo apt-get install -y python3-venv rsync
    Install them now? [y/N]
  ```
- **At least one LLM backend.** Fully offline, a local one:
  - llama.cpp server (`http://localhost:8080`), or
  - Ollama (`http://localhost:11434`), or
  - any remote OpenAI-compatible API with a key: OpenAI, OpenRouter, Groq,
    Mistral, a vLLM box on the LAN … *(needs internet)*, or
  - the Anthropic API (Claude), spoken natively *(needs internet)*, or
  - the Claude Code CLI, installed and logged in for the user the server
    runs as: it answers with that Claude subscription, no API key
    *(needs internet)*
- **`libzim`**: searches offline Wikipedia archives. `install.sh` installs it
  into its own virtualenv.
- **Node.js + Chrome/Chromium** *(optional)*: for the online web tools; Chrome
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

The prompt defaults to **no** and prints the command. With no terminal (a
container build, a scripted deploy) nothing is asked and nothing installed.
`--yes` accepts everything (also
`MYAGENT_ASSUME_YES=1`); `--no-optional` never asks.

`install.sh` leaves two things alone: **Chrome/Chromium** (on Ubuntu apt's
`chromium` is a snap shim that fails inside containers, and a headless server
often wants no browser) and the **library archives**, gigabytes onto a disk
only you can pick (see below).

## Hardware

Linux and macOS. Windows only under WSL2: tools are executables found by their
shebang. MyAgent is light (Python, four runtime dependencies, state in plain
JSON); the model sizes the machine.

| Machine | Model | Measured |
| ------- | ----- | -------- |
| Jetson Orin Nano Super 8 GB, the reference minimum | Qwen3.5-4B (Q4_K_M) on llama.cpp, 32k context ([setup](../contrib/jetson-orin-8gb/README.md#the-chat-model-llamacpp)) | about 18.5 tokens/s writing, 550 tokens/s reading the prompt. Pictures with FLUX.2 Klein 4B, 768 px in about 25 s, by swapping the two models in memory ([how](../contrib/jetson-orin-8gb/README.md)) |
| Laptop with an Intel Arc A370M (4 GB of VRAM) | the same model, llama.cpp on Vulkan | about 19.5 tokens/s writing, 250 tokens/s reading the prompt |
| A server with no GPU | a remote or cloud model | nothing to measure: the model is elsewhere |

Both measured in December 2026. The writing speed is after a short prompt;
after 4,000 tokens both write at about 17.5 tokens/s.

A Raspberry Pi is tested as a [voice satellite](../satellite/README.md); as the
server it needs its model elsewhere. On macOS `install.sh` registers a
LaunchAgent; we have no measurements there yet.

## Optional features

The core install needs only Python; extra tools light up when their system
dependencies are present:

| Feature | Tools | Needs |
|---|---|---|
| Web search & browsing | `web_search`, `browse_web`, `web_research`, `browser` | Node.js + Chrome/Chromium (`PUPPETEER_EXECUTABLE_PATH` honored). `browser` keeps its profile in `~/myagent/state/browser` |
| Reading files of every format ([readers](READERS.md)) | `file_read` | `poppler-utils` (PDF), `tesseract` (scans, text in pictures), `pandoc` (web pages), `libreoffice` (.doc, .xls, .ppt, OpenDocument), `imagemagick` (picture size); each optional, a reader without its program says so |
| Clicking on-screen text by name in a [Desktop channel](AGENTS.md#a-computers-desktop-over-vnc) | the channel's `<id>_desktop`, argument `target` | `tesseract` on the MyAgent host; without it the model points with x, y |
| Covering names written in a picture before a masked call sends it ([masking](PRIVACY.md#pictures)) | every model call whose *Privacy masking* is on | `tesseract` + `pillow` (both installed by `install.sh`, `pillow` with `onnxruntime`), and `pillow-heif` for the HEIC photos of an iPhone (also installed by `install.sh`). Without them a masked chat sends no picture, not an uncovered one, and says so under the reply |
| Sandbox for an agent's tools (*Run its tools in a sandbox*) | every tool the agent calls | Linux: `bubblewrap`. macOS: nothing, `sandbox-exec` is built in. See [SECURITY.md](SECURITY.md#sandboxed-agents) |
| Offline Wikipedia archives | `local_search`, `local_read` | `libzim`, installed by `install.sh` (`.zim` files only; Markdown/text notes need nothing). To repair it by hand: `server/.venv/bin/pip install libzim` |
| Speech to text (audio files, the chat's microphone, Telegram voice notes, voice satellites) | `file_read` (the Audio reader) | `ffmpeg` + `faster-whisper` (installed with the connectors plugin). The microphone button appears only when both are there, and only on `https://` or `localhost`: browsers open the microphone in a secure context only. |
| Spoken replies in the chat (*read replies* switch, *listen* button) | none, server side | `piper-tts` in the venv, installed by `install.sh`, and a voice in `~/myagent/cache/voices/` (`<name>.onnx` + `<name>.onnx.json` from [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices)) for the machine's language, offered by `install.sh`. More voices, and which one reads each language, in Settings → General → Voice. The chat reads in the language the user spoke (else the UI's); without a voice for it, the browser's own voice reads. |
| Image generation and editing | `generate_image`, `edit_image` | an image endpoint chosen in Settings → *Image generation*: a local `sd-server` (stable-diffusion.cpp) or AUTOMATIC1111 here or on another machine you trust, or OpenAI's Images API. Nothing to install: the model runs wherever the endpoint runs. |
| Background removal (cut the subject out onto a transparent, uniform or new background) | `remove_background` | `onnxruntime` + `pillow` in the venv, installed by `install.sh`; the 178 MB segmentation model is offered by `install.sh` or fetched on first use into `~/myagent/cache/models/`. Runs on the CPU, no image model needed. |

Missing dependencies never block startup: the tool fails when called, and
`./install.sh` tells you which ones are dark.

Once the server runs, **Settings → Diagnostics → Libraries** shows the same
list: a green tick or red cross per feature, what is missing, the fix. A Python
package (`pillow`, `faster-whisper`, `libzim`, `onnxruntime`, `numpy`,
`fastembed`, `opencv-python-headless` for faces in a picture) is installed by
the server's own python: the button, then a restart. A system program is a
distribution package; the page gives the sudo command under that
distribution's name (`poppler-utils`, `poppler` or `poppler-tools`, `tesseract`
or `tesseract-ocr`), picked from the platform it recognizes (`apt`, `dnf`,
`pacman`, `zypper`, Homebrew), or the names alone when it recognizes none. A
browser is named, never installed.

## First run

On first start MyAgent seeds `~/myagent/` with the bundled agents, models and
tools. Later runs overwrite nothing, so upgrading is safe and your edits
survive.

Every bundled agent runs on the model chosen in **Settings**. If that model
isn't answering, MyAgent runs the turn on whichever local backend *is*
reachable and says so above the answer. It never rewrites the setting and never
falls back onto a model with an API key.

What your local Ollama or llama.cpp serves and no model points at yet is
listed at the bottom of **Models**, under *On local servers*: **Add** registers
it as a chat model you can then open and change.

## Install modes

`./install.sh` is the one installer: Python venv, tool dependencies, service
registration. *What* it installs follows who runs it; it never takes sudo on
its own:

| How you run it | Code | State (`MYAGENT_HOME`) | Service | Runs as |
|---|---|---|---|---|
| `./install.sh` (Linux, no sudo) | `~/myagent/bin` | `~/myagent` | systemd **user** unit | you |
| `sudo ./install.sh` → **[1]** service account *(default)* | `/home/myagent/myagent/bin` | `/home/myagent/myagent` | system unit, `User=myagent` | `myagent` |
| `sudo ./install.sh` → **[2]**, or `--as-root` | `/opt/myagent` | `/root/myagent` | system unit, `User=root` | root |
| `./install.sh` (macOS) | the checkout | `~/myagent` | LaunchAgent | you |
| `./install.sh --dev` | the checkout | `~/myagent` | none; `server/.venv/bin/python server/main.py` | you, by hand |

`MYAGENT_INSTALL_DIR` overrides the code location in the first three modes;
`--port N` (or `MYAGENT_PORT`) picks the port, else the first free one from
8888 up, kept on later runs. Every mode is safe to re-run: runtime state lives
under the service user's `~/myagent`, never inside the code.

**Per-user (no sudo).** The service runs as you: what you can do, and no more.
Several users each get their own instance and port; ordinary file permissions
keep one user's agents out of another's home (see
[Several users on one machine](#several-users-on-one-machine)). A user unit
stops at logout; to survive reboots, `loginctl enable-linger $USER`
(may need sudo; `install.sh` says whether it is already on). Commands:
`systemctl --user status myagent`, `journalctl --user -u myagent -f`.

**Service account (sudo, default).** `install.sh` creates a system account
`myagent` (no login shell) and runs the service as it; `--service-user [NAME]`
picks this mode without the prompt, `NAME` for another account. The agents'
shell and file tools reach no real user's files. The admin who ran the install
joins group `myagent`, and the state tree is group-writable (`UMask=0002` in
the unit), so
`/home/myagent/myagent` is readable and editable without sudo after the next
login; secrets stay `0600`. Anything that must run *as the service user*
(plugins, `library/fetch.py`) goes through `sudo -u myagent …`; the installer
prints the commands.

**Root (sudo, `--as-root`).** For a box that is MyAgent's alone. The service
has every power on the machine, and so does every agent holding `shell_exec`
or a file tool: keep `MYAGENT_HOST=127.0.0.1`.

**Configuring the service.** The unit file is rewritten on every install (and
`./update.sh` reinstalls automatically), so never edit it. Environment
overrides (`MYAGENT_HOST`, `MYAGENT_API_KEY`, TLS, debug) belong in a drop-in,
which installs leave untouched:

```bash
systemctl --user edit myagent        # per-user install
sudo systemctl edit myagent          # service account or root
# [Service]
# Environment=MYAGENT_HOST=0.0.0.0
# Environment=MYAGENT_ALLOWED_HOSTS=pc.lan,myagent.example.com
systemctl --user restart myagent     # or: sudo systemctl restart myagent
```

`MYAGENT_ALLOWED_HOSTS` lists the names the server answers to: already
`localhost`, `127.0.0.1`, `::1` and this machine's own name, plus anything you
add, including **always** the name a reverse proxy forwards (the browser's
`Host` reaches the server unchanged). This stops a web page from reaching a
server on `127.0.0.1` through DNS rebinding; see [Security](SECURITY.md), and
a `403 Unknown Host` in the browser is this check.

An instance reachable under many names (several proxies, a LAN address, a VPN
address) writes `MYAGENT_ALLOWED_HOSTS=*`: the check is off and the API key is
the boundary, as for an install on `0.0.0.0` with no list. A server bound to
ONE address (`MYAGENT_HOST=` an IP) answers to that address and to the names
above, so a domain proxied to it belongs in the list.

On macOS the LaunchAgent is `~/Library/LaunchAgents/com.myagent.agent.plist`
(logs in `~/Library/Logs/myagent.log`), rewritten on every install: set
overrides by re-running `install.sh` with the environment you want.

The connectors plugin and the voice satellite have their own installers and are
not shipped by `install.sh`: see
[connectors/README.md](../connectors/README.md) and
[satellite/README.md](../satellite/README.md).

## Several users on one machine

MyAgent has no user accounts inside the app. Several people on one machine
means **one instance per system user**: each runs `./install.sh` without sudo,
as themselves, and gets a separate service.

**Separate for each user:** the service (`systemctl --user`), the port (see
[Install modes](#install-modes)), the state tree in their own `~/myagent`
(agents, model list, API key, conversations, memory, workspace, connector bots)
and the updates. The navbar shows the instance name and account it runs as.

**The boundary is the operating system.** The agents' shell and file tools run
as that user, reaching no more than that user. That is only as strong as the
home directories' permissions: check that they are not world-readable
(`ls -ld /home/*`, `chmod 750 ~`).

**Shared by everyone:**

- *The model backend.* Every instance talks to the same Ollama or llama.cpp
  server by default (`localhost:11434`, `localhost:8080`). Nothing breaks, but
  there is one GPU: concurrent requests queue on it.
- *The library, if you want.* ZIM archives are large and read-only, so they can
  live once in a common folder (e.g. `/srv/myagent-library`, readable by all).
  Each user points their instance at it with `MYAGENT_LIBRARY` in a drop-in
  (`systemctl --user edit myagent`). The semantic index stays per user, in
  `~/myagent/cache`.

**Each user does it for themselves:**

- Their own `loginctl enable-linger $USER` (above), or the instance stops at
  logout.
- Exposure on the LAN and the API key, in their own drop-in and Settings.
- Connector bots. One bot token must never be configured in two instances:
  Telegram delivers each message to only one of them, with no error.
- Their own clone of the repo: `install.sh` copies the code from the checkout,
  and another user's home is normally not readable.

**The service-account mode is not multi-user.** `sudo ./install.sh` makes ONE
instance under the `myagent` account. Everyone who has its API key is the same
user: same agents, conversations, memory. Use it when one person, or a team
that trusts each other, wants the agents kept out of real users' files. When
people must not see each other's chats, use per-user installs.

## Docker

The native install stays the reference: a dedicated account whose home is all
the agents can touch, or your own user, the agents then changing whatever you
can. The container is an alternative, for trying MyAgent without installing
anything, or where nothing may be installed, a host with no supported service
manager, a tighter box around the shell tools.

```bash
git clone https://github.com/speleoalex/myagent.git
cd myagent
docker compose up -d --build
```

Then open <http://localhost:8888>. The image is built from the clone by
`install.sh --dev` and carries what the bundled tools shell out to (Node,
Chromium, poppler, tesseract, pandoc, ffmpeg). It holds no model: the LLM
backend runs outside the container.

What differs from a native install:

- **State** is the volume `myagent-home`, the container's `~/myagent`. It
  survives `docker compose down` and a rebuild; `docker compose down -v`
  deletes it. A native install on the same machine has its own `~/myagent`:
  the two share nothing.
- **The agents see the container, not your machine.** They run unprivileged
  (uid 1000), and their shell and file tools reach the volume and nothing else.
  For a host folder, mount it (a commented example in `docker-compose.yml`).
- **Network.** The compose file uses the host's network: MyAgent listens on the
  host's `127.0.0.1:8888` and finds Ollama or llama.cpp on `localhost` with
  nothing to configure. That needs Linux, or Docker Desktop with *Enable host
  networking*. Otherwise use the commented lines in `docker-compose.yml`: the
  port is published on the host's loopback, an API key becomes mandatory
  (`MYAGENT_API_KEY=... docker compose up -d`), and the backend is at
  `http://host.docker.internal:<port>`, set under **Models** and **Settings**.
  On Linux the backend must then listen beyond `127.0.0.1`, or the container
  cannot reach it.
- **Clock.** Scheduled tasks follow the container's clock, UTC unless you set
  `TZ` (`TZ=Europe/Rome docker compose up -d`, or a `.env` file next to the
  compose file).
- **Updating** is rebuilding: `git pull && docker compose up -d --build`.
  `update.sh` and *Settings → Updates and plugins* do not apply.
- **Plugins** from Settings keep their code in the volume, but their Python
  requirements go into the image's virtualenv and are gone after a rebuild:
  install them again.
- **The library** is fetched inside the container:
  `docker compose exec myagent library/fetch.py --preset base`.

## Updating

From the git checkout, `./update.sh` fetches GitHub and compares by git
ancestry, never by date: only when GitHub is strictly ahead does it
fast-forward the checkout and re-run `install.sh` against the installed
service it finds (your user unit, or the system-wide one, with sudo and in the
mode it was installed). With local commits GitHub lacks, or uncommitted edits
to tracked files, **nothing is overwritten**: the script explains why and exits
with code 2. `--check` reports what would happen without changing anything;
`--no-deploy` updates the checkout only. When the checkout is up to date but
the installed copy is older (an install step that stopped, or `--no-deploy`),
it reinstalls. A reinstall also refreshes the connectors plugin under your own
`~/myagent`, or, with sudo, the service account's.

Run it as the checkout's owner, or with sudo: `sudo ./update.sh` is the way for
a service-account install whose checkout belongs to `myagent`; git then runs as
the owner, so `.git` never gets root-owned files. Only the reinstall runs as
root.

The same is in the UI, under *Settings → Updates and plugins*: *Check for
updates* runs `update.sh --check`, and *Install the update* runs `update.sh`
and reloads the page once the service is back. With *Check for updates at
startup* on (*Settings → General → This server*, off by default: a `git fetch`
to GitHub), the server runs the same check on start, and a newer version shows
as a red dot on the *Configuration* menu, with an entry leading to the page.
The installed copy knows its checkout because `install.sh` records it in the
unit (`MYAGENT_SOURCE_DIR`): re-run `install.sh` once on an older install. The
install button needs the checkout owned by the user the service runs as, and
one of:

- a per-user install (`systemctl --user`): the update runs as a
  `systemd-run --user` unit of its own, so it outlives the restart it causes and
  reinstalls the unit too;
- a system unit that does not run as root (the service account, or a user
  without a systemd session): `update.sh --code-only` refreshes the code and
  its dependencies as that user, leaves the unit as it is, and the server
  restarts itself in place once no answer is being generated. A version that
  changes the unit cannot go in that way: the page says so and shows
  `sudo ./update.sh`, which installs it, unit included.

A root or macOS service gets the check and the command. The output goes to
`~/myagent/logs/update.log`.

## Uninstalling

`./uninstall.sh` (from the git checkout) removes the **service and the code,
never your data**. Run it the way you installed: as yourself for a per-user or
macOS install, `sudo ./uninstall.sh` for the service-account or root install.
`--dry-run` prints the plan and changes nothing; `--yes` skips the confirmation.

It reads the installed unit (or LaunchAgent) to find what to remove (the unit
with its drop-ins, and the code directory it points at: venv, `node_modules`,
copied sources) and refuses to delete any directory that holds runtime data
(`config/`, `sessions/`, …), whatever the unit says. What stays: `~/myagent`
of the service user (agents, models, API key, sessions, memory, library,
workspace, connector state, plugins), the `myagent` service account and the LLM
backend's models. It prints the exact commands for the two things left to you
(`rm -rf` the data, `userdel -r myagent`). Reinstalling later with
`./install.sh` picks everything up as it was.

## Install it as an app

Open *Settings*: *Install app* is the first thing on the page, and MyAgent
installs like a native application: its own window, an icon in the launcher or
home screen, no address bar. The interface is cached, so it opens with the
network down; the agents still need the server.

On iPhone and iPad, Safari has no install button: use *Share → Add to Home
Screen*.

The installed app carries the server's name: *orin*, *Workshop*, whatever is
set as instance name under Settings → *General* → *This server*, or the host
name when nothing is. Two MyAgent servers on the same phone thus get two icons
with two names and the instance color as title bar, not two identical *MyAgent*
icons. The name is read at install time: after renaming a server, reinstall its
app.

### Sharing into the app (Android)

Once installed, MyAgent appears in the phone's share sheet: a file or link
shared from another app opens the chat with the file attached, or the link's
text and address in the box. Nothing is sent: what the file is for is yours to
say. Only an installed app appears in the sheet, so this needs the secure
connection below; iOS has no equivalent. An app installed earlier needs
removing and reinstalling: like the name, the share target is read from the
manifest at install time.

### Installing from another device

Browsers only offer this over a **secure connection**. `http://localhost:8888`
counts as one, so the default setup works as is; a LAN or VPN address in plain
http does not, and the browser withholds the install prompt and the offline
cache without explaining why (Settings says so instead of showing a button).

MyAgent can serve HTTPS itself, no reverse proxy involved:

```bash
MYAGENT_SSL_CERTFILE=/path/fullchain.pem MYAGENT_SSL_KEYFILE=/path/privkey.pem \
  server/.venv/bin/python server/main.py
```

(Omit `MYAGENT_SSL_KEYFILE` if the certificate file is a combined PEM.)

The certificate must be **trusted**, not merely present: with a self-signed one
you click through, the origin keeps a certificate error and Chrome refuses to
register the service worker, so no install and no offline. Three ways to a
trusted certificate for a private address:

- **`tailscale cert`**: a real certificate for your `*.ts.net` name, renewed
  automatically, trusted everywhere without touching a device.
- **Let's Encrypt via DNS-01**: point a domain you own at the private IP
  (`myagent.example.com` → `10.147.0.5`). The DNS challenge needs no inbound
  reachability, so it works for an address only your VPN can reach.
- **[mkcert](https://github.com/FiloSottile/mkcert)**: a local CA, quick on
  your own machines, fiddly on a phone.

On Chrome, if a VPN already encrypts the traffic (WireGuard, Tailscale,
ZeroTier), add the origin to
`chrome://flags/#unsafely-treat-insecure-origin-as-secure`, once per browser.
Safari has no such flag, so an iPhone needs a real certificate.

## Hosting the UI elsewhere

By default MyAgent serves its own UI, and the UI talks to the origin it was
loaded from; nothing to configure. The UI is plain static HTML (`ui/`), so any
web server can host it, at any path (asset references are relative): copy the
`ui/` folder to an Apache/nginx document root and tell it where the API lives.

1. **Point the UI at the server**: in *Settings → General → Appearance → Advanced → MyAgent server*, or by
   opening the UI once as
   `http://apache-host/myagent/?server=http://myagent-host:8888`
   (stored in the browser and stripped from the URL, like `?api_key=`; an empty
   `?server=` resets it to same-origin).
2. **Let the browser through**: cross-origin calls need the server's CORS
   consent: start MyAgent with `MYAGENT_CORS_ORIGINS=http://apache-host`
   (comma-separated list, `*` for any). Unset, the API stays same-origin only,
   the right default for a single server.

Remember that the server must also be reachable from the browser's machine
(`MYAGENT_HOST=0.0.0.0` + an API key; see
[Security](../README.md#security)).

## Troubleshooting

- **"No model can answer yet"** on the home page: nothing is listening. Start
  Ollama (`ollama serve`) or a llama.cpp server, then reload.
- **Your backend is on another port or host**: set its address under
  **Models**, or the base URLs under **Settings**.
- **`Address already in use`**: something else has 8888:
  `MYAGENT_PORT=8899 server/.venv/bin/python server/main.py`.
- **`Unknown Host` (403) in the browser**: the name is not in
  `MYAGENT_ALLOWED_HOSTS` (a LAN name, or the public name a reverse proxy
  forwards). Add it, comma-separated, in the drop-in.
- **"Installed, but the service is NOT answering"**: `install.sh` does not
  claim success on a service it cannot reach: after starting the unit it polls
  the port for 20 seconds, and when nothing replies prints the last 20 log
  lines instead of the usual report. The usual causes are a port taken by
  another process and a tool dependency that fails at import. The full log is
  `journalctl --user -u myagent -e` (`sudo journalctl -u myagent -e` for a
  system-wide install).
- **A tool "works" in a terminal but not from an agent**: check its `run` is
  executable and its shebang points at an interpreter that has its
  dependencies; a service `PATH` is minimal. See [TOOLS.md](TOOLS.md).
- **Everything is stale after an upgrade**: the UI shell is cached by the
  service worker. *Settings → Diagnostics* has a "clear the cache and reload"
  button.
