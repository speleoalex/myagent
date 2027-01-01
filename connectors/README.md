# MyAgent Connectors

An optional plugin that connects your agents to messaging services (Telegram, email, a
[voice satellite](../satellite/README.md)), to
[devices that offer their own tools](../docs/AGENTS.md#devices-that-offer-their-own-tools)
and to [a computer's desktop over VNC](../docs/AGENTS.md#a-computers-desktop-over-vnc).
It runs **inside** myagent's process: one service, one port, one UI.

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

Each **binding** links one bot to one agent: *"messages on THIS bot are answered by
THIS agent, for THESE users only."* The agent can also be **Auto**, as in the web chat.
Configure them under **Channels** in the UI (`#/connectors`).

## What it does

- **Long polling** (`getUpdates`): no public URL, HTTPS or webhook needed.
- **Per-chat conversations**: every Telegram chat has its own persistent session
  (`session_id = "<prefix>_<chat_id>"`), in the same format as web chats; on `/reset`
  the closed conversation is archived into the web history with a channel badge.
- **Access control** per binding: `allowlist` (user ids and/or @usernames),
  `password` (`/start <password>` unlocks, grants persist), or `open`.
- **Built-in commands**: `/start`, `/help`, `/reset`, `/model`. Any other `/name` that
  names a skill starts it on the bound agent, with `_` for `-`
  ([SKILLS.md](../docs/SKILLS.md#starting-a-skill-yourself)).
  `/model` shows the model answering the chat and a numbered list;
  `/model <number|id|name>` switches the chat until `/reset` (or `/model default`). An
  agent pinned to a model keeps it. Switching is refused on an `open` bot, where anyone
  could move it onto a paid model.
- **Attachments**: any file is forwarded to the agent: photos it can see, text it reads,
  the rest as a file in the workspace; **voice notes are transcribed** first (see below).
- **Files back**: files a turn
  [delivers to the chat](../docs/TOOLS.md#returning-files-to-the-user-resources) follow
  the text reply, images as photos, everything else as documents (max 5). A voice
  satellite skips them; the conversation in the web UI shows them.
- **Address book**: save people once, with one handle per channel (a Telegram id, an
  email address, …). The bot form offers them as one-click chips; its text field also
  takes someone who is not in the book.
- **Agents can address people by name**: *"send a message to Alessandro on Telegram"*
  works through the `notify_user` tool. Ambiguous or unknown names come back as an error
  **listing the candidates**.
- **Outbound push**: `notify_user` lets an agent start a conversation, and appends the
  message to that chat's own history. It can carry a **subject** and **attachments**
  (workspace files, or the http(s) address of a file, which is downloaded: public
  addresses only, never a web page; max 5 of 15 MB). Telegram puts the subject on the
  first line and uploads each file; email sends **one** mail with that Subject and the
  files attached; a voice satellite speaks the text. The agent is told exactly what did
  not arrive.
- **Email**: a mailbox of the agent's own, see [Email](#email) below.

## Requirements

- An installed myagent (`./install.sh`, or `./install.sh --dev` for a dev checkout).
- A Telegram bot token from [@BotFather](https://t.me/BotFather).
- Optional, for voice notes: `ffmpeg` on the PATH.

## Install

From the UI: **Settings → Updates and plugins**, show the catalog, install *Channels*,
then **Restart now**. It needs no checkout and works in every install mode.

From a git checkout (same installer, local source):

```bash
bash connectors/install.sh                    # from the git checkout, as the user the service runs as
sudo -u myagent bash connectors/install.sh    # install made with sudo as the `myagent` service account
```

It copies the plugin to that user's `~/myagent/plugins/connectors/`, installs
its one extra Python dependency into myagent's virtualenv, and restarts the
service (a system-wide one needs `sudo systemctl restart myagent`, which it
tells you when it cannot run it itself). It refuses to proceed while the old standalone
`myagent-connectors` service is running: two pollers on one bot token means Telegram
delivers each message to only one of them, with no error.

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

The `mail` channel turns a mailbox into a conversation channel: every sender address is
a chat, each mail is a message, and the answer comes back as **one reply mail**, threaded
under the original. It works with any **IMAP/POP3 mailbox** with a plain login over TLS
(IMAP LOGIN, POP3 USER/PASS, SMTP AUTH). There is no provider preset and no OAuth.

1. In the channel form (**New channel** → type *Email*) type the address as
   *mailbox login* and its password.
2. *Incoming server*: host, port and SSL (IMAP 993 or POP3 995 with SSL are
   the norm). Press **Test receiving**: it logs in and reports how many mails
   are waiting.
3. *Outgoing server*: SMTP host defaults to the incoming host, port 587 with
   STARTTLS (or 465 with SSL). Press **Test sending**: it logs in to SMTP.

The *From* address defaults to the username, so most setups need three fields.
The IMAP folder is shown only with IMAP, *delete after reading* only with POP3.
Providers that refuse the account password for mail clients (Gmail,
Outlook.com) want an **app password** generated in the account's security
settings; with Gmail that also requires 2-Step Verification.

**IMAP or POP3?** IMAP is the default and the better choice: unread mails are fetched and
marked read, and the mailbox is left intact. POP3 is for providers that offer nothing
else; the bot downloads new mails by UIDL and, only if you tick *delete after download*,
removes them from the server.

Worth knowing:

- **First start answers nothing.** The bot only answers mails that arrive *after* it was
  turned on, or a year-old inbox would get hundreds of replies.
- **Access control is by address**: the allowlist takes email addresses (the person's
  `mail` handle in the address book). Everybody else is ignored silently, on purpose: an
  auto-reply to strangers is how a mailbox becomes a spam relay.
- **A From: can be forged**, and the allowlist reads the From:. Set *Sender
  verification (DMARC)* to the name your provider writes at the start of the
  `Authentication-Results` header of incoming mail (`kundenserver.de` for
  IONOS, `mx.google.com` for Gmail): the bot then accepts a mail only when that server
  recorded `dmarc=pass`. A legitimate sender whose domain has no working SPF/DKIM is
  refused as well (the log line says why): fix the domain's DNS, not the check. Without
  it, protect a mailbox whose agent has powerful tools with password mode.
- **Loop guard.** Mails from the bot's own address, from `no-reply`/`mailer-daemon`-like
  senders, bounces, mailing lists and anything flagged `Auto-Submitted` are dropped, and
  every reply carries `Auto-Submitted: auto-replied`.
- The reply quotes nothing: the sender's mail is threaded (`In-Reply-To`), so
  their client shows the context. Quoted text and signatures are stripped from
  what the agent reads; the subject is prepended to the first message of a
  thread.
- Attachments work both ways: any file reaches the agent (images, text and
  audio as such, the rest as a file in the workspace; S/MIME and PGP
  signatures are left out); files the agent produces come back attached (max 5).
- **Markdown** goes out as HTML, with the source as the plain-text alternative; a body
  written in HTML goes out as HTML; plain prose stays a single text/plain part
  (`server/app/markdown_html.py`, shared with the `write_pdf` tool).
- A `notify_user` **with a subject** is a new mail, deliberately **not** threaded onto an
  earlier question. Without a subject it is a reply in the known thread, or, while the
  agent is still answering an inbound mail, part of that single reply.
- The poll interval is per bot (default 60 s, minimum 15). Network timeouts
  are `MYAGENT_MAIL_TIMEOUT` seconds (default 30).

## Voice notes: size and first run

Transcription uses the same path as the chat's microphone and the `file_read` tool
(`server/readers/audio`, via `app/speech.py`), in a **subprocess** of its own with a
timeout, so a crash of the Whisper runtime does not take the chats down.

- `install.sh` adds `faster-whisper` to myagent's virtualenv: **~380 MB**.
- The **first** voice note downloads a model into `~/.cache/huggingface`:
  **~464 MB** for the default `small`. Set `MYAGENT_WHISPER_MODEL=base` in the
  service environment to use a ~2.6 MB one instead.
- Without `ffmpeg` the bot answers that transcription is unavailable; everything
  else keeps working.

## State and configuration

State lives in `~/myagent/connectors/` (override with `MYAGENT_CONNECTORS_DIR`):
`bindings/` (bot definitions, **0600**, they hold the tokens), `grants/` (password-mode
authorized ids), `contacts/` (address book), `state.json` (the kill switch). Reinstalling
or removing the plugin never touches it: back it up together with `~/myagent/config`.

| Variable | Default | What |
|---|---|---|
| `MYAGENT_CONNECTORS_DIR` | `~/myagent/connectors` | state directory |
| `MYAGENT_TELEGRAM_POLL_TIMEOUT` | `30` | long-poll seconds (Telegram channel) |
| `MYAGENT_MAIL_TIMEOUT` | `30` | socket timeout for IMAP/POP3/SMTP (mail channel) |
| `MYAGENT_CHAT_TIMEOUT` | `180` | wall clock for one agent turn |
| `MYAGENT_CONNECTORS_CONCURRENCY` | `2` | inbound turns running at once, all bots |
| `MYAGENT_CONNECTORS_MAX_ERRORS` | `10` | consecutive failures before self-pausing |
| `MYAGENT_WHISPER_MODEL` | `small` | Whisper model for voice notes |

## When a bot misbehaves

- **Status per bot** is in the list at `#/connectors`: `running`, `starting`,
  `error` (with the reason), `paused`, or `disabled`.
- **A bot that keeps failing pauses itself** after `MYAGENT_CONNECTORS_MAX_ERRORS`
  consecutive errors instead of retrying forever. Fix the cause, then
  `POST /api/connectors/bindings/<id>/resume` — or just save the binding again,
  which also clears the pause.
- **No network is a wait, not a failure**: startup retries transport errors with backoff
  and recovers when the network arrives. Only a rejected token makes startup fail for
  good.
- **Stop everything**: `POST /api/connectors/stop` stops every bot and **remembers it
  across restarts**; `POST /api/connectors/start` re-enables.
- Operate bots **hot** (enable/disable, edit, resume): restarting myagent also kills
  in-flight web turns.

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

The user layer survives a reinstall of the plugin and can override a bundled channel.
Install into it from the **Channels** page (*Channel types*): from the catalog, or from
any GitHub repository + folder holding a `channel.json`. No restart is needed. To publish
a channel, add an entry with `"kind": "channel"` to `server/plugins-index.json`
([PLUGINS.md](../docs/PLUGINS.md#the-catalog)); its `id` is the channel's `type`.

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

A folder whose name starts with `.`/`_` or ends in `.disabled` is skipped. A channel that
fails to load (a missing dependency, a malformed manifest) is skipped with a warning and
**reported** by `GET /api/connectors/status` with its error.

The plugin contract is in [../docs/PLUGINS.md](../docs/PLUGINS.md).

## Security note

Bindings hold bot tokens and mailbox passwords. Keep myagent bound to `127.0.0.1` (the
default) or set an [API key](../docs/SECURITY.md#api-key) before exposing it on a network.
