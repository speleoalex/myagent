# Plugins

A plugin extends a running myagent: it can mount API routes, publish services on
`app.state` and run background tasks. It is **not** in the core: it is
installed separately under the user's home and discovered at startup.

myagent standalone works offline and carries no code for optional online
services; adding one is explicit, removing it is deleting a directory.

The `connectors` plugin (messaging channels) is the reference:
`connectors/plugin/`, installed from **Settings → Updates and plugins** or with
`connectors/install.sh`.

## Layout

```text
~/myagent/plugins/<id>/
├── plugin.json          # manifest (required to be installable)
├── plugin.py            # entry point (required)
├── requirements.txt     # extra Python deps, installed into server/.venv
└── myagent_<id>/        # the plugin's own package
```

```json
{
  "id": "connectors",
  "name": {"en": "Channels", "it": "Canali"},
  "version": "1.0.0",
  "description": {"en": "…", "it": "…"},
  "requires_api": 1
}
```

`id` must equal the install directory: the installer takes the directory name
from it. `name` and `description` are a string or a per-language object.
`requires_api` is the plugin API level the code was written against
(`PLUGIN_API` in `server/app/plugin_installer.py`, bumped when the surface
below changes incompatibly): a plugin asking for a newer one is refused with
"update MyAgent first", not installed to fail at import.
`MYAGENT_PLUGINS` overrides the root.

A directory is **skipped** when its name starts with `.` or `_`, or ends with
`.disabled`. Renaming `connectors` to `connectors.disabled` parks a plugin
without deleting it. The installer uses the same rule: a new version is staged
as `.<id>.new`, the replaced one kept as `.<id>.prev`.

## Entry point

```python
def register(app) -> None:            # required, called at startup
async def startup(app) -> None:       # optional, called from the lifespan
async def shutdown(app) -> None:      # optional, called from the lifespan
```

`register(app)` receives the FastAPI application. That is the whole contract:
`app.state` is how every router reaches its services, so there is no context
object to keep in sync.

```python
def register(app) -> None:
    app.state.myplugin = build_services(app.state)
    app.include_router(my_router, prefix="/api/myplugin", tags=["myplugin"])
```

Rules that are not optional:

- **Mount routes under `/api/<plugin>/`.** Everything under `/api/` inherits
  the `MYAGENT_API_KEY` gate, and a plugin prefix keeps two plugins from
  fighting over a generic name like `/api/contacts`.
- **Publish exactly one `app.state` key, named after the plugin.** That
  namespace is shared with the core and every other plugin.
- **Start background tasks in `startup`, not `register`.** Tasks need the
  running event loop, which does not exist yet at `register`.
- **Never use `app.router.on_startup.append(...)`.** The app passes a custom
  `lifespan=`, which replaces Starlette's default handler, so those callbacks
  never run and never say so.
- **Put `register`'s router mounts last.** If building the services raises, no
  endpoint is left mounted with nothing behind it.

## What a plugin may import from the core

A plugin runs in myagent's process, so `from app...` works and duplication is
unnecessary. What the connectors plugin uses:

| Import | For |
|---|---|
| `app.ids.check_id` | the one definition of the safe entity-id charset |
| `app.storage.store.JsonStore` | one JSON file per record, atomic, 0600 |
| `app.storage.attachments.store_attachment` | put binary content where tools can open it |
| `app.storage.sessions.write_json` | atomic write of a single document |
| `app.routers.secrets.SECRET_MASK` | the "keep the stored secret" sentinel on writes |
| `app.engine.channel_turn.run_channel_turn` | one agent turn on a channel session |
| `app.engine.executor.AgentExecutor` | build an executor for an agent |
| `app.models.ChatRequest` | the validated turn request |
| `app.engine.device_tools.DeviceTools` | the tools a device offers, and how a call reaches it |
| `app.engine.ocr.lines` / `ocr.plain` | the words tesseract reads in a picture, with their boxes: the Desktop channel finds the text to click with them, and the privacy masking covers the names a picture carries with the same run |

A core tool can also *read* a plugin through its `app.state` key: `notify_user`
turns *"message Alessandro on Telegram"* into a chat id with the connectors
plugin's `resolve_recipients(name, channel, binding_id, agent_id)`, called when
it is given a name. Keep such a seam a plain method returning `(results, error)`;
an error the caller can read beats an exception, because the caller is a
language model. The same tool calls `notify(chat_id, text, subject, files)`, optional, found
with `getattr` so older plugins work through `send`; the return names the files
the transport could not carry. For several
recipients on one bot it first tries
`notify_group(chat_ids, text, subject, files)`, with the same return: ONE
message to all (mail puts every address in `To:`); without it, one `notify` per
recipient, right for a chat transport.

Every turn asks the plugin's `devices(agent)` for the devices that offer their
tools to that agent (`remote_devices` in `app/engine/device_tools.py`), as a
list of `DeviceTools`. Which agents a device serves is the plugin's rule,
decided before any call.

These are internal APIs, not frozen: a plugin importing them follows the core.
Keep the list short and stated, so a refactoring knows what it may break.

## Where plugin state goes

**Under `~/myagent/<plugin>/`, never inside `~/myagent/plugins/`.**

`plugins/` holds code: a reinstall replaces that plugin's own folder and keeps
the previous one as `.<id>.prev` for a rollback, leaving the other plugins
alone. State, such as the connectors plugin's bot tokens, must survive that and
an uninstall. Follow the core's pattern:

```python
STATE_DIR = Path(
    os.environ.get("MYAGENT_MYPLUGIN_DIR") or (Path.home() / "myagent" / "myplugin")
).expanduser()
```

`.expanduser()` matters: without it `MYAGENT_MYPLUGIN_DIR=~/…`, as in a systemd
unit, creates a directory literally named `~` in the working directory, and
the data disappears on the next deploy.

## Isolation: a plugin shares the process

The rules exist because the failure modes of a shared process were measured.

- **Every background task catches its own exceptions.** A task that raises does
  not stop the server, but it stops that task with no explanation unless it
  records why.
- **Every retry loop has a counter and an auto-pause.** An unbounded backoff
  loop fills the *agent's* journal forever, and a status that flips back to
  "running" after each failure hides an outage of hours.
- **Nothing blocking on the event loop.** It serves the UI and every SSE
  stream; Base64-encoding a 15 MB upload, or any CPU work, goes in
  `asyncio.to_thread`.
- **Bound your concurrency.** Inbound work shares the process and the local
  model with the web UI; an unbounded burst makes the UI unusable.
- **Heavy native dependencies belong in a subprocess.** A segfault in a native
  library takes down every chat; the connectors plugin transcribes voice notes
  through `app.speech`, which keeps the Audio reader's transcriber
  (`readerkit.py --serve`) in its own process, with a timeout and a guaranteed
  kill, not a Whisper runtime in-process.
- **Namespace your loggers** (`logging.getLogger("myplugin.…")`): the journal
  is shared, and `journalctl -u myagent -f | grep myplugin` finds your lines.
- **Never let a secret reach a user-facing string or a log line.** If your
  transport builds URLs with credentials, HTTP client errors quote the failing
  URL, and `httpx` logs every request line at INFO.

## Failures are contained by the loader

Discovery, import, `register`, `startup` and `shutdown` are each guarded: a
failure is logged as a warning and the server starts anyway, which matters
more than the lost optional service.

A plugin that failed to load is **reported, not hidden**: `GET /api/plugins`
returns it with `loaded: false` and the error, so the UI can say "installed but
broken" instead of "not installed".

```console
$ curl -s localhost:8888/api/plugins
{"plugins":[{"id":"connectors","loaded":true,"error":""}]}
```

The frontend uses it to decide whether to show a plugin's menu entry: mark it
`class="d-none" data-plugin="<id>"` in `ui/index.html`, and
`App.pluginsReady()` reveals it. A plugin's routes do not exist when it isn't
loaded, so they answer 404; the core does not shim them, since that would mean
naming a specific plugin.

## Installing

One code path installs a plugin, `server/app/plugin_installer.py`, reached three
ways:

| From | How |
|---|---|
| Settings → Updates and plugins | `POST /api/plugins/install` with `{"id"}` (a catalog entry) or `{"repo","ref","subdir"}` (any GitHub repository) |
| a git checkout | `bash connectors/install.sh` (also run by `update.sh`) |
| a terminal | `cd server && .venv/bin/python -m app.plugin_installer install --repo owner/name [--ref main] [--subdir path]` (or `--path dir`) |

A source is a **GitHub repository + ref + subdirectory**, downloaded as a
tarball over HTTPS: no git and no checkout, so it works for a service-account
install too. The subdirectory lets one repository hold several packages. In
order, the installer:

1. extracts only regular files and directories under the subdirectory (links
   and `..` members are dropped), and records the commit the archive was cut
   from in `<plugin>/.installed.json`;
2. validates the manifest: safe `id`, the id the caller asked for, a
   `plugin.py`, a `requires_api` this core provides;
3. installs every `requirements.txt` into the server's virtualenv, never with
   `--upgrade`, so core dependencies do not move; a failure here is a warning
   and that part of the plugin degrades;
4. verifies the core still imports, then swaps the new tree in, keeping the
   previous one for `POST /api/plugins/{id}/rollback`.

Plugins load at startup, so a change takes effect at the next restart. The
install restarts nothing: `GET /api/plugins` reports `restart_needed`, and the
page offers **Restart now** (`POST /api/system/restart`), which stops
gracefully and re-executes in place (same pid, same unit), in every install
mode. It refuses while answers are being generated
unless forced.

Uninstalling (`DELETE /api/plugins/{id}`, or `rm -rf ~/myagent/plugins/<id>`
plus a restart) removes the code only. Say in your README what state is left
behind.

### The catalog

`server/plugins-index.json` lists the installable packages. The server reads
it from GitHub (`MYAGENT_PLUGIN_INDEX` overrides the URL) and falls back to the
copy shipped with the install when offline.

```json
{"packages": [{
  "id": "connectors", "kind": "plugin",
  "name": {"en": "Channels", "it": "Canali"}, "description": {"en": "…"},
  "version": "1.0.0",
  "repo": "speleoalex/myagent", "ref": "main", "subdir": "connectors/plugin"
}]}
```

`version` must match the manifest at that location: the UI compares it with
the installed one to offer an update. `kind` is `plugin`, `addon` (tools and
skills, see [ADDONS.md](ADDONS.md)), or a kind a plugin defines for its own
extensions; the connectors plugin uses `channel` (see
`connectors/README.md`). Publishing a plugin from another repository is
adding an entry here; nothing else in the core changes.

### Trust

A plugin is code running inside the server, with every API key, bot token and
conversation in reach. The installer protects the install step (HTTPS only,
validated ids, nothing written outside the target) but cannot make an untrusted
plugin safe. Installing requires the API key whenever the server listens beyond
loopback, the UI asks for confirmation naming the repository for
anything outside the catalog, the installed commit is recorded, and no agent
tool exposes installation.
