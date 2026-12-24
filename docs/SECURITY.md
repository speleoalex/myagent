# Security

> **MyAgent includes tools that execute shell commands as the server user, and
> by default nothing confines them.** That is what makes "a tool is a folder
> with a `run` script" powerful, and it is why the API binds to `127.0.0.1` by
> default. Treat the API as equivalent to a shell on the machine. A
> [sandbox](#sandboxed-agents) can be switched on for single agents: it limits
> what that agent's tools can do, not what someone who reaches the API can do.

## The threat model

One trusted user per instance. There are no accounts, no roles and no
per-agent permissions beyond which tools you grant (and
[what that grant is worth](#what-a-tool-grant-guarantees) depends on the
tools); several people on one
machine get one instance each, under their own system user (see
[INSTALL.md](INSTALL.md#several-users-on-one-machine)). Anyone who can reach an
instance's API can:

- run shell commands and read/write files as the server user;
- read your conversations, your library and your address book;
- reconfigure agents, including granting them more tools.

So the only real boundary is **who can reach the port** — and, on a shared
machine, **which OS user the service runs as**: that user's permissions are the
agents' permissions. `install.sh` without sudo runs it as you (your files, and
only yours); with sudo it offers a dedicated `myagent` account whose home is
all the agents can touch. See [INSTALL.md](INSTALL.md#install-modes).

"Who can reach the port" includes a web page you visit, unless the server says
otherwise: a page can point a name it controls at `127.0.0.1`, and the browser
then makes requests the page can read, thinking they are its own. That is DNS
rebinding, and no header distinguishes it from a local request — the `Host`
name does. So the server answers only the names it was installed under:
`localhost`, `127.0.0.1`, `::1`, this machine's own name, and whatever you list
in `MYAGENT_ALLOWED_HOSTS`; anything else gets a `403` (`config.host_allowed`,
`main.py`). A server bound to every interface (`MYAGENT_HOST=0.0.0.0`) with no
list accepts any name, because there is no sensible default for it and
rebinding adds nothing an attacker could not already reach directly: there,
the API key is the boundary. That is also what `MYAGENT_ALLOWED_HOSTS=*` says
explicitly — the right setting for an instance reachable under many names
(several proxies, a LAN address, a VPN address), where listing them would only
be a list to keep in step with DNS.

Two of the bundled agents hold `shell_exec` and are reachable by delegation —
**System Administrator** and **Coder** — and Coder is the natural destination
for an everyday "write me a script" request. That does not add a capability the
platform did not already have, but it does make shell execution a routine path
rather than one you pick deliberately. It matters because anything that reaches
Master can try to steer a delegation: a web page a research agent fetched, a
message arriving through a connector, a document you handed it. If that is more
than you want, set `callable: false` on either agent (its **Delegation** tab, under *Advanced*) —
you can still select it yourself in the chat.

## What a tool grant guarantees

An agent runs only the tools on its list. A call to any other tool is refused,
whatever the model asks for and however the request got into its context. For
an agent whose tools are all confined (web search, the library, memory, image
generation) the list is a real limit.

It stops being one when the list holds a tool that can change MyAgent itself.
Each of these is equivalent to full control of the instance:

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

Two consequences are easy to miss:

- **Privilege follows delegation.** Master holds no shell (it does hold the
  file tools and `browser` of the table above), but it may delegate
  to Coder and System Administrator, which do. What an agent can reach is its
  own tools plus those of every agent it may call, and the same holds for an
  agent allowed to schedule tasks for others.
- **Reading is not confined either.** `file_read` reads every file the server
  user can read, `~/myagent/config/api_key` and the tools' saved settings
  included. `browse_web` can load pages served by this machine; it opens
  `http` and `https` only, so the key file itself is not one of them — a page
  that talks the model into "visiting" `file:///…/config/api_key` gets an
  error. (`browser` does open `file:` addresses, deliberately: see the table
  above.)

`http_request` is the exception that is enforced: it refuses to talk to this
server's own API, under any name and through redirects, so an agent that holds
only that tool (Home Automation) cannot give itself more. It still reaches
every other service on the machine and on the LAN, which is its job. A reverse
proxy in front of MyAgent is a second address for the same API: set an API key
when you use one.

`network_scan` maps what answers on the network: TCP connections to the ports
of its table, on private addresses only and at most a /22 per call. That is a
port scan, and a network you do not run (an office, a VPN shared with others)
may treat it as an attack: there, keep it away from the agents and do not lend
it.

**From a messaging channel MyAgent cannot be changed.** In a turn that comes
from Telegram, mail or a satellite (and in the agents it calls and the jobs it
launches) the tools that change MyAgent itself, `manage_agents`,
`manage_tools`, `manage_code`, `manage_addons` and `manage_mcp`, are not
offered, and a call to one is
refused: whoever can write to the bot is not necessarily you, and a channel
has no *Keep* button. Ask for those changes in the web chat. A scheduled task
may still use them, behind a restore point, and you are told what it changed
([Autonomy](AUTONOMY.md#guard-rails)). This holds for those tools only:
`shell_exec` and the file tools reach the same files, so an agent you talk to
from a channel should not hold them either if that matters to you.

**Tools lent to a web chat.** A web chat can switch on, for that chat only, a
tool its agent does not hold (the **+** left of the message box, or the
`tools` field of the chat request). The menu marks such a tool *lent*. The
agent may then call it in that chat as if it held it. Lending exists only in
the web chat, which is reached only with the API key. A channel, a scheduled
task or a background job never lends, and an agent called from the chat does
not inherit what was lent. The tools that change MyAgent are never lent:
grant them on the agent's page, where the grant shows. The
agent's sandbox and the tool's own checks still apply. Lending `shell_exec` or
a file tool gives that chat everything the table above says.

None of this is a sandbox: that is a separate switch, described next. And if
two people need different levels of trust, give each their own instance under
their own system user.

## Sandboxed agents

*Run its tools in a sandbox* (agent form, under the tool list) is off by default. Switched
on, every tool that agent calls runs confined by the operating system:
bubblewrap on Linux, `sandbox-exec` on macOS. No root and no second account are
needed, so it works in the default per-user install.

Inside the sandbox a tool:

- **cannot read MyAgent's own data**: `config/` (agents, models, API keys,
  tool settings), conversations, memory, tasks, plugins, logs, and the state
  folders of the other tools;
- **can write only** in the workspace, in the agent's folder, in its own state
  folder and in a temporary directory that is thrown away at the end;
- **cannot reach the rest of your session**: no SSH agent, no session bus, no
  display, and on Linux it sees no process but its own, so it cannot signal the
  server or read its environment. A timeout or *Stop* kills everything the
  tool started.

Everything else stays readable, your home directory included, because tools
need the interpreters and libraries installed there. The sandbox protects
MyAgent and confines writes; it does not hide your documents from the agent.

What it does not cover:

- **The network.** Web and LAN tools keep working, so MyAgent's API is still
  reachable over loopback. Set an [API key](#api-key): its file is hidden in
  the sandbox, and without one the form shows a warning.
- **Tools that are part of the server.** Memory, notifications, tasks and
  delegation run in the server process, under the server's own rules. So do
  MCP servers, which are separate programs.
- **The workspace itself.** If you moved it to your whole home directory, a
  sandboxed tool can write your shell profile and your autostart files.
- **Tasks scheduled for other agents.** An agent allowed to do that (a separate
  permission) makes another agent run later, outside the sandbox.

The sandbox follows delegation: an agent called by a sandboxed one is sandboxed
for that call, whatever its own setting.

It fails closed. If bubblewrap is missing, or the kernel refuses unprivileged
namespaces (some containers, some hardened distributions), the agent's tools
answer `ERROR: Sandbox unavailable` instead of running unconfined. The server
checks this by running a real probe, not by looking for the binary, and the
agent form shows the result. The `browser` tool keeps Chrome open between calls
and cannot work in a sandbox: a sandboxed agent that calls it gets an error.

The macOS profile applies the same file rules, but has been tested less than
the Linux one.

## Device tools

An agent with *Can use the tools of the user's device* can look at your screen,
read your position and take photos, but only what you switched on in the chat
and only while it is on. The tools run in your browser, so the
[sandbox](#sandboxed-agents) does not apply to them.

- **Where it goes.** The picture or the position is handed to the model that
  answers. With a cloud model it leaves the machine: the chat's **+** menu
  says so. With [masking](PRIVACY.md#pictures) on, the names and the numbers
  the OCR can read in the picture are covered before it leaves, and a picture
  that cannot be read is not sent.
- **What is kept.** Screen captures and photos are saved in the workspace
  under `_resources/`, like every file a tool delivers to the chat, and stay
  there until you delete them. Deleting a chat does not remove them.
- **A screen holds other people's data too.** A capture includes whatever was
  on it: mail, messages, passwords in clear.
- **Hidden instructions.** A page on your screen can carry text written for the
  model. Give this switch to agents whose tools you would trust with what
  they see.
- **Who can declare a tool.** Any client holding the API key can send its own
  definitions. That is nothing new: the same key already lets it create tools
  on the server.
- **The browser extension acts as you.** In its side panel the agent opens,
  reads, clicks and fills in pages in your logged-in browser, so a page can
  carry instructions that make it click or send something. Only the chat in
  the panel gets these tools, and only while its *Browser tab* label is on.
  The chat accepts them only from an extension page: a website that frames
  MyAgent gets nothing. Use it with an agent and a task you are watching.

A satellite's tools are different in one way that matters: they reach the
agent from **any** turn, including scheduled tasks and Telegram, with nobody
watching. Its `shell` tool is full control of that PC as the satellite's user,
and its `camera` tool takes a photo of the room without anyone noticing: the
light of the webcam, if it has one, is on for a second.

- **Switched on at the device only.** The satellite refuses `tools` and
  `location` in `PUT /config` unless the request comes from the device itself,
  so neither the server nor anyone holding the shared key can turn the shell
  on remotely. Once it is on, the shared key is enough to use it.
- **The shared key travels in clear** over plain HTTP. Keep a satellite with
  the shell on in a network you trust, or reach it over a VPN (ZeroTier,
  WireGuard).
- **Hidden instructions** weigh more here: an agent that reads web pages or
  mail and holds the shell can be told to run a command. Give the switch to
  agents that do not read what strangers wrote.

The tools of a [Device channel](AGENTS.md#devices-that-offer-their-own-tools)
also reach their agents from any turn, and only the agents the channel names.
What a tool does is the device's business: MyAgent passes on the arguments the
model wrote. A tool that acts (opens a valve, unlocks a door) deserves the
care of a satellite's shell, and its shared key travels in clear the same way.

A [Desktop channel](AGENTS.md#a-computers-desktop-over-vnc) gives its agents
a computer's screen, mouse and keyboard over VNC: an agent with it can do on
that computer whatever the user logged in there can. The VNC server there
answers anyone who has the password, not only MyAgent; VNC encrypts neither
the password (of which it reads 8 characters) nor the screen. Let a firewall open its port
to the MyAgent host only, and never to the internet. The tool is declared
`attended`: a scheduled task or an autonomous wake is never offered it, nor
are the agents and jobs they start, so it acts only while somebody is
watching. Do not count on a password prompt as the brake: whatever that
session may do without one (on KDE neon, updating Flatpak applications and
scheduling system updates), the agent may do as well.

## API key

By default the API has no authentication. Before exposing it beyond localhost,
set a key: every `/api` request then requires it, either as an
`Authorization: Bearer <key>` header or as an `?api_key=<key>` query parameter.

The web UI asks for the key on first use — or open it once as
`http://host:8888/?api_key=<key>`, and the key is stored in the browser and
stripped from the URL. *Log out* in the *Configuration* menu (shown when the
browser holds a key) makes that browser forget it, e.g. on a shared or lost device; the key
itself stays valid until you change it in *Settings → API key*.

Two ways to set it, and they are **not** interchangeable:

- **Settings → API key** generates, changes or removes it from the UI. Stored
  in `~/myagent/config/api_key` (`0600`), it takes effect on the next request —
  no restart, so in-flight turns survive. The page also shows the `?api_key=`
  link to open on another device.
- **`MYAGENT_API_KEY`** pins it at the deployment level (systemd drop-in,
  container env, read-only install). When set it **wins**, and the Settings box
  turns read-only: the process's own configuration is not something an API call
  gets to overwrite.

A key containing spaces is rejected: it travels both in a header and in a query
parameter, and one of the two would silently eat it.

If the key file exists but cannot be read (a `chmod`, a restore with the wrong
owner), the answer depends on where the server listens: on loopback it fails
open, with a warning, because refusing every request would lock you out of
your own machine; bound anywhere else it fails closed and answers `401` to
everything until the file is readable again.

For anything internet-facing, still prefer an authenticating reverse proxy on
top. An API key is a lock on a door, not a security perimeter.

## Transport

Over plain http the key travels in clear on every request. Either keep the
traffic inside a VPN, or give MyAgent a certificate and let it serve HTTPS
itself — `MYAGENT_SSL_CERTFILE` / `MYAGENT_SSL_KEYFILE`, no reverse proxy
required. See
[INSTALL.md](INSTALL.md#installing-from-another-device), which also covers how
to get a *trusted* certificate for a private address (a self-signed one you
click through is not enough for the browser).

## Exposing it on the network

If you set `MYAGENT_HOST=0.0.0.0`, set an API key in the same change. The two
belong together; the systemd unit written by `install.sh` says so in a comment
right above the line.

## MCP servers

Adding a server with the `stdio` transport means **MyAgent runs that command
locally**, as the server user, and its tool descriptions become part of your
agents' prompts — a prompt-injection surface as well as a code-execution one.
Only add servers you trust. See [MCP.md](MCP.md).

## Files served to the browser

`GET /api/files/{path}` serves workspace files read-only (it is how images and
pages a tool delivered to the chat reach the browser). It sits behind the API
key like the rest of `/api/`, and grants nothing the key holder could not
already read through an agent with `file_read`. Every response carries
`Content-Security-Policy: sandbox`, so a generated HTML page opened from there
runs in an **opaque origin**: its scripts work, but it cannot read the UI's
localStorage (where the browser keeps the API key) or make authenticated calls.
The chat opens HTML resources through `viewer.html`, which fetches with the key
in a header and renders in a sandboxed iframe — the key never enters a URL.
Image tags do append `?api_key=` (an image cannot read its own URL); those URLs
are built at render time and never persisted.

The UI itself carries a `Content-Security-Policy` too (`main.py`,
`_SHELL_CSP`): scripts and styles only from this server, images also `data:`
and `blob:`, the API of a "MyAgent server" hosted elsewhere over http/https,
and only this origin or the browser extension may frame it. Nothing in
`index.html` is inline, so the policy needs no exception — a page that ever
grows one would have to say so here. `api_key=` in the access log is masked at
module level, so it is redacted whichever way the process was started
(`python server/main.py` or `uvicorn server.main:app`).

## Published web apps

MyAgent never serves `public_html`: the web apps agents write there reach the
internet only through a web server you configure ([WEB-PUBLISHING.md](WEB-PUBLISHING.md)).
Whatever an agent writes into that folder is public by design, with no login.
If the web server runs PHP, it must do so in its own pool, as the web server's
user: a script then cannot read the MyAgent account's files, its API keys and
conversations among them. Never run that PHP as the account MyAgent runs as.

## What leaves the machine

MyAgent has no account, no analytics and no update check until you press the
button in Settings. Traffic to the outside comes only from:

- a remote model, if you configure one: the prompts go to that provider.
  With [masking](PRIVACY.md) on, personal data and secrets go as
  placeholders;
- the web tools of the **Web Researcher** agent (search and page reading).
  Disable or delete that agent on a box that must stay offline;
- the Telegram and email channels, and remote MCP servers, if you add them;
- downloads you start: library archives, add-ons, plugins, updates.

Conversations, documents and device commands stay under `~/myagent/` on the
machine. `network_scan` talks to the local network only.

## Where the secrets are

| What | Where | Mode |
|---|---|---|
| API key of this server | `~/myagent/config/api_key` | `0600` |
| Model API keys (OpenAI, Anthropic …) | `~/myagent/config/models/*.json` | `0600` |
| MCP tokens and headers | `~/myagent/config/mcp/` | `0600` |
| Bot tokens, device keys | `~/myagent/connectors/bindings/` | `0600` |

The API returns all of them as they are, together with the tool settings
marked `secret`: whoever holds this server's API key must always be able to see
a key they saved, and the forms keep each one covered until its eye is pressed.
That reach is no wider than before: the same caller could already overwrite
any of them, and install a plugin that reads them all. Agents do not get it:
`http_request` refuses to call this server's own API.

A page or a script written before this still sends `********` back for a
secret it never saw. The mask is never stored: on a write it keeps the stored
value.

Bot tokens are also kept out of logs: an httpx error message contains the
request URL, which for Telegram contains the token, so those are redacted and
httpx's own request logging is turned down.

## Backups contain everything

`~/myagent/config/` and `~/myagent/connectors/` hold every credential above.
Encrypt the backup, or keep it somewhere as trusted as the machine itself.
