# Security

> **MyAgent includes tools that execute shell commands as the server user, and
> by default nothing confines them.** That is why the API binds to `127.0.0.1`
> by default: treat the API as a shell on the machine. A
> [sandbox](#sandboxed-agents) can be switched on per agent: it limits that
> agent's tools, not what someone who reaches the API can do.

## The threat model

One trusted user per instance: no accounts, no roles, no per-agent
permissions beyond the tools you grant (their
[worth](#what-a-tool-grant-guarantees) depends on the tools). Several people on
one machine get one instance each, under their own system user
([INSTALL.md](INSTALL.md#several-users-on-one-machine)). Anyone who reaches an
instance's API can:

- run shell commands and read/write files as the server user;
- read your conversations, your library and your address book;
- reconfigure agents, including granting them more tools.

The only real boundary is **who can reach the port** and, on a shared machine,
**which OS user the service runs as**: that user's permissions are the agents'.
`install.sh` without sudo runs it as you (your files, only yours); with sudo, as
a dedicated `myagent` account whose home is all the agents can touch
([INSTALL.md](INSTALL.md#install-modes)).

**The chat's WebSocket** (`/api/chat/presence`) has the same checks as the API,
plus one: the `Origin` must be this server or one of `MYAGENT_CORS_ORIGINS`,
because browsers let any page open a WebSocket to any address. The key travels in
its first message, never in the URL.

**DNS rebinding.** A web page you visit can point a name it controls at
`127.0.0.1`, and the browser then sends it requests the page can read as its
own. Only the `Host` header tells them apart, so the server answers only to
`localhost`, `127.0.0.1`, `::1`, this machine's own name and the names in
`MYAGENT_ALLOWED_HOSTS`; anything else gets a `403`. A server bound to every
interface (`MYAGENT_HOST=0.0.0.0`) with no list, or with
`MYAGENT_ALLOWED_HOSTS=*`, accepts any name: there the API key is the boundary.
How to set the list: [INSTALL.md](INSTALL.md#allowed-hosts).

Two bundled agents hold `shell_exec` and are reachable by delegation, **System
Administrator** and **Coder**, where an everyday "write me a script" lands.
Anything that reaches Master can steer a delegation: a web page a research agent
fetched, a message from a connector, a document you handed it. To stop that, set
`callable: false` on either agent (its **Delegation** tab, under *Advanced*); you
can still select it yourself in the chat.

## What a tool grant guarantees

An agent runs only the tools on its list; any other call is refused, whatever
the model asks and however it entered the context. For an agent whose tools
are all confined (web search, library, memory, image generation) the list is a
real limit.

It stops being one when the list holds a tool that can change MyAgent itself;
each is full control of the instance:

| Tool | Why |
|---|---|
| `shell_exec` | Runs any command as the server user. |
| `file_write`, `file_edit`, `file_append`, `file_move` | Paths are not confined to the workspace: the agent can rewrite `~/myagent/config/agents/*.json`, drop a new tool into `~/myagent/tools` or a [reader](READERS.md) into `~/myagent/readers`: code that runs at the next call. |
| `manage_tools` | Writes code that the server then runs. |
| `manage_agents` | Edits the tool list of any agent. |
| `manage_code` | Changes the server's own code. Checked, on trial and undoable ([Code on trial](CONFIGURATION.md#code-on-trial)), but code that runs as the server user. With a GitHub token in its settings it also publishes a proposal nobody could keep, or one it is asked to publish: the patch and its one-line reason become a public pull request. |
| `manage_addons` | Installs add-ons from the catalog: tools the server then runs. |
| `manage_mcp` | Adds MCP servers: a `stdio` one is a command the server runs. |
| `browser` | Opens `file:` addresses and pages on this machine: it can read the API key and then use the web UI like you do. |
| `call_agent` | Toward an agent that holds any of the above. The caller writes the message, the called agent's tools do the work. |
| An MCP server | Whatever its tools can do. |

- **Privilege follows delegation.** An agent reaches its own tools plus those of
  every agent it may call or schedule tasks for. Master holds no shell and no web
  tools, yet may delegate to Coder, System Administrator and Web Researcher.
- **Reading is not confined either.** `file_read` reads every file the server
  user can read, `~/myagent/config/api_key` and tool settings included.
  `browse_web` opens `http` and `https` only, so a page cannot talk the model
  into "visiting" `file:///…/config/api_key`.

`http_request` is the enforced exception: it refuses to talk to this server's
own API, under any name and through redirects, so an agent holding only that
tool (Home Automation) cannot give itself more, though it still reaches every
other service on the machine and LAN. A reverse proxy in front of MyAgent is a
second address for the same API: set an API key with one.

`network_scan` maps what answers on the network: TCP connections to the ports
of its table, on private addresses only, at most a /22 per call. That is a port
scan, and a network you do not run (an office, a VPN shared with others) may
treat it as an attack: keep it off the agents there and do not lend it.

**From a messaging channel MyAgent cannot be changed.** In a turn from Telegram,
mail or a satellite, `manage_agents`, `manage_tools`, `manage_code`,
`manage_addons` and `manage_mcp` are neither offered nor run, for the agents it
calls and the jobs it launches too: whoever writes to the bot is not necessarily
you, and a channel has no *Keep* button. Ask in the web chat. A scheduled task
may use them, behind a restore point, and you are told what changed
([Autonomy](AUTONOMY.md#guard-rails)). `shell_exec` and the file tools reach the
same files: an agent reachable from a channel should not hold them either, if
that matters.

**Tools lent to a web chat.** A web chat can switch on, for itself only, a tool
its agent lacks ([how](TOOLS.md#tools-for-one-chat-the-)). Tools that change
MyAgent are never lent. The agent's sandbox and the tool's own checks still
apply. Lending `shell_exec` or a file tool gives that chat everything above.

If two people need different levels of trust, each gets their own instance under
their own user.

## Sandboxed agents

*Run its tools in a sandbox* (agent form, under the tool list) is off by
default; on, every tool that agent calls runs confined by the operating system:
bubblewrap on Linux, `sandbox-exec` on macOS. It needs no root or second
account, so it works in the default per-user install.

Inside the sandbox a tool:

- **cannot read MyAgent's own data**: `config/` (agents, models, API keys,
  tool settings), conversations, memory, tasks, plugins, logs, and the state
  folders of the other tools;
- **can write only** in the workspace, in the agent's folder, in its own state
  folder and in a temporary directory thrown away at the end;
- **cannot reach the rest of your session**: no SSH agent, no session bus, no
  display; on Linux it sees no process but its own, so it cannot signal the
  server or read its environment. A timeout or *Stop* kills everything the
  tool started.

Everything else stays readable, your home directory included: tools need the
interpreters and libraries. The sandbox protects MyAgent and confines
writes; it does not hide your documents.

What it does not cover:

- **The network.** Web and LAN tools keep working, so MyAgent's API is still
  reachable over loopback. Set an [API key](#api-key): its file is hidden in
  the sandbox, and without one the form warns.
- **Tools that are part of the server.** Memory, notifications, tasks and
  delegation run in the server process, under its rules; so do MCP servers,
  separate programs.
- **The workspace itself.** If you moved it to your whole home directory, a
  sandboxed tool can write your shell profile and your autostart files.
- **Tasks scheduled for other agents.** An agent allowed to do that (a separate
  permission) makes another run later, outside the sandbox.

The sandbox follows delegation: an agent called by a sandboxed one is sandboxed
for that call, whatever its setting.

It fails closed: if bubblewrap is missing, or the kernel refuses unprivileged
namespaces (some containers, hardened distributions), the agent's tools
answer `ERROR: Sandbox unavailable` rather than run unconfined. The server
checks with a real probe, not for the binary, and the agent form shows the
result. `browser` keeps Chrome open between calls and cannot work in a sandbox:
a sandboxed agent that calls it gets an error.

The macOS profile applies the same file rules, tested less than the Linux one.

## Device tools

With *Can use the tools of the user's device*, an agent can look at your screen,
read your position and take photos, but only what you switched on in the chat
and only while that is on. Of the bundled agents only Master has it. These tools run in your browser, so the
[sandbox](#sandboxed-agents) does not apply.

- **Where it goes.** The picture or position goes to the answering model;
  with a cloud model it leaves the machine, and the chat's **+** menu says so.
  With [masking](PRIVACY.md#pictures) on, the names and numbers the OCR reads
  in the picture are covered before it leaves, and a picture no OCR can read
  is not sent.
- **What is kept.** Screen captures and photos are saved in the workspace
  under `_resources/`, like every tool-delivered file, and stay
  until you delete them; deleting a chat does not remove them.
- **A screen holds other people's data too**: a capture includes mail,
  messages, passwords in clear.
- **Hidden instructions.** A page on your screen can carry text written for the
  model; give this switch only to agents whose tools you trust with what they
  see.
- **Who can declare a tool.** Any client holding the API key can send its own
  definitions; the same key can already create tools on the server.
- **The browser extension acts as you.** In its side panel the agent opens,
  reads, clicks and fills in pages in your logged-in browser, so a page can
  carry instructions that make it click or send. Only the chat in the panel gets
  these tools, only while its *Browser tab* label is on: a website that frames
  MyAgent gets nothing. With *Tools usable by other devices* on (off by
  default, set on the device itself), messages written in that chat from another
  device use every tool that is on there, possibly with nobody watching: the
  tab, and the screen, position and camera if they are on. It goes on in its tab while you look at another: watch
  it, and choose the task you use it for.

A satellite's tools differ in one way: they reach the agent from
**any** turn, including scheduled tasks and Telegram, with nobody watching. Its
`shell` tool is full control of that PC as the satellite's user, and `camera`
photographs the room without anyone noticing: the webcam light, if any, is on
for a second.

- **Switched on at the device only.** The satellite refuses `tools` and
  `location` in `PUT /config` unless the request comes from the device itself,
  so neither the server nor a shared-key holder can turn the shell on remotely;
  once it is on, the shared key is enough to use it.
- **The shared key travels in clear** over plain HTTP: keep a satellite with
  the shell on in a trusted network, or reach it over a VPN (ZeroTier,
  WireGuard).
- **Hidden instructions** weigh more here: an agent that reads web pages or
  mail and holds the shell can be told to run a command.

The tools of a [Device channel](AGENTS.md#devices-that-offer-their-own-tools)
also reach, from any turn, the agents the channel names. MyAgent passes on the
arguments the model wrote: a tool that acts (opens a valve, unlocks a door)
deserves a satellite shell's care. Its shared key travels in clear too.

A [Desktop channel](AGENTS.md#a-computers-desktop-over-vnc) lets its agents do
on a computer whatever the logged-in user can, without a password prompt where
that session needs none (on KDE neon, updating Flatpak applications and
scheduling system updates). VNC encrypts neither the password, of which it reads
8 characters, nor the screen, and answers anyone who has the password: open its
port in a firewall to the MyAgent host only. The tool works only in turns somebody
watches: no scheduled task or autonomous wake gets it, nor the agents and jobs
they start.

## API key

By default the API has no authentication. Before exposing it beyond localhost,
set a key: every `/api` request then needs it, in an
`Authorization: Bearer <key>` header, an `?api_key=<key>` query parameter, or
HTTP Basic's password (the username is ignored — the scheme WebDAV clients
speak; see [Files served to the browser](#files-served-to-the-browser)).

The web UI asks for the key on first use, or open
`http://host:8888/?api_key=<key>` once; the browser stores it and strips it
from the URL. *Log out* in the *Configuration* menu (shown when the
browser holds a key) makes that browser forget it, e.g. on a shared or lost
device; the key stays valid until you change it in *Settings → API key*.

Two ways to set it, **not** interchangeable:

- **Settings → API key** generates, changes or removes it. Stored in
  `~/myagent/config/api_key` (`0600`), it takes effect on the next request, no
  restart, so in-flight turns survive. The page also shows the `?api_key=` link
  for another device.
- **`MYAGENT_API_KEY`** pins it at the deployment level (systemd drop-in,
  container env, read-only install). When set it **wins**; the Settings box turns
  read-only: an API call does not overwrite the process's own configuration.

A key with spaces is rejected: it travels in a header and a query parameter,
and one of the two would silently eat it.

If the key file exists but cannot be read (a `chmod`, a restore with the wrong
owner), the answer depends on where the server listens: on loopback it fails
open with a warning, since refusing every request would lock you out; anywhere
else it fails closed, answering `401` until the file is readable.

For anything internet-facing, prefer an authenticating reverse proxy on top:
an API key is a lock, not a security perimeter.

## Transport

Over plain http the key travels in clear. Keep the traffic inside a VPN, or
give MyAgent a certificate and let it serve HTTPS itself:
`MYAGENT_SSL_CERTFILE` / `MYAGENT_SSL_KEYFILE`, no reverse proxy required. See
[INSTALL.md](INSTALL.md#installing-from-another-device), which also covers how
to get a *trusted* certificate for a private address (a self-signed one you
click through is not enough for the browser).

## Exposing it on the network

If you set `MYAGENT_HOST=0.0.0.0`, set an API key in the same change.

## MCP servers

Adding a server with the `stdio` transport means **MyAgent runs that command
locally**, as the server user, and its tool descriptions become part of your
agents' prompts: a prompt-injection surface as well as a code-execution one.
Only add servers you trust. See [MCP.md](MCP.md).

## Files served to the browser

`GET /api/files/{path}` serves workspace files read-only (how a tool's images
and pages reach the browser). `GET /api/browse` lists a folder of the server's
disk and `GET /api/browse/raw` serves one file: that is the **Files page**
(`#/files`), which walks the whole disk because whoever holds the key already
reaches it through the agents' file and shell tools. Both are read-only and
behind the API key like the rest of `/api/`.

`/api/webdav` mounts the working folder, the account's home and the agents'
folders, and nothing else, as a read-only WebDAV volume. It is **off by default**
(`webdav_enabled` in `settings.json`, switched from the Files page), and answers
`404` while off: a mount is a persistent credential and an enumerable tree for
every program on the PC. Write methods answer `405`, paths are confined to their
root after `realpath`, and a symlink that leaves the root is neither served nor
listed. The credential is the API key as HTTP Basic's password, readable on the
wire over plain HTTP; with no key set the mount is open, like the rest of the API.

Every served file carries `Content-Security-Policy: sandbox allow-scripts`
(`app/file_serving.py`), so a generated HTML page runs in an **opaque origin**:
scripts work, but it cannot read the UI's localStorage, where the API key lives,
or make authenticated calls. The chat opens HTML through `viewer.html`, which
fetches with the key in a header: the key never enters a URL. Image tags do
append `?api_key=`; those URLs are built at render time and never persisted.

The UI carries its own `Content-Security-Policy` (`main.py`, `_SHELL_CSP`):
scripts and styles only from this server, images also `data:` and `blob:`, the
API of a "MyAgent server" hosted elsewhere over http/https, and only this
origin, the browser extension or VS Code may frame it. `api_key=` is masked in the access
log.

## Published web apps

MyAgent never serves `public_html`: the web apps agents write there reach the
internet only through a web server you configure ([WEB-PUBLISHING.md](WEB-PUBLISHING.md)).
Whatever an agent writes into that folder is public by design, with no login.
If the web server runs PHP, it must do so in its own pool, as the web server's
user: a script then cannot read the MyAgent account's files, its API keys and
conversations among them. Never run that PHP as the account MyAgent runs as.

## What leaves the machine

MyAgent has no account and no analytics. Traffic to the outside comes only from:

- a remote model, if you configure one: the prompts go to that provider.
  With [masking](PRIVACY.md) on, personal data and secrets go as
  placeholders;
- the web tools of the **Web Researcher** agent (search and page reading).
  Disable or delete that agent on a box that must stay offline;
- the Telegram and email channels, and remote MCP servers, if you add them;
- the authorization of an MCP server: you press *Authorize*, the browser goes to
  the provider, and the consent screen sees who is asking (this installation's
  address) but no conversation;
- downloads you start: library archives, add-ons, plugins, updates;
- the check for updates, when you press its button or switch on the one at
  startup.

Conversations, documents and device commands stay under `~/myagent/`.
`network_scan` talks to the local network only.

## Where the secrets are

| What | Where | Mode |
|---|---|---|
| API key of this server | `~/myagent/config/api_key` | `0600` |
| Model API keys (OpenAI, Anthropic …) | `~/myagent/config/models/*.json` | `0600` |
| MCP tokens and headers | `~/myagent/config/mcp/*.json` | `0600` |
| MCP OAuth tokens (access and refresh) | `~/myagent/config/mcp/tokens/` | `0600` |
| Bot tokens, device keys | `~/myagent/connectors/bindings/` | `0600` |

The API returns all of them as they are, plus tool settings marked `secret`:
whoever holds this server's API key can always see a saved key, and the forms
cover each one until its eye is pressed. Agents do not get them this way:
`http_request` refuses this server's own API. On a write, `********` means "keep
the stored value" and is never stored.

Bot tokens stay out of logs too: the request URLs of httpx errors, which for
Telegram contain the token, are redacted.

## Backups contain everything

`~/myagent/config/` and `~/myagent/connectors/` hold every credential above.
Encrypt the backup, or keep it somewhere as trusted as the machine itself.
