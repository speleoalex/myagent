# MyAgent Connectors

Bridge between messaging services (Telegram, email, a voice satellite — others
tomorrow) and your agents, and between your agents and the devices that offer
them their own tools ([Device channel](../docs/AGENTS.md#devices-that-offer-their-own-tools)),
a computer's screen, mouse and keyboard over VNC included ([Desktop channel](../docs/AGENTS.md#a-computers-desktop-over-vnc)).
It is an **optional plugin**: not part of the core install, because the
core works offline and this is the part that needs the internet.

Installed, it runs **inside** myagent's process — one service, one port, one UI.

```text
┌────────────────────────────────────────────┐         ┌──────────────────┐
│  myagent (:8888)                           │  HTTPS  │ api.telegram.org │
│  ┌──────────────────────────────────────┐  │ ──────► │                  │
│  │ connectors plugin                    │  │ ◄────── │                  │
│  │  • one long-poll task per bot        │  │         └──────────────────┘
│  │  • access control + address book     │  │
│  └──────────────────────────────────────┘  │
│  agent runtime · channel sessions · UI     │
└────────────────────────────────────────────┘
```

Each **binding** links one bot ↔ one agent: *"messages on THIS bot are answered
by THIS agent, for THESE users only."* The agent can also be **Auto**: every
message is then classified and routed to the best-suited agent, with follow-ups
("try again", "more detail") staying with whoever just answered — the same
option the web chat's agent selector offers. Configure them under **Channels**
in the UI (`http://127.0.0.1:8888/#/connectors`). The menu says *Channels*, not
*Connectors*: the word "connector" is what Claude and other assistants call an
MCP server, which is a different thing (MyAgent has those too, under *MCP*).

## What it does

- **Long polling** (`getUpdates`) — no public URL, HTTPS or webhook needed.
  Ideal for a bot driven from a local PC.
- **Per-chat conversations** — every Telegram chat maps to its own persistent
  session (`session_id = "<prefix>_<chat_id>"`), so context is kept per user
  without polluting the web UI's chat history. Sessions use the same format as
  web chats (tagged `source: "telegram"`); on `/reset` the closed conversation is
  archived into the web history with a channel badge.
- **Access control** per binding: `allowlist` (user ids and/or @usernames),
  `password` (`/start <password>` unlocks, grants persist), or `open`.
- **Built-in commands**: `/start`, `/help`, `/reset`, `/model`. Any other
  `/name` that names a skill starts it on the bound agent, with `_` for `-`
  (see `docs/SKILLS.md`, *Starting a skill yourself*). Telegram's `/` menu
  lists those the bound agent can run from a channel, built when the bot
  starts (saving the binding restarts it).
  `/model` shows the model answering the chat and the numbered list of chat
  models; `/model <number|id|name>` switches the chat to one of them until
  `/reset` (or `/model default`), like the web chat's model selector. As there,
  an agent pinned to a model keeps it. Switching is refused on an `open` bot,
  where anyone could move it onto a paid model.
- **Attachments** — any file (a gallery video too) is forwarded to the
  agent: photos it can see, text it reads, the rest as a file in the workspace
  it can read with a tool or archive; **voice notes are transcribed** to text
  first (see below).
- **Files back** — when a turn delivers files to the chat (the
  [resource channel](../docs/TOOLS.md#returning-files-to-the-user-resources):
  a generated HTML report, a chart, an image from the offline library), the
  bot sends them after the text reply — images as photos, everything else as
  documents (max 5 per reply). A voice satellite skips them: the spoken reply
  names the file, and the conversation in the web UI shows it.
- **Address book** — save people once, with one handle per channel (a Telegram
  id, a phone number, …). The bot form offers them as one-click chips, so
  allowlists are built by name instead of pasting ids; the text field stays
  authoritative, so you can also authorize someone who is not in the book.
- **Agents can address people by name** — because the address book is readable by
  the `notify_user` tool, *"send a message to Alessandro on Telegram"* works: the
  name is resolved to that person's handle on that channel. Ambiguous or unknown
  names come back as an error **listing the candidates**, so the agent can pick
  one instead of inventing an id.
- **Outbound push** — the `notify_user` tool lets an agent (typically an
  autonomous one) start a conversation. It both delivers the message and appends
  it to that chat's own history, so the agent remembers having said it. A
  notification can carry a **subject** and **attachments** (files from the
  workspace, or the http(s) address of a file, which is downloaded — public
  addresses only, never a web page; max 5 of 15 MB): each channel renders
  them its own way — Telegram
  puts the subject on the first line and uploads each file (photos inline,
  anything else as a document), email sends **one** mail with that Subject and
  the files attached, a voice satellite speaks the text and reports the files
  as not delivered. The agent is told exactly what did not arrive.
- **Email** — give the agent a mailbox of its own: it polls it over **IMAP** or
  **POP3**, answers every message it receives with **one reply mail** over SMTP
  (threaded under the original, attachments included). Any IMAP/POP3 mailbox
  with plain login over TLS. See [Email](#email) below.

## Requirements

- An installed myagent (`./install.sh`, or `./install.sh --dev` for a dev checkout).
- A Telegram bot token from [@BotFather](https://t.me/BotFather).
- Optional, for voice notes: `ffmpeg` on the PATH.

## Install

From the UI: **Settings → Server → Plugins → Show the catalog → Install**, then
**Restart now**. It downloads the plugin from GitHub, so it needs no checkout
and works in every install mode.

From a git checkout (same installer, local source):

```bash
bash connectors/install.sh                    # from the git checkout, as the user the service runs as
sudo -u myagent bash connectors/install.sh    # install made with sudo as the `myagent` service account
```

It copies the plugin to that user's `~/myagent/plugins/connectors/`, installs
its one extra Python dependency into myagent's virtualenv, and restarts the
service (a system-wide one needs `sudo systemctl restart myagent`, which it
tells you when it cannot run it itself). If the old
standalone `myagent-connectors` service is still running it refuses to proceed —
two pollers on one bot token means Telegram delivers each message to only one of
them, at random, with no error on either side.

Then, in the UI under `#/connectors` (`http://127.0.0.1:8888/#/connectors` on
the default port): **New channel** → type *Telegram* → paste the token →
**Test** → pick the agent → list the authorized user ids → Save. The bot
starts polling immediately, no restart needed. To find your numeric id, message
[@userinfobot](https://t.me/userinfobot).

Logs: `journalctl --user -u myagent -f | grep connectors` (per-user install) or
`journalctl -u myagent -f | grep connectors` (system-wide).

## Uninstall

```bash
rm -rf ~/myagent/plugins/connectors
systemctl --user restart myagent      # or: sudo systemctl restart myagent
```

**Your bots and tokens stay** in `~/myagent/connectors/` — reinstalling brings
them back. To reclaim the transcription dependency too (~380 MB):

```bash
<install>/server/.venv/bin/pip uninstall -y faster-whisper ctranslate2 onnxruntime
```

## Email

The `mail` channel turns a mailbox into a conversation channel: every sender
address is a chat, each mail is a message, and the answer comes back by mail.

It works with any **generic IMAP/POP3 mailbox**: authentication is a plain
login over TLS (IMAP LOGIN, POP3 USER/PASS, SMTP AUTH) with the mailbox
password in the *password* field. There is no provider preset and no OAuth.

1. In the channel form (**New channel** → type *Email*) type the address as
   *mailbox login* and its password.
2. *Incoming server*: host, port and SSL (IMAP 993 or POP3 995 with SSL are
   the norm). Press **Test receiving**: it logs in and reports how many mails
   are waiting.
3. *Outgoing server*: SMTP host defaults to the incoming host, port 587 with
   STARTTLS (or 465 with SSL). Press **Test sending**: it logs in to SMTP.
   Each button proves its own server, so a wrong SMTP port does not hide a
   working mailbox.

The *From* address defaults to the username, so most setups need three fields.
The IMAP folder is shown only with IMAP, *delete after reading* only with POP3.
Providers that refuse the account password for mail clients (Gmail,
Outlook.com) want an **app password** generated in the account's security
settings; with Gmail that also requires 2-Step Verification.

**IMAP or POP3?** IMAP is the default and the better choice: unread mails are
fetched and marked read, the mailbox is left intact and you can watch what the
agent received from any mail client. POP3 exists for providers that offer
nothing else; the bot downloads new mails by UIDL and, only if you tick
*delete after download*, removes them from the server.

Worth knowing:

- **First start answers nothing.** The bot takes a baseline of what is already
  in the mailbox and only answers mails that arrive *after* it. Otherwise
  turning it on over a year-old inbox would send hundreds of replies.
- **Access control is by address**: the allowlist takes email addresses (the
  address book stores them as the person's `mail` handle), so only the people
  you name get an answer; everybody else is ignored silently, on purpose — an
  auto-reply to strangers is how a mailbox becomes a spam relay.
- **A From: can be forged**, and the allowlist reads the From:. Set *Sender
  verification (DMARC)* to the name your provider writes at the start of the
  `Authentication-Results` header of incoming mail (`kundenserver.de` for
  IONOS, `mx.google.com` for Gmail): the bot then accepts a mail only when
  that server recorded `dmarc=pass`. It reads the provider's verdict instead
  of checking SPF/DKIM itself (no DNS client in the standard library), and
  only from that server — a sender can forge the header too. A legitimate
  sender whose domain has no working SPF/DKIM is refused as well (the log
  line says why): fix the domain's DNS, not the check. Without it, protect a
  mailbox whose agent has powerful tools with password mode.
- **Loop guard.** Mails from the bot's own address, from `no-reply`/
  `mailer-daemon`-like senders, bounces, mailing lists and anything flagged
  `Auto-Submitted` are dropped, and every reply carries
  `Auto-Submitted: auto-replied`, so two bots — or a bot and an out-of-office
  — cannot ping-pong forever.
- The reply quotes nothing: the sender's mail is threaded (`In-Reply-To`), so
  their client shows the context. Quoted text and signatures are stripped from
  what the agent reads; the subject is prepended to the first message of a
  thread.
- Attachments work both ways: any file reaches the agent (images, text and
  audio as such, the rest as a file in the workspace; S/MIME and PGP
  signatures are left out); files the agent produces come back attached (max 5).
- The body is sent the way the agent wrote it: **Markdown** (what models
  write) goes out as HTML, with the Markdown source as the plain-text
  alternative; a body written in HTML goes out as HTML; plain prose stays
  a single text/plain part. The renderer is standard library only
  (`server/app/markdown_html.py`, shared with the `write_pdf` tool): headings, emphasis, links,
  code, tables, quotes and lists nested at any indent.
- A `notify_user` **with a subject** is a new mail under exactly that Subject,
  files attached, deliberately **not** threaded onto an earlier question (an
  `In-Reply-To` would file "today's report" under last week's thread). Without
  a subject it is a reply in the known thread, or — while the agent is still
  answering an inbound mail — part of that single reply.
- The poll interval is per bot (default 60 s, minimum 15). Network timeouts
  are `MYAGENT_MAIL_TIMEOUT` seconds (default 30).

## Voice notes: size and first run

Transcription runs through the bundled audio reader (`server/readers/audio`,
via `app/speech.py`, the same path as the chat's microphone and the `file_read`
tool), in a **subprocess** of its own with a timeout. That matters: the Whisper
runtime is a heavy native library, and a crash inside it would otherwise take
down every chat in the agent's process.

- `install.sh` adds `faster-whisper` to myagent's virtualenv: **~380 MB**.
- The **first** voice note downloads a model into `~/.cache/huggingface`:
  **~464 MB** for the default `small`. Set `MYAGENT_WHISPER_MODEL=base` in the
  service environment to use a ~2.6 MB one instead.
- Without `ffmpeg` the bot answers that transcription is unavailable; everything
  else keeps working.

## State and configuration

State lives in `~/myagent/connectors/` (override with `MYAGENT_CONNECTORS_DIR`):
`bindings/` (bot definitions, **0600**, they hold the tokens), `grants/`
(password-mode authorized ids), `contacts/` (address book), `state.json` (the
kill switch). It is separate from the plugin's code on purpose, so reinstalling
or removing the plugin never touches your bots — back this directory up together
with `~/myagent/config`.

| Variable | Default | What |
|---|---|---|
| `MYAGENT_CONNECTORS_DIR` | `~/myagent/connectors` | state directory |
| `MYAGENT_TELEGRAM_POLL_TIMEOUT` | `30` | long-poll seconds (Telegram channel) |
| `MYAGENT_MAIL_TIMEOUT` | `30` | socket timeout for IMAP/POP3/SMTP (mail channel) |
| `MYAGENT_CHAT_TIMEOUT` | `180` | wall clock for one agent turn |
| `MYAGENT_CONNECTORS_CONCURRENCY` | `2` | inbound turns running at once, all bots |
| `MYAGENT_CONNECTORS_MAX_ERRORS` | `10` | consecutive failures before self-pausing |
| `MYAGENT_WHISPER_MODEL` | `small` | Whisper model for voice notes |

There is no host, port, API url or API token: the plugin does not talk to myagent
over the network any more. The whole API — bot tokens included — sits behind
myagent's own `MYAGENT_API_KEY` gate, which is stricter than the standalone
server was (there, only the outbound send endpoint was authenticated).

## When a bot misbehaves

- **Status per bot** is in the list at `#/connectors`: `running`, `starting`,
  `error` (with the reason), `paused`, or `disabled`.
- **A bot that keeps failing pauses itself** after `MYAGENT_CONNECTORS_MAX_ERRORS`
  consecutive errors instead of retrying forever. Fix the cause, then
  `POST /api/connectors/bindings/<id>/resume` — or just save the binding again,
  which also clears the pause.
- **No network is not a failure, it's a wait.** At boot the service can come up
  before DNS does; startup retries transport errors with backoff (showing
  `error` with the reason meanwhile) and recovers on its own when the network
  arrives. Only a rejected token makes startup fail for good.
- **Stop everything**: `POST /api/connectors/stop` stops every bot and
  **remembers it across restarts**; `POST /api/connectors/start` re-enables.
  Deliberately not automatic — this is what you reach for when the plugin is
  causing damage.
- Operate bots **hot** (enable/disable, edit, resume). Restarting myagent to fix
  one bot also kills in-flight web turns and any MCP subprocesses.

## Adding another channel

A channel is a **folder**, discovered at startup — nothing in the shared code
names a transport:

```text
plugin/myagent_connectors/channels/<type>/
├── channel.json        # type, label, icon, UI hint keys, shape of a person's handle,
│                       # optional `settings` + `sections` (the form the channel gets),
│                       # optional `guide` (the setup steps shown in that form)
├── channel.py          # a BaseConnector subclass: receive, send, verify
└── requirements.txt     # optional, installed by install.sh
```

That folder can live in two places, scanned in this order with the second
winning by `type`:

| Layer | Where | For |
|---|---|---|
| bundled | `plugin/myagent_connectors/channels/` | the channels shipped with the plugin |
| user | `~/myagent/connectors/channels/` | channels you install or write yourself |

The user layer survives a reinstall of the plugin (which replaces its whole
directory) and can override a bundled channel. Install into it from the
**Channels** page (*Channel types*): from the catalog, or from any GitHub
repository + folder holding a `channel.json`. No restart: the registry is
scanned again and the bots of that type are restarted. To publish a channel in
the catalog, add an entry with `"kind": "channel"` to
`server/plugins-index.json` (see `docs/PLUGINS.md`); its `id` is the channel's
`type`.

A channel outside this repository cannot add to the UI's dictionaries, so it
ships its own translations in the manifest, next to an optional `version`:

```json
"version": "0.1.0",
"i18n": {"en": {"mychannel.tokenHint": "…"}, "it": {"mychannel.tokenHint": "…"}}
```

They are merged when the channel list loads, and never replace an existing key.

Everything above the transport is already shared: access control, `/help` and
`/reset`, session keys, the agent call with its timeout and concurrency limit, the
address book, the bot CRUD and the UI. Only three methods are yours: `start`,
`stop`, `send` — plus `verify` if the channel can check its own credentials.

The **form** a channel gets is described by its manifest, so the shared UI never
names a transport:

- `labels` / `hints` rename the token field and its help (a "shared key", an
  "App Password"); `handle` says what a person's identifier looks like, and gives
  the address book a field for that channel (no `handle`, no field). `"source": "bindings"` makes
  that field a list of the channel's own bindings, for a channel where the
  binding itself is the address (the satellite: one device, one binding).
- `icon` is the Bootstrap-icon class on the channel's card in the form
  (`bi-telegram`); `guide` is the step-by-step setup shown under that card while
  a binding is being created — `{"title": key, "steps": [keys], "links":
  {"@BotFather": "https://t.me/BotFather"}}`, where a `{@BotFather}` in a step's
  text becomes a link. Titles and steps are i18n keys, so the URLs live in the
  manifest and the translations stay text.
- `settings` lists the non-secret fields — `{key, type: text|number|select|checkbox,
  label, hint, default, placeholder, options}`, labels being i18n keys added to
  every dictionary in `ui/js/i18n/`. `required: true` is checked in the browser before
  Save and before a test; `when: {"protocol": "imap"}` shows the field only while
  another setting holds one of the listed values (hidden fields are still saved).
  The values travel opaquely in `Binding.settings`; the secret stays in
  `Binding.token`.
- `url` adds the *Device URL* field, for a channel where MyAgent calls the
  device: `{"example": "http://…", "required": true}`. `device` says the far
  end is a device: `config` and `voices` show the device's own settings in the
  form (the satellite), `agents` shows *Agents that can use its tools*, saved
  in `Binding.agents` (the Device channel). `"inbound": false` says nothing
  ever writes in, so the form asks for no agent that answers.
- `sections` (optional, ordered) groups the settings into titled fieldsets via
  each descriptor's `section`. A section may declare `tests`:
  `[{"id": "receive", "label": "connectors.mail.testReceive"}]` renders one
  button per entry under that section, and the server calls
  `verify(check="receive")`. A channel without `tests` keeps the single **Test**
  button next to the token and a parameterless `verify()` — the router passes
  `check` only when one was requested. An unknown id should raise `ValueError`,
  which reaches the form as a 400 with your message.

Two conventions worth knowing. A folder whose name starts with `.`/`_` or ends in
`.disabled` is skipped, so parking a channel is a `mv`. And a channel that fails
to load — a missing dependency, a malformed manifest — is skipped with a warning
and **reported** by `GET /api/connectors/status` with its error, instead of
silently looking like it was never installed.

The plugin contract itself is documented in
[../docs/PLUGINS.md](../docs/PLUGINS.md).

## Security note

Bindings hold bot tokens and mailbox passwords. Keep myagent bound to `127.0.0.1` (the default) or set
`MYAGENT_API_KEY` before exposing it on a network.
