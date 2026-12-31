# Writing tools

A tool is a **folder** inside `~/myagent/tools/` with two files:

```text
~/myagent/tools/my_tool/
├── tool.json   # metadata + parameter schema
└── run         # executable script, any language (chmod +x)
```

The registry re-scans the folders (mtime-cached) on every access, so tools are
**hot-reloaded** and adding or editing one needs no restart.

To teach agents *how* to do a job with tools they have, write a
[skill](SKILLS.md): instructions in a folder, no code.

## Native tools and your copies (the overlay)

Tools come from two layers, with **no install step**:

- the **native catalog** shipped with the app (`server/tools/` in the repo) is
  read-only and always visible: every native tool works out of the box;
- `~/myagent/tools/` is your layer: the tools you (or the AI) create, plus
  **local copies of native tools you edited**.

Saving a change to a native tool copies its folder into `~/myagent/tools/`
first (copy-on-write); the original is never modified. Your copy then wins and
is flagged *modified*. **Reset** deletes it, so the shipped version returns,
with nothing re-downloaded. Your layer lives outside the install dir: your
edits survive a redeploy, and untouched native tools follow the app when it is
upgraded.

Native tools cannot be deleted: reset discards local changes, and
`enabled: false` hides a tool from the agents.

## Tools for one chat (the **+**)

The **+** left of the message box lists, under *Tools*, what you can add to
this chat. A tool the agent holds behind its tool catalogue (lazy tools) is
*switched on*: the agent sees it from the first turn. A tool it does not hold
is *lent*: the agent may call it as if it held it. The label stays above the box
and the choice with the chat until you remove it.

The menu opens on a short page: the file to attach, *Skills*, *Tools* and the
device tools, the last by category when there are more than a few. The search
field looks through all three.

Nothing else lends: not a messaging channel, a scheduled task, a background job
or an agent called from the chat. The tools that change MyAgent (marked
`restore_point`, below) are never lent: grant them on the agent's page. What
lending reaches is in [SECURITY.md](SECURITY.md).

## `tool.json`

```json
{
  "name": "Read File",
  "description": "Read the contents of a file and return it as text.",
  "parameters": {
    "type": "object",
    "properties": {
      "path": {
        "type": "string",
        "description": "Absolute or relative file path to read"
      }
    },
    "required": ["path"]
  },
  "timeout": 10,
  "max_output": 10000
}
```

| Field | Default | Meaning |
|---|---|---|
| `name` | none | human-readable name shown in the UI |
| `description` | `""` | what the tool does; this is what the model reads to decide when to call it, so make it precise |
| `parameters` | empty object schema | JSON Schema of the arguments (OpenAI function-calling format) |
| `timeout` | `30` | seconds before the tool is killed, together with every process it started; the same happens when the user stops the turn. A process meant to outlive the call must leave the tool's session (`setsid`, Node's `detached: true`) and not keep its stdout or stderr |
| `background_timeout` | `0` | seconds a call still running at `timeout` may go on in the background: it returns `RUNNING ... (job <id>, pid <pid>)` at once, and the output comes back as a later turn of the same chat ([background jobs](ARCHITECTURE.md#executor-details-serverappengineexecutorpy-serverappengineturn)). Past this limit the process group is killed. Only in a turn with a chat to report to: elsewhere (a sub-agent) the call is killed at `timeout`. `0` = always killed. `shell_exec` waits 60 s, then up to an hour |
| `max_output` | `10000` | output characters beyond which the result is truncated |
| `enabled` | `true` | disabled tools are hidden from agents |
| `internal` | `false` | `true` = handled by a Python handler inside the server, no `run` script (`call_agent`, `manage_code`, the memory tools). Such a tool is not edited from the Tools page, which shows only the settings it declares in `config` |
| `delivery` | `false` | `true` = this tool produces a turn's artifact, so it is the one tool a turn out of budget may still call (see below) |
| `keeps_running` | `false` | `true` = the tool leaves a process running between calls (`browser` and its Chrome). Such a tool cannot work in a [sandbox](SECURITY.md#sandboxed-agents), which kills everything a tool started when the call ends: a sandboxed agent that calls it gets an error |
| `restore_point` | `false` | `true` = the tool changes MyAgent itself (`manage_tools`, `manage_agents`, `manage_code`, `manage_addons`, `manage_mcp`). Every turn of an agent that holds it takes a [restore point](CONFIGURATION.md#restore-points) before its first tool call, so whatever that turn changes, with this tool or with the shell, can be undone. In a turn from a messaging channel the tool is neither offered nor run, and it is never lent to a web chat ([Security](SECURITY.md)) |
| `volatile` | `false` | the same call can answer something else later in the turn (a printer's status, a thermostat). `true` for every call of the tool, or argument values: `{"action": ["status"]}`. Such a call runs again when repeated, until it gets the same answer twice; any other call that succeeded is not run twice with the same arguments. Never list an action with side effects: `print` would print twice |
| `read_with` | none | the tool that opens this tool's results (`local_search` declares `local_read`), which the tool lists one per line, id first and then ` | `. The note on the third call in a turn (one per tool) then says to open a result with this tool instead of searching again, if none has yet. And a call that fails after being handed one of those ids, or a piece of one, as a path gets a note naming the full id and this tool |
| `config` | none | settings the user fills in on the Tools page (servers, accounts, passwords); see below |
| `needs` | none | setup without which the tool can only fail: `library` (a non-empty library, or the agent's own folder) or `image_model` (an image model chosen in Settings). While it is missing the tool is left out of the agent directory that Auto and `call_agent` read, and an agent with no other tool is not offered at all. The agent's own turn still gets the tool, whose error says what to set up |

The folder name is the tool id: what agents list in their `tools` array, and
the function name the model calls.

### Delivery tools (`delivery`)

A turn has a `max_tool_calls` budget. While at least three calls in four bring
an answer the turn had not seen (no error, no repeated "nothing found") it is
renewed, up to three times the agent's number; a budget of 1 is never renewed,
nor is that of a background job, which goes on in another turn. When it runs out, the executor opens
ONE reserved round whose only callable tool is the one that produces the
turn's artifact. That tool is declared here, not hardcoded: `notify_user`,
`write_pdf`, `file_write`, `file_edit` and `file_append` ship with
`"delivery": true`. An unattended turn offers `notify_user`. An attended turn
offers the tool the model was just refused, when declared, otherwise the first
in the order `file_write`, `file_edit`, `file_append`, `write_pdf`. `delivery`
never widens what an agent may call: it decides which of its tools survives the
budget.

### Settings and credentials (`config`)

A tool that needs a server address, an account or a password declares it
instead of inventing its own file:

```json
"config": [
  {"key": "smtp_host", "label": "SMTP server", "default": "smtp.example.com"},
  {"key": "smtp_user", "label": "User"},
  {"key": "smtp_password", "label": "Password", "secret": true,
   "description": "Stored on this server only."}
]
```

The tool's page (Tools → the tool) shows a *Settings* form. The values live in
`~/myagent/config/tools/<tool_id>.json` (permissions `0600`), never in the tool
folder, so the tool can be shared or versioned without them. Every run gets
each non-empty value as an environment variable: the key with a `TOOL_` prefix,
so `smtp_host` arrives as `TOOL_SMTP_HOST`. A missing variable means "not
configured", and the tool should say so in its error.

Keys are lowercase letters, digits and `_`. A `secret` field is covered in the
form until its eye is pressed; `GET /api/tools/{id}/config` returns it as it
is, like every secret of the app ([SECURITY.md](SECURITY.md#where-the-secrets-are)). The values are dropped when the tool is deleted. The model
sees only `name`, `description` and `parameters`.

## Tool groups (categories)

Related tools can share a **group folder**: a subfolder of the tools dir
*without* its own `tool.json`, whose subfolders are ordinary tool folders
(one level deep). The bundled `file_management/` is the reference example:

```text
~/myagent/tools/
├── file_management/        # group — no tool.json here
│   ├── file_read/          #   tool.json + run, as usual
│   ├── file_write/
│   ├── file_edit/
│   ├── list_dir/
│   ├── file_search/
│   └── make_dir/
├── library/                # another group: search the offline library…
│   ├── local_search/       #   …then read one result at length
│   └── local_read/
├── images/                 # draw a picture, rework it, cut its subject out
│   ├── generate_image/
│   ├── edit_image/
│   └── remove_background/
├── web/                    # search, browse, research, act
│   ├── web_search/
│   ├── browse_web/
│   ├── web_research/
│   └── browser/
├── self_management/        # MyAgent editing MyAgent — see the warning below
│   ├── manage_addons/
│   ├── manage_agents/
│   ├── manage_code/
│   ├── manage_mcp/
│   └── manage_tools/
└── shell_exec/             # ungrouped tool, same as before
```

The group name becomes the tools' `category` (a section in the UI); the folder
layout is the single source of truth, and a `category` key in `tool.json` is
ignored. Tool ids stay global (the leaf folder name): moving a tool into a
group changes nothing for the agents that reference it, and one id cannot exist
in two places (the flat copy wins).

An agent can be granted a whole group with the `<group>/*` wildcard in its
`tools` list, e.g. `"file_management/*"`, the analogue of the MCP
`mcp:<server>/*` wildcard. It expands at each turn to the group's tools *at
that moment*, so a tool added later is picked up automatically. The agent form
offers the group as a master checkbox (the wildcard) or tool by tool.

> **`self_management/` is the exception: never grant it as a wildcard.** A tool
> added to that group later would widen, on its own, what an agent may do to
> MyAgent itself, and these tools write agents, executable tool scripts and the
> server's own code. The agent form takes them out of the picker and offers
> them one by one, in their own box under the tool list; grant them by hand
> (`"tools": ["manage_tools"]`), never `"self_management/*"`.

One grant carries a second tool: `call_agent` always brings
`recall_delegation`, which reads back in full what an agent replied earlier in
the same chat and is useless alone. The registry applies the pair when it
expands an agent's grants, so a `tools` list holding only `call_agent` (by
hand, by `manage_agents`, or from before the two were joined) still delegates
with a findings block readable to the end. That is the only implied grant;
another needs a companion useless on its own that does not extend what the
agent can reach. Anything that widens reach is always written out.

### `group.json`: describing a group

A group folder may hold an optional **`group.json`** next to its tool folders;
the only file name that would break the layout rule is `tool.json`, which is
what makes a folder a tool.

```json
{
  "name": "Files",
  "description": "read, write, edit, append, list, search and show files and folders in the workspace."
}
```

| Field | Meaning |
|---|---|
| `name` | human-readable group name |
| `description` | one line saying what the group is **for**, in terms of what the agent would want to do |

It is read by the agent flag **«Activate automatically only when needed»**
(`Agent.lazy_tools`, the Tools tab of the agent form, under *Advanced*). With
the flag on, the turn opens with the list of categories the agent may switch
on instead of the tool schemas, and this `description` is the line the model
reads to choose one: write it as a purpose, not an inventory.

Without a `group.json` the category still appears, described by its
**members**: each tool id followed by the first sentence of its `tool.json`. A
malformed file is ignored with a warning and falls back to the same members.

The same fallback applies when the agent holds only **part** of the group: the
`description` describes the group entire, so an agent granted just `list_dir`
would read it, switch the category on and get a directory listing. Only what
the agent actually holds may describe it.

A **flat** tool (outside any group) is its own catalogue entry, described by
the **first sentence** of its `tool.json` description. Every sentence the
catalogue prints is capped at 100 characters on a word boundary: enough to
choose by.

The user layer wins a group described in both layers, like the tools, and the
file is mtime-cached and hot-reloaded like `tool.json`.

## The `run` contract

- `run` must be executable (`chmod +x`) and start with a shebang
  (`#!/usr/bin/env python3`, `#!/bin/bash`, `#!/usr/bin/env node`, …). The
  shebang also feeds the **language badge** in the Tools list: for a shell
  launcher (see [Python dependencies](#python-dependencies)) the exec'd script
  decides, so a Python tool behind a `/bin/sh` wrapper reads "Python".
- **Input:** the call arguments arrive as a single JSON object on **stdin**.
- **Output:** print the result (plain text) to **stdout**; the model gets that
  string verbatim.
- **Errors:** exit non-zero and write the message to **stderr**; the model gets
  `ERROR (exit N): <stderr>`. A timeout or a broken shebang is reported in-band
  as `ERROR: ...`, never as a crashed chat turn.
- **Working directory:** tools run in the agent workspace
  (`~/myagent/workspace/`), so relative paths land there; absolute paths work
  as usual.
- **Environment:** the process inherits the server's plus the paths it has
  **already resolved**. A tool that derives them from `$HOME` would read a
  different library than the one the UI shows.
  - `MYAGENT_APP_DIR`: the app's `server/` directory (lets a launcher find
    the app venv: `$MYAGENT_APP_DIR/.venv/bin/python`)
  - `MYAGENT_WORKSPACE`: the workspace path (also the tool's working dir)
  - `MYAGENT_HOME`: root of the runtime layout
  - `MYAGENT_LIBRARY`: the offline library folder
  - `MYAGENT_CACHE`: derived data, safe to delete (PDF text layers live in
    `$MYAGENT_CACHE/pdftext`)
  - `MYAGENT_STATE_DIR`: a folder of **this tool's own**
    (`~/myagent/state/<tool_id>`), created on demand and kept between runs,
    where a recurring tool remembers ids seen, a cursor and the last fetch time.
    Not the workspace, which holds the user's files, nor `MYAGENT_CACHE`, which
    may be wiped.
  - `TOOL_<KEY>`: the tool's settings, one per key declared in `config`.
  - `MYAGENT_AGENT_DIR`: the **calling agent's** working folder, when it has
    one (the *Working folder* field on the agent form). It varies per call and
    is absent for most agents. It is the default ROOT of a search
    (`local_search` and `local_read` use it in place of the shared library when
    no `path` is passed) and nothing more: not a second root for relative paths,
    where a `file_read` and a `file_write` of the same name would end in two
    different files with nothing to tell the model apart, and it does not move
    the working directory.

    A tool that honours it must fail loudly when the folder is missing, never
    fall back: an agent pointed at an unmounted drive has to say so. The server
    agrees: the list marks the folder (`folder_missing`), and a scheduled run of
    that agent fails before the model starts, to be retried.
  - `MYAGENT_INDEX_OCR`: `1` when the agent asked for scanned PDFs and images to
    be OCR'd while indexing.
  - `MYAGENT_EMBED_URL` / `MYAGENT_EMBED_MODEL`: an OpenAI-compatible
    `/v1/embeddings` endpoint, present only when the user has chosen an
    embedding model. It is always LOCAL: indexing sends the user's documents
    there, so the server refuses a remote one
    (`server/app/engine/embedding.py`), and a tool must treat their absence as
    "semantic search is off", never as an error.
  - `MYAGENT_READERS`: the user's [readers](READERS.md), the formats `file_read`
    knows beyond the bundled ones.
  - `MYAGENT_RESULT_CHARS`: how many characters of result the calling turn
    has room for, a digit counting as four (the small models' tokenizers make a
    token of each), present when the context window is known. A tool that can
    return part of a long result (`file_read`) sizes the part to it and puts
    the call that returns the rest above it.

## Returning somebody else's text

A tool that returns the text of a file, a document or a web page puts it between
two tags that repeat what was asked for, and everything it says itself above them:

```text
OK: first 14000 of 52310 characters.
<content https://example.org/page>
The page's own text...
</content https://example.org/page>
```

A small model asked to copy a text also copies a line printed next to it
([measured](BENCHMARK.md#what-a-tool-says-around-the-text)). `file_read`,
`local_read` (the document's id in the tags), `browse_web`, `web_research` and
`browser` work this way, and their `description` names the tags. Keep the whole
result under `max_output`: a cut there takes the closing tag with it.

## Returning files to the user (resources)

A tool can deliver a **file** to the chat (an image rendered inline, a
generated HTML page behind an open button, anything else as a download link)
without the content passing through the model. Write the file under the
workspace, then print a one-line marker on stdout:

```text
[[resource:<workspace-relative-path>|<mime type>|<short title>]]
```

Example (`run` script):

```python
open("_resources/chart.png", "wb").write(png_bytes)
print("[[resource:_resources/chart.png|image/png|Sales chart]]")
print("Chart generated from 42 data points.")
```

What happens to it:

- the marker never reaches the model: the executor replaces it with a one-line
  note ("shown to the user: <path>", or "NOT shown, nobody is watching this
  turn" when the turn is unattended, see below) and hands the UI the structured
  reference; the file is served by `GET /api/files/<path>`;
- output truncation (`max_output`) cuts the prose but **never** the marker
  lines;
- prefer `_resources/`: it is never auto-cleaned (unlike `_attachments/`, swept
  after 24h), so the file still renders when the session is reopened.
  Content-addressed names (`name-<hash>.ext`) keep re-runs from piling up;
- a marker whose file does not exist or points outside the workspace is
  dropped, with a warning in the server log.

To show a file that already exists, the bundled **`show_file`** tool in
`file_management/` prints the marker. It also takes an absolute or `~/` path: a
file outside the workspace is copied into `_resources/` and the copy shown, so
the files route keeps a single root; a copied HTML page loses its relative
links. Given an `http(s)` URL it shows a link that opens in a new window, the
marker carrying the URL in place of the path, and the step's resource is
`{url, mime, title}` with no `path`. **`write_pdf`**, in the same group, takes a
document in Markdown, renders it to a PDF (headless Chrome/Chromium, the browser
`browse_web` already uses) and delivers it in one call. `library/local_read`
uses it too.

How the user receives it depends on where they are:

- **web chat**: images render inline, an HTML page shows a live sandboxed
  preview (collapsible, with an *Open* button for a full tab), anything else a
  download card;
- **Telegram**: after the text reply, the bot sends the files themselves,
  images as photos, everything else as documents (max 5 per reply);
- **voice satellite**: nothing is sent (it's a speaker); the spoken reply
  names the file, and the conversation in the web UI shows it;
- **an autonomous wake**: nobody receives it. The reply of a wake is logged,
  not sent, so a file reaches somebody only as an attachment of `notify_user`.
  The note the model reads says exactly that instead of "delivered to the
  user"; a tool that phrases its own delivery line can do the same, since
  `MYAGENT_UNATTENDED=1` is in the environment of every tool call of such a
  turn (the three `images/` tools use it). Without it an agent draws the
  picture it was asked to send and then sends a caption alone, which is what
  happened on 2026-09-17.

### Declaring a view (the current state of something)

A picture that shows what something looks like **now** (a desktop's screen, a
satellite's screenshot) is a **view**, not a result. Declare it with `view`
instead of `resource`:

```text
[[view:<workspace-relative-path>|<mime type>|<slot>]]
```

- the **slot** names the thing the picture is of (the device tools send their
  own, e.g. `vaio_desktop`): the next view of the same slot replaces it, never
  another surface's;
- the web chat shows only the newest view of a slot, and a finished turn keeps
  only that one. The frames before it are deleted (moved to
  `_resources/views/`, swept after two days, while debug is on);
- Telegram and the other channels send the newest frame per slot;
- the model's side is unchanged: it sees every frame as it arrives, and the
  same one-line note as a resource.

A device tool declares this in its `tool.json` with `"view": true` (next to
`"returns": "image"`); a tool printing markers by hand writes `[[view:…]]`.
A photo taken on request (`take_photo`) is NOT a view: it is the result, and
every one is shown.

### Declaring a source

A tool that READS a document to answer (a library article, a PDF, a web page)
can declare it as a source. The web chat lists the sources under the reply, as
"Sources consulted", each one a link to the whole document. Same shape as a
resource, another keyword:

```text
[[source:<workspace-relative-path or http(s) URL>|<mime type>|<title>]]
```

- the path rules are the resource ones (a file under the workspace, or an
  `http(s)` URL with a host); for a document outside it, save a copy under
  `_resources/` with a content-addressed name, as `local_read` does;
- print it on every call that reads the document: the chat keeps one entry per
  document;
- the marker leaves **nothing** in the text the model reads. The tool's own
  output already says what was read, so the list costs the model no tokens;
- sources are never sent as files: Telegram and the other channels get the
  reply text only, which cites its sources in prose when the agent's prompt
  asks for it;
- images a tool delivers in the same call as a source are shown under that
  source, not with the answer's own files.

`library/local_read` declares every document it reads: a ZIM article as the
same self-contained HTML page `export=true` writes, a PDF, Office or text file
as a copy of the original (up to 25 MB; a larger one is read without a link).

## Minimal example

```bash
mkdir ~/myagent/tools/word_count
cd ~/myagent/tools/word_count

cat > tool.json <<'EOF'
{
  "name": "Word Count",
  "description": "Count the words in a text.",
  "parameters": {
    "type": "object",
    "properties": {
      "text": { "type": "string", "description": "Text to count" }
    },
    "required": ["text"]
  },
  "timeout": 5
}
EOF

cat > run <<'EOF'
#!/usr/bin/env python3
import json, sys
args = json.load(sys.stdin)
print(len(args.get("text", "").split()))
EOF

chmod +x run
```

Enable it in an agent's tool list and it is immediately callable.

## Tools for a recurring source

For a source an agent reads on a schedule, a tool that calls it directly beats
`web_search` + `browse_web`: lighter (no headless browser), the same fields
every time, and the repetitive part done deterministically. Leave the model the
judgment: ranking, summarizing.

- **Remember what it has seen**, in `MYAGENT_STATE_DIR`, so "new" means new
  since the last run, not since the start of the conversation.
- **Back off on HTTP 429**, honouring `Retry-After`: failing fast loses the
  day's run.
- **Follow pagination** up to a fixed cap, so one run cannot hammer the source.

A minimal skeleton (`run`, Python, standard library only):

```python
#!/usr/bin/env python3
import json, os, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

args = json.load(sys.stdin)
state = Path(os.environ.get("MYAGENT_STATE_DIR", ".")) / "seen.json"
seen = set(json.loads(state.read_text())) if state.exists() else set()
base = os.environ.get("TOOL_API_URL", "https://api.example.com/items")

def fetch(url, tries=4):
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == tries - 1:
                raise
            time.sleep(int(e.headers.get("Retry-After") or 2 ** attempt * 5))

new, page = [], 1
while page <= 5:  # hard cap: at most 5 pages per run
    data = fetch(f"{base}?{urllib.parse.urlencode({'q': args['query'], 'page': page})}")
    items = data.get("items", [])
    new += [i for i in items if i["id"] not in seen]
    if not data.get("next"):
        break
    page += 1

seen.update(i["id"] for i in new)
state.write_text(json.dumps(sorted(seen)))
print(json.dumps(new, ensure_ascii=False) if new else "No new items.")
```

Such a tool can also be a task's **check**: the scheduler runs it with no
model when the task is due and wakes the agent only if it printed something
(see *Checks* in [AUTONOMY.md](AUTONOMY.md)). For that, print nothing, or
`NOOP`, when there is nothing new: here, drop the `"No new items."` line.

## Letting the AI write the tool

The bundled **MyAgent Manager** agent does all of the above: describe the tool
you want and it writes the folder through `manage_tools`, which covers `list`,
`get` (metadata + run script), `save` (create/update), `test` (executes the
tool with sample arguments), `reset` (drop a local copy of a native tool) and
`delete`.

`save` refuses a script without a shebang, rejects Python syntax errors before
writing, and never touches internal tools; it uses the same copy-on-write as
the UI, so the AI can improve a native tool without damaging the original.
`delete` only removes user-created tools (a native tool is reset, not deleted)
and refuses `manage_tools` itself. After a `save` the result says the tool is
untested, so the normal loop is **save → test → fix → test**.

Anything it creates is an ordinary tool folder in `~/myagent/tools/`, editable
by hand or from **Tools**.

## Python dependencies

The tool subprocess uses whatever interpreter its shebang points at. If a
tool needs packages from the app's venv, launch that venv's Python explicitly
(see `server/tools/library/local_search/run` for the pattern):

```sh
#!/bin/sh
PY="${MYAGENT_APP_DIR:+$MYAGENT_APP_DIR/.venv/bin/python}"
[ -x "$PY" ] || PY="python3"
DIR="$(dirname "$(readlink -f "$0")")"
exec "$PY" "$DIR/main.py"
```

Node tools resolve `node_modules` relative to their own folder (`__dirname`),
not the working directory; see `server/tools/web/browse_web/`.

## Tools that run on the user's device

Some things can only be done where the user is. These are **device tools**:
not folders on the server, but code the chat page runs in the browser, with the
server passing the calls along.

The chat page has three:

| Tool | What the model gets | Browser API |
|---|---|---|
| `look_at_screen` | a picture of the screen as it is now | `getDisplayMedia` (desktop browsers) |
| `get_location` | `OK 44.40710,8.93470 ±20m` | Geolocation |
| `take_photo` | a photo from the camera | `getUserMedia` |

To use them:

1. In the agent form, switch on *Can use the tools of the user's device*.
2. In the chat, open the **+** left of the message box and, under *This
   device*, switch on what the agent may use. The browser asks permission at
   that moment: that click is the consent, and nothing is asked again during
   the turn. What is on shows as a label above the box.

The model sees only the tools that are on, and each call shows in the chat like
any other tool, with the picture it returned.

What to know:

- **A secure context is required**: `localhost` or HTTPS. Over plain HTTP on
  the LAN the *Device* section is not shown. See [INSTALL.md](INSTALL.md) for HTTPS.
- **Pictures need a model with vision.** `look_at_screen` and `take_photo` are
  not offered to a model that cannot see.
- **The screen is shared until you stop it** (from its label, the menu or the
  browser's own button) and never survives a page reload; position and camera
  come back, because the browser remembers their permission.
- **A device tool runs again when called again.** The screen a minute later
  is a new question; only the same answer twice stops the repeats.
- **A picture stays in front of the model for one round**, then a placeholder
  replaces it, so a long turn does not carry it at every step; the model can
  ask for a new one.
- **Only the streaming web chat has the page's tools.** Scheduled tasks,
  messaging channels and `POST /api/chat` run with nobody at a page to ask. A
  [satellite](#tools-of-a-satellite) is different: it is always reachable.
- **They run outside the [sandbox](SECURITY.md#sandboxed-agents)**, on the
  device.

### How it works

The device declares, the server calls, the device answers:

1. **Declare.** `POST /api/chat/stream` carries
   `device: {id, tools: [{name, description, parameters, returns}]}`: the tools
   that are on, shaped like a `tool.json`. `returns: "image"` marks a tool that
   answers with a picture. The definitions are cleaned like an MCP server's
   (schema flattened, description capped), and a server tool with the same name
   wins. An optional `replaces: [names]` sets those server tools aside for the
   turn, so the device does that job instead: it can only take tools away.
2. **Call.** When the model calls one, the turn's event stream carries
   `{"type": "device_call", "data": {id, device, tool, arguments, open}}`.
   The device named in `device` answers. `open` is false once the call is
   closed, so a client that replays the turn does not answer it again.
3. **Answer.** `POST /api/chat/device-result/{id}` with `{result}`, `{image}`
   (a `data:image/...` URI, with an optional short `result` the model reads
   in place of `OK`, before the picture and again after it) or `{error}`. No
   answer within a minute becomes `ERROR: no answer`.

To add a tool to the chat page, add an entry to `DEVICE_TOOL_LIST` in
`ui/lib/device-tools.js`: a definition for the model, `available()`, `enable()`
(where the browser's permission is asked) and `run()`.

### The browser extension

`browser-extension/` in the repository is an extension for Chromium-based
browsers (Chrome, Chromium, Edge, Brave, version 116 or later) and for Firefox
on a computer (140 or later). Its toolbar button opens MyAgent's chat in the
browser's side panel (Firefox's sidebar), and that chat can use
the tab you opened it on: open an address, read the page, click links and
buttons, fill in forms, take a picture of it. The agent works from your words
until it is done.

The panel keeps a **chat of its own**: opening it never disturbs a conversation
open in a MyAgent tab, and the two can be generating at the same time. It is an
ordinary chat otherwise: the agent and the model picked there answer it. Each tab
has its own, empty at first and kept until the tab is closed; after that it is in
the history, where any tab can pick it up again. In Firefox the sidebar stays
open on every tab: one without a chat shows a button that starts it, and closing
the sidebar takes the tools from every tab. Under the hood it is that client's *slot* of the active chat
(`#/chat?slot=<name>`, `app/routers/chat_scope.py`); a plain `#/chat` stays the
web UI's.

To install it:

1. In your MyAgent checkout run `python3 browser-extension/build.py`, then:
   - **Chrome and the like**: open `chrome://extensions`, switch on *Developer
     mode*, click *Load unpacked* and choose `browser-extension/dist/chrome`.
   - **Firefox**: open `about:debugging#/runtime/this-firefox`, click *Load
     Temporary Add-on* and choose `browser-extension/dist/firefox/manifest.json`.
     It lasts until Firefox closes: Firefox keeps only extensions signed by
     Mozilla. The MyAgent server must be as recent as the extension: an older
     one refuses to be shown in Firefox's sidebar.
2. If MyAgent is not at `http://127.0.0.1:8888`, add its address in the
   extension's options (right click on its button → *Options*). From another
   computer it must be HTTPS ([INSTALL.md](INSTALL.md)). Several instances can
   be added there: the panel opens the one chosen, and with more than one a
   list at its top changes it for that tab only.
3. In the form of the agent you want to use, switch on *Can use the tools of
   the user's device*, and pick that agent in the panel's chat. *Auto* works
   only when it picks an agent with that switch on.

In the panel the label **Browser tab** above the message box shows the tools
are on. Its **×**, or the **+** menu, switches them off. The agent gets six
tools:

| Tool | What it does |
|---|---|
| `open_page` | opens an address in the tab, then reads the page |
| `go_back` | goes back to the page before, then reads it |
| `read_page` | the page as text, with links, buttons and fields numbered `[1]`, `[2]`... (also the clickable texts of menus built by scripts). It waits for a page drawn by its scripts to stop changing. A long page comes in parts (`part`); `find` keeps only the lines with a word |
| `click` | clicks a numbered element, then reads the page |
| `type_text` | writes in a numbered field, or picks an option of a list; with `submit` sends the form and reads the page |
| `look_at_page` | a picture of the visible part of the page (vision models only) |

While the label is on, the agent's own browsers on the server (`browser`,
`browse_web`) are set aside for that turn, so a small model is never offered two
browsers with two sets of element numbers. The agent points at elements by
number, never by position: a 4B model fills a form this way. The element it acts
on is outlined in orange for a moment, so you can follow what it does.

What to know:

- **It works in your browser, logged in as you.** Mail, bank and shops are open
  to the agent as they are to you: watch what it does, and stop the turn when
  it goes where it should not. See [SECURITY.md](SECURITY.md#device-tools).
- **The panel belongs to the tab you opened it on.** On another tab it is
  hidden, and the agent goes on with its own while you do something else; click
  the button there for a second panel. A link meant for a new tab opens in the
  agent's. Only `look_at_page` needs its tab on show: Chrome takes pictures of
  nothing else.
- **Some pages are closed to extensions**: `chrome://` pages, the extension
  stores, the PDF viewer. The agent can open one for you, and is told it cannot
  read it.
- **Clicks and keys are not a real user's.** A page that accepts only real input
  (some editors and captchas) does not react.
- **Only the panel has these tools.** Telegram, scheduled tasks and other
  chats do not reach the browser.

### Tools of a satellite

A [satellite](../satellite/README.md) is a device too, and the server can reach
it whenever it wants. Its tools go to **every turn** of an agent with *Can use
the tools of the user's device*, from the web chat, Telegram, a scheduled task
or the satellite itself.

| Tool on the device | Name the model sees | What it does |
|---|---|---|
| `screenshot` | `vaio_screenshot` | a picture of the device's screen |
| `camera` | `vaio_camera` | a photo from the device's camera |
| `location` | `vaio_location` | the position set in the device's configuration |
| `shell` | `vaio_shell` | a bash command as the device's user, in its desktop session |

The name starts with the binding's id, so the model knows which machine it is
acting on and two satellites never collide. All are off by default and are
switched on **at the device**, in its page (*Agent access*) or in
`config.json`; the device refuses these settings from any other machine.

On the device a tool is a folder in `satellite/tools/` with the server's
[contract](#the-run-contract), plus two differences: a `tool.json` saying
`"returns": "image"` writes the picture's bytes (PNG or JPEG) to stdout instead,
and a non-zero exit status reaches the model as `ERROR: exit status N` plus the
output. To add one, create the folder and switch it on.

The server asks the device for `GET /tools` at most once a minute and calls
`POST /tool` with `{name, arguments}`; both carry the binding's token. A
satellite that is off offers nothing, and costs a turn three seconds once a
minute at most. Any device can answer these requests and offer its own tools
through a *Device* channel, which names the agents that get them: see
[AGENTS.md](AGENTS.md#devices-that-offer-their-own-tools).

## Shipping a tool with the app

To make a tool part of the repository, add its folder to `server/tools/`: the
native catalog, with no import and no seeding, so every install has it after an
upgrade; a user who edits it gets a local copy and can go back with **Reset**.

A tool only some installs can use (it drives a device, or fits one kind of
machine) is published as an [add-on](ADDONS.md) instead: a folder of
`contrib/`, installed on request from **Tools → Add-ons**.
