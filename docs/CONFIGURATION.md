# Configuration and runtime layout

Configure MyAgent from the UI (agents, models, tools, connectors) or
environment variables. **No variable is required**: the defaults work for a
single user on localhost.

## Runtime layout

All runtime state lives under `~/myagent/` (one root, moved with
`MYAGENT_HOME`), apart from the code, so upgrading or redeploying never
touches your data:

```text
~/myagent/
├── bin/         # the CODE of a per-user or service-account install — replaced by every install.sh run, nothing of yours in here
├── config/      # agents, models (API keys, 0600), MCP servers, settings, privacy.json (masking dictionary and rules, 0600), tools/ (tool settings, 0600) — small & precious: back this up
├── connectors/  # channel bindings (bot tokens and device keys, 0600), grants, address book
├── plugins/     # installed plugins — code, replaceable (see PLUGINS.md)
├── tools/       # your tools: the ones you (or the AI) create, your edits to the built-in ones, the ones of an add-on (see ADDONS.md)
├── skills/      # your skills (SKILL.md folders), your edits to the built-in ones, the ones of an add-on
├── readers/     # your readers: file formats the file_read tool learns (see READERS.md); absent until you add one
├── library/     # your offline knowledge: Wikipedia ZIM archives + notes/documents
├── workspace/   # working directory for agents' file operations (+ _attachments/ scratch, _resources/ files shown in chat)
├── sessions/    # chat state: current, history, connector channels
├── memory/      # per-agent long-term memory (only for agents that enable it)
├── autonomy/    # state and run log of the agents that ran a task
├── state/       # what each tool remembers between runs (MYAGENT_STATE_DIR), one folder per tool
├── restore/     # restore points (0700): code, your tools, skills and readers, config — see below
├── cache/       # derived data, safe to delete (pdftext/: PDF text layers; index/: semantic indexes)
└── logs/        # debug.log (only while the debug trace is on in Settings)
```

Two directories hold everything irreplaceable:

```bash
tar czf myagent-backup.tgz -C ~ myagent/config myagent/connectors
```

The library is left out: it is large, and re-downloadable with
[`library/fetch.py`](../library/README.md).

To move **one agent** rather than the whole install, use *Agents → ⋯ →
Export (file)*: a `.tar.gz` with the agent, its scheduled tasks, the tools you
wrote or edited for it and their settings; passwords never included.
*Agents → Import* installs it on another instance, switched off, and lists what
is missing: a model with that name, MCP servers, passwords for the tool pages.

## Files page and mounting a folder

**Configuration → Files** (`#/files`) browses the server's filesystem read-only:
folders and files, a search box on long lists, an eye for hidden files, and an
anteprima for text, images, audio, video and PDF, with **Download** for the
rest. The path is in the URL (`#/files?path=/…`), so a folder or a file can be
linked. Shortcuts: the working folder, the MyAgent home (`config/`, `sessions/`,
`logs/`, browsable but not mountable), every agent's folder, the account's home
and `/`. The folder picker in Settings and in an agent's form reads the same
listing (`GET /api/browse`); the agent form links here beside its folder.

Opening the same folder from your PC needs no software on the server, because
MyAgent is itself a **read-only WebDAV** server (`/api/webdav`). It is **off by
default**: switch *Enable the WebDAV mount* on under Files → *From your
computer* when you need it, and off again when you are done — a mount is a
credential that outlives the page. While it is off the whole address answers
`404`.

```bash
# Linux, with davfs2
sudo mount -t davfs -o ro http://HOST:8888/api/webdav/ /mnt/myagent
```

On macOS: Finder → *Go* → *Connect to Server* (⌘K), paste the same address.
On Windows, *Map network drive* or `net use Z: http://HOST:8888/api/webdav/`;
Windows accepts the password over plain HTTP only with HTTPS or after setting
`BasicAuthLevel=2` under `HKLM\SYSTEM\CurrentControlSet\Services\WebClient\Parameters`.

The username is anything; the password is the **API key** (Settings → *Access*).
The volume lists the working folder, the account's home and the agents'
folders, and nothing else: for any other folder use `sshfs`, or a Samba share
of that folder. Mount as read-only — the server exposes no write method, and a
WebDAV client (Finder writes `.DS_Store`) simply gets a refusal.

Two warnings the page repeats: with **no API key** the mount is open to
whoever reaches the port, and over plain HTTP Basic sends the key in clear.
Use `MYAGENT_SSL_CERTFILE` (see [SECURITY.md](SECURITY.md#transport)) or a
trusted network for anything beyond a cable.

## Image generation (optional)

A model of kind **Image**, registered under *Models* and picked in
Settings → *Image generation*, switches on two tools of the `images/` group:
`generate_image` draws from a description, `edit_image` reworks a picture
already in the workspace (the whole scene guided by the original, or only the
white area of a mask). The bundled **Illustrator** agent has both, plus
`remove_background`, no image model needed (see below).
Two endpoint shapes are understood:

| Provider | Generate | Edit | Typical backend |
|---|---|---|---|
| `a1111` | `POST /sdapi/v1/txt2img` | `POST /sdapi/v1/img2img` | stable-diffusion.cpp's `sd-server`, AUTOMATIC1111 |
| `openai` | `POST /v1/images/generations` | `POST /v1/images/edits` | OpenAI Images API, or any server that speaks it |

Prefer `a1111` locally: it is the only shape carrying `strength`, `steps`,
`seed` and a negative prompt; OpenAI has no field for them, and the tools say so
when they are dropped.

- **Only chat models show up as chat models.** The chat picker, the agent form
  and the default-model fallback skip kind *Image* and kind *Embedding*, and
  the server refuses either where a chat model is expected. Settings → *Image
  generation* lists only *Image*, Settings → *Embedding model* only
  *Embedding*.
- **A remote provider is allowed here**, unlike the embedder: only the agent's
  prompt leaves the machine, never your documents.
- **Defaults live on the model**, in its *Options* (`width`, `height`, `steps`,
  `cfg_scale`, `sampler`); the tool's parameters override them per call.

### Background removal (no image model)

`remove_background` cuts the subject of a photo out onto a transparent,
uniform or other background. A salient-object segmentation network (ISNet, the
ONNX export the rembg project publishes) runs on the CPU inside the tool, and
Pillow composites. Nothing is redrawn, unlike `edit_image`, which would repaint
the person too. The background may also be a few English words for a new scene:
the tool calls `generate_image` itself (same user/bundled overlay as the app, so
a per-machine wrapper is honoured), asks for the empty scene and puts the
untouched subject on it; the one case where an image model is involved. It also
saves `<name>-mask.png` (white = background), which `edit_image` accepts as
`mask` to paint a scene only behind the subject.

- **Dependencies**: `onnxruntime`, `pillow` and `numpy` in the app venv,
  installed best-effort by `install.sh` (repair:
  `server/.venv/bin/pip install onnxruntime pillow numpy`).
- **The model** (178 MB) is offered by `install.sh`, else downloaded on
  first use into `~/myagent/cache/models/` (`MYAGENT_CACHE` moves it). Later
  calls take a second or two on a laptop CPU, about ten on a small ARM board.
- `MYAGENT_BGREMOVE_MODEL` picks another network: `isnet-general-use`
  (default, best edges), `u2net` or `u2net_human_seg` (320 px input, much
  faster on a weak CPU, coarser edges). Set it in a systemd drop-in like any
  override. An edit keeps the source's size and never touches the source file.
  Pictures land in the workspace or the folder given as `folder`, and are shown
  in the chat.
- **Too small for both models?** A machine that cannot hold chat and diffusion
  models at once (a Jetson Orin Nano 8 GB, say) can alternate them around each
  image with the user-layer wrappers in
  [`contrib/jetson-orin-8gb/`](../contrib/jetson-orin-8gb/README.md).
- **Nothing is picked for you.** Without a choice the tool fails with a clear
  message; everything else works as before.

## Semantic search (optional)

An *embedding model* chosen in Settings turns on vector search over your
documents, alongside the keyword search always there. Without one nothing
changes, even with the optional package below installed: nothing switches on
by itself.

| Option | What it needs |
|---|---|
| **In this process** (recommended) | the optional `fastembed` package: `server/.venv/bin/pip install fastembed`, then pick *In this process* in Settings. No server, no model to pull or register. The first index run downloads a 241 MB multilingual model into `~/myagent/cache/embed-models/`; `install.sh` offers to fetch it up front. |
| **An embedding endpoint** | a local embedding model pulled and registered under *Models* with *What it is for* = **Embedding** (e.g. `ollama pull embeddinggemma:300m`), then picked in Settings. Use it when you already run one, or want a specific model. An embedder registered as *Chat* before that kind existed keeps working, but is listed only while in use: re-save it as *Embedding* to get it out of the chat pickers. |

- **Nothing leaves this machine.** Indexing sends the CONTENTS of your
  documents, not just your question, so a remote provider is refused by the
  settings form and by the server exporting the choice to the tools. The
  in-process option cannot leak: there is no endpoint.
- **A search never downloads the model.** Only a background index run may, so
  a cold cache costs an empty semantic bucket, not a 241 MB fetch inside a
  30-second tool call.
- **The index lives in `~/myagent/cache/index/`**, one SQLite database per
  indexed folder, named by its path. It is derived data: deleting it costs a
  rebuild, never information. Changing the embedding model discards every
  index, because vectors from two models are not comparable.
- **Building happens in the background**, one folder at a time, only when a
  search over an unindexed folder asks. Settings shows progress and a Stop
  button.
- **Known limit (endpoint option only):** if the embedding model and the chat
  model share a backend with `OLLAMA_NUM_PARALLEL=1`, requests serialize and
  the assistant slows while an index builds. Indexing is throttled and niced;
  stopping it from Settings is the real remedy. The in-process option contends
  for no model server: it costs CPU, which `nice` handles.

Extra environment variables, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `MYAGENT_EMBED_CACHE` | `$MYAGENT_CACHE/embed-models` | where the in-process embedder keeps its model files |
| `MYAGENT_EMBED_LOCAL` | unset | passed to the tools by the server; set by hand only to run `semindex.py` from a terminal. A model name, or `1` for the default |
| `MYAGENT_EMBED_KEY` | unset | Bearer token sent to `MYAGENT_EMBED_URL`, for an embedding endpoint that requires one |

## Debug trace

*Settings → Debug trace* writes two files under `~/myagent/logs/`:

| File | What it holds |
|---|---|
| `debug.log` | the **narrative** of each turn: iteration by iteration, the tool called, the results, the decisions (dedup, forced answer, protocol downgrade). Every line after the first of an entry is indented two spaces and a `\|`, so a row start (`=== … TURN`, `User:`) is always the server's, never a copy inside a tool result: `grep '^User:'` counts each turn once. A tool result is written as its first line plus `… (N chars, the full result is in the turn)`: whole results once made this file 99% content, and a file this size is no longer the trace it should be |
| `api.log.md` | **every call made to a model**, request payload and reply verbatim: parameters, tool schemas actually sent, complete message list, reasoning, tool calls. Markdown: one heading per call and reply, JSON indented in `json` blocks (tool-call arguments included). Each call gives the context window and estimated prompt size; each reply the tokens the endpoint reported (prompt, output, reused from cache) and, from llama.cpp, prefill and decode speed |

`api.log.md` also records calls made *outside* a turn, notably the Auto-mode
classifier, labelled `auto-route`: it answers "why did it choose that agent".
Each entry names its author.

- **It takes effect immediately**, no restart: the flag is resolved on every
  write. Settings is the only place it lives; no environment variable enables
  it.
- **They contain the full text of your conversations.** Turn it on to
  investigate, then off and Delete. Settings shows each file's path, size and
  tail. A [temporary chat](PRIVACY.md#temporary-chat) is never written: its
  turns leave one line, `temporary chat: not traced`.
- A [masked](PRIVACY.md) call is recorded as it left, placeholders included.
- Both files **append** across turns and rotate at 20 MB, keeping one previous
  generation. The check runs on every write, so a file is a line over the limit
  at most; they are created `0600` (they hold whole conversations).

## Restore points

A restore point is a copy of what an agent or a mistake can break, kept in
`~/myagent/restore/`:

| Part | What it holds |
|---|---|
| Code | `server/`, `ui/` and `docs/` of the installed copy, without the virtualenv and `node_modules` |
| Your tools | `~/myagent/tools/` |
| Your skills | `~/myagent/skills/` |
| Your readers | `~/myagent/readers/` |
| Configuration | `~/myagent/config/`: agents, models, tasks, settings and the keys |

A point is taken:

- before the first tool call of every turn of an agent that can change MyAgent,
  one holding a `restore_point` tool (`manage_tools`, `manage_agents`,
  `manage_code`, `manage_addons`, `manage_mcp`); it covers that turn's shell
  too;
- before every restore, so a restore can be undone;
- by hand, from *Settings → Restore points*.

Nothing is written when nothing changed since the newest point; the last 20
are kept. Sessions, memory, the library and the workspace are not in them. When
a scheduled task changed something, a message names the files and the point to
go back to ([Autonomy](AUTONOMY.md#guard-rails)).

The parts you tick are put back; files added after the point are deleted, the
others overwritten. Restoring code or configuration restarts the server. The
configuration is not ticked by default: putting it back also undoes tasks and
settings changed since.

The code is in a point only when `install.sh` copied it into its own folder
(`~/myagent/bin`, `/opt/myagent`); a git checkout in place (`--dev`, macOS) or
a container image is put back with git or by rebuilding. A point from before
the last install or update no longer offers its code: a downgrade under a
configuration the newer code may have changed.

From a terminal, with the server stopped and the same environment as the
service (`MYAGENT_HOME` if you set it):

```bash
cd ~/myagent/bin/server
.venv/bin/python -m app.restore_points list
.venv/bin/python -m app.restore_points restore <id> code tools
```

### Code on trial

After a change the server runs the new code on trial, the code from before in
a restore point. The trial lives in `.trial.json`, beside `server/` in the
installed copy; a new install ends it.

- **At every start**, before anything else, the server reads the trial
  (`server/boot_guard.py`). If the previous start with the changed code never
  got ready, it puts the code from before back and goes on: a crash at start
  costs one restart, not a dead server.
- **A timed trial** (started by an agent's code change) gives you 10 minutes
  from the moment the server is up (`code_trial_minutes` in `settings.json`;
  0 = the guard at start only). Every page shows a bar with the time left,
  **Keep** and **Restore**. Nothing kept in time is put back, and the server
  restarts as soon as no answer is being generated: it covers a server that
  starts but no longer works, perhaps one you can no longer reach. Keeping is
  refused until the server runs with the change: before that, only the guard
  knows whether it starts.
- **Restoring the code** from *Settings → Restore points* uses the guard only,
  no timer: if the restored code does not start, the server goes back to the
  code it had before.

When the code goes back on its own, *Settings → Restore points* says when and
why (`~/myagent/restore/last_rollback.json`).

### Changes to the code by an agent

An agent holding `manage_code` changes the code through a copy:

1. `open` copies `server/`, `ui/` and `docs/` of the installed code into
   `<workspace>/myagent-src/`, where the agent edits with the file tools;
2. `diff` shows the change, as a patch from the project root;
3. `apply` checks it, installs it on trial (above) behind a restore point, and
   restarts once no answer is being generated.

`apply` refuses, changing nothing, when the change touches
`server/main.py`, `server/boot_guard.py` or `server/tools/` (tools change in
their own layer, with `manage_tools`), exceeds `code_change_max_files` (20) or
`code_change_max_lines` (1500) in `settings.json`, meets installed code
changed since `open`, has a syntax error (`.py`, `.json`, and `.js` when
`node` is installed), or does not start: the copy first runs as a server of
its own, with an empty `MYAGENT_HOME` and a free port. A changed UI file gets a
new `?v=` in `index.html`, and `sw.js` a new cache name, so the browser loads
it.

A turn nobody watches (a scheduled task, a background job) cannot keep the
change: `apply` stops after the checks and saves it as a proposal; the agent's
notification target is told. Ask the agent to apply it in a chat.

**A proposal can also become a pull request.** Open *Tools → Manage Code* and
fill its settings: a GitHub token, the repository the pull request goes to
(`speleoalex/myagent` unless you change it) and, when you cannot push there,
your fork. Then every proposal is pushed as a branch
(`myagent-<date>-proposal`) and opened as a pull request, and the message
carries its link. The server works in a temporary folder with `git`: fetch
the installed code's commit, apply the patch, push the branch. It never touches
your checkout, never pushes to the default branch, never merges. The token
needs write access to the repository's contents and pull requests. Nothing is
published when the patch does not apply to that commit (the installed code
changed since the install, say by a change you kept), when it holds a binary
file, or when `git` is missing: the message says why and the proposal stays
local. Without a token nothing leaves the machine.

The same pull request can be asked from a chat, without waiting for an unwatched
turn: `manage_code` action `publish` runs `apply`'s checks and stops there,
installing nothing: the running code stays as it is. Without a token it answers
at once with the reason and leaves the change in the working copy.

Every change leaves its patch in `<workspace>/myagent-patches/`, headed by the
installed code's commit (`.install.json`, written by `install.sh`); a change
that went back is renamed `*.undone.patch`. The next update replaces the
installed code; the patch is how a kept change reaches your git checkout:
`git apply <patch>`.

`manage_code` works only on a copy `install.sh` made; a git checkout in place
is changed with git.

`POST /api/system/restart` with `{"when_idle": true}` restarts once no answer
is being generated, instead of refusing or cutting them.

## Environment variables

### Network and access

| Variable | Default | Meaning |
|---|---|---|
| `MYAGENT_HOST` | `127.0.0.1` | bind address (see [Security](../README.md#security) before changing it) |
| `MYAGENT_PORT` | `8888` | bind port |
| `MYAGENT_API_KEY` | *(unset)* | pin the API key (Bearer header or `?api_key=`); overrides and makes read-only the one in Settings → API key |
| `MYAGENT_CORS_ORIGINS` | *(unset = same-origin only)* | comma-separated browser origins allowed to call the API, for a [UI hosted elsewhere](INSTALL.md#hosting-the-ui-elsewhere) |
| `MYAGENT_SSL_CERTFILE` | *(unset = plain http)* | TLS certificate; serves HTTPS directly, no reverse proxy |
| `MYAGENT_SSL_KEYFILE` | *(unset)* | TLS private key; omit if the certificate file is a combined PEM |

### Where things are stored

Everything hangs off **one root**, `MYAGENT_HOME`: moving the runtime layout (a
container, a second instance, a test run that must not touch your data) is one
variable. Each directory can still move on its own, and its own variable wins:

| Variable | Default | Meaning |
|---|---|---|
| `MYAGENT_HOME` | `~/myagent` | **root of everything below** |
| `MYAGENT_CONFIG` | `$MYAGENT_HOME/config` | agents, models, MCP servers, settings |
| `MYAGENT_TOOLS` | `$MYAGENT_HOME/tools` | tool folders |
| `MYAGENT_SKILLS` | `$MYAGENT_HOME/skills` | skill folders ([SKILLS.md](SKILLS.md)) |
| `MYAGENT_READERS` | `$MYAGENT_HOME/readers` | reader folders ([READERS.md](READERS.md)) |
| `MYAGENT_WORKSPACE` | `$MYAGENT_HOME/workspace` | agents' file-operation root; when set it pins it, otherwise Settings → *General* → *This server* → *Working folder* can move it |
| `MYAGENT_SESSIONS` | `$MYAGENT_HOME/sessions` | chat sessions |
| `MYAGENT_MEMORY` | `$MYAGENT_HOME/memory` | per-agent long-term memory |
| `MYAGENT_AVATARS` | `$MYAGENT_HOME/avatars` | one picture per agent, named by its id |
| `MYAGENT_AUTONOMY` | `$MYAGENT_HOME/autonomy` | state and run log of the agents that ran a task |
| `MYAGENT_STATE` | `$MYAGENT_HOME/state` | what tools remember between runs; each tool gets its subfolder as `MYAGENT_STATE_DIR` |
| `MYAGENT_RESTORE` | `$MYAGENT_HOME/restore` | restore points; they hold copies of `config/` with every credential, so keep them where `config/` is |
| `MYAGENT_LIBRARY` | `$MYAGENT_HOME/library` | offline knowledge folder (library tools) |
| `MYAGENT_CACHE` | `$MYAGENT_HOME/cache` | derived data (currently the PDF text layers the library search reads); deleting it costs one re-extraction |
| `MYAGENT_PLUGINS` | `$MYAGENT_HOME/plugins` | installed plugins |
| `MYAGENT_PLUGIN_INDEX` | the index on GitHub | URL of the plugin catalog (a fork, or a mirror on the local network) |
| `MYAGENT_CONNECTORS_DIR` | `$MYAGENT_HOME/connectors` | connectors plugin state (bot tokens, address book) |

Pointing `MYAGENT_LIBRARY` at an external disk is the common case (the one
directory that grows to tens of gigabytes), and why the per-directory overrides
exist.

**Naming.** A bare noun (`MYAGENT_LIBRARY`) is a *directory*; a suffix means a
file (`MYAGENT_DEBUG_FILE`), a limit (`MYAGENT_CHANNEL_ROTATE_BYTES`), a
behaviour switch. Two directories keep `_DIR`: `MYAGENT_CONNECTORS_DIR`,
because the bare name would read as the head of the `MYAGENT_CONNECTORS_*`
family below, and `MYAGENT_INSTALL_DIR`, where *code* is installed rather than
runtime state (read by `install.sh`; default `$MYAGENT_HOME/bin`, or
`/opt/myagent` for a root install; see [INSTALL.md](INSTALL.md#install-modes)).

`MYAGENT_APP_DIR`, `MYAGENT_WORKSPACE`, `MYAGENT_HOME`, `MYAGENT_LIBRARY` and
`MYAGENT_CACHE` are also **passed to every tool** as resolved paths (see
[TOOLS.md](TOOLS.md)): a tool reads them, never re-derives a path from `$HOME`.

### Behaviour and diagnostics

| Variable | Default | Meaning |
|---|---|---|
| `MYAGENT_OLLAMA_DEFAULT_CTX` | `4096` | assumed context window of a local Ollama model when not probed (a cloud model uses its declared maximum) |
| `MYAGENT_MAX_OUTPUT_CEILING` | `32768` | cap on the `max_tokens` derived from a probed model; an explicit `max_tokens` in the model options bypasses it |
| `MYAGENT_CHANNEL_ROTATE_BYTES` | `2 MiB` | size at which a channel session is archived and restarted |
| `MYAGENT_MCP_SHUTDOWN_TIMEOUT` | `10` | seconds shutdown waits for MCP servers to close |
| `MYAGENT_DEBUG_FILE` | `~/myagent/logs/debug.log` | trace file location |

The **debug trace** answers "why did the agent do that": see
[above](#debug-trace).

The connectors plugin adds a few of its own (state directory, poll timeout,
Whisper model): see [connectors/README.md](../connectors/README.md).

## Settings stored in the UI

These live in `~/myagent/config/settings.json` and are edited under
**Settings**:

- **Default model**: every bundled agent uses it, so moving the whole set is
  one choice.
- **Ollama / llama.cpp base URLs**: used to discover models and to probe
  reachability.
- **API key**: generated, rotated or removed without a restart. Overridden by
  `MYAGENT_API_KEY` when that is set.
- **Working folder** (Settings → *General* → *This server*): where relative
  paths of the file and shell tools land. *Browse* picks a folder on the
  server's disk; empty = `$MYAGENT_HOME/workspace`. Applies from the next turn,
  no restart. Files already delivered to a chat stay in the old folder, and
  their links stop working. Read-only when `MYAGENT_WORKSPACE` is set.
- **AI-generated marking** (Settings → *General* → *This server* → *Advanced*,
  off by default): `file_write` adds `<meta name="generator" content="MyAgent — AI-generated
  content">` to every `.html` file it writes, right after `<head>`. It covers
  `file_write` pages, not those from `shell_exec` or `file_edit`.
  See [COMPLIANCE.md](COMPLIANCE.md).
- **MyAgent server** (Settings → *General* → *Appearance* → *Advanced*): a
  browser-side preference for a UI served somewhere other than the API.
- **Instance name and color** (Settings → *General* → *This server*, the color
  under *Advanced*): the name replaces the *MyAgent* brand in the navbar (with
  the account the server runs as, in red for root) and on the home page, leads
  the tab title and names the app; the color fills navbar and favicon (the name's
  initial on it) and tints the page's greys. Empty name = the host name. The
  installed app takes the same name and color, so two servers on one phone are
  told apart from the home screen; the name is read at install time, so rename
  and reinstall the app.

Settings are split in six tabs, each with its own URL:

| Tab | URL | What is there |
|---|---|---|
| *General* | `#/settings` | *Install app* (until it is installed), *Appearance* (language, theme), *This server* (name, working folder, time zone, check for updates at startup) |
| *Models* | `#/settings/models` | the default model; under *Advanced* the embedder, the image model, the local backends' URLs and the context compaction |
| *API key* | `#/settings/access` | the key, and the link that carries it to another device |
| *Updates and plugins* | `#/settings/updates` | a newer version of MyAgent, the installed plugins and their catalog |
| *Restore points* | `#/settings/restore` | take one, put one back |
| *Diagnostics* | `#/settings/diagnostics` | what answers and what does not, account and folders of the server, debug trace, reset of the cached interface |

A tab shows what a new install needs; the rest is under *Advanced*, which
counts settings differing from the default.

*General*, *Models* and *Diagnostics* hold settings and work like every other
form in the app (agents, models, tasks, tools, channels): nothing is written
until you press **Save** in the bottom bar, active only once something changed;
you stay on the page after saving. *Cancel* restores what was
stored; leaving the tab with unsaved changes asks first. Language and theme
save the same way, though they belong to the browser, not the server. The other
tabs are actions, each with its own button: API key, updates, plugins, restore
points.

![The Models tab of the Settings](images/settings-models.png)

*Settings → Models with Advanced open: each select lists only models of its
own kind (chat, embedding, image). The instance name and color chosen in
General → This server become the navbar brand and color.*
