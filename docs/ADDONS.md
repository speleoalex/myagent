# Add-ons

An add-on is a package of [tools](TOOLS.md), [skills](SKILLS.md) and
[readers](READERS.md) that is not part of the app: something tied to a device you may not have, or to one
kind of machine. The ones kept in this repository live in `contrib/`, one
folder each; `install.sh` leaves that folder out of the install, so nothing in
it reaches a machine until you ask for it.

Install them from **Tools → Add-ons**: the catalog lists what is published,
**Install** copies the add-on's tools, skills and readers into your own layer
(`~/myagent/tools`, `~/myagent/skills`, `~/myagent/readers`). No restart: they
show up in Tools, Skills and Readers like the ones you wrote, and that is where a tool's settings are filled
in and where it is given to an agent.

## Layout

```text
contrib/tuya-thermostat/
├── addon.json                 # the manifest
├── README.md                  # not installed
├── fetch_key.py               # not installed: a helper to run by hand
└── tools/
    └── thermostat/            # a tool folder, as TOOLS.md describes it
        ├── tool.json
        ├── run
        ├── thermostat.py
        └── requirements.txt
```

```json
{
  "id": "tuya-thermostat",
  "name": {"en": "Tuya thermostat", "it": "Termostato Tuya"},
  "description": {"en": "…", "it": "…"},
  "version": "1.0.0"
}
```

| Part | Rule |
|---|---|
| `addon.json` | `id` (letters, digits, `.`, `-`, `_`), `version`, and `name` / `description` as a string or one string per language |
| `tools/<tool_id>/` | each folder with a `tool.json` is installed as the tool `<tool_id>` |
| `skills/<skill_id>/` | each folder with a `SKILL.md` is installed as the skill `<skill_id>` |
| `readers/<name>/` | each folder with a `reader.json` and a `reader.py` is installed as the reader `<name>` ([READERS.md](READERS.md)); `contrib/video-reader` is the example |
| anything else | stays in the package |

A tool id the app already ships becomes its *override*, in the same group
folder: the agents keep calling the tool they know and the add-on's version
runs. Uninstalling the add-on shows the shipped tool again.

A `requirements.txt` in a tool folder is installed into the server's
virtualenv, never with `--upgrade`. The tool must then run that Python and not
the system one: see [Python dependencies](TOOLS.md#python-dependencies).

## Installing

| From | How |
|---|---|
| Tools → Add-ons | `POST /api/addons/install` with `{"id"}` (a catalog entry) or `{"repo","ref","subdir"}` (any GitHub repository holding an `addon.json`) |
| a terminal | `cd ~/myagent/bin/server && .venv/bin/python -m app.addons install --path /path/to/the/addon` (or `--repo owner/name [--ref main] [--subdir path]`) |
| an agent | `manage_addons` (MyAgent Manager): `list`, and `install` of a catalog entry by id |

The terminal form runs from the `server/` folder of the install, with its
Python: `~/myagent/bin/server` for a per-user install, the checkout's `server/`
for `install.sh --dev`. `--path` is the way in for an add-on that is not on
GitHub. Both run the
installer plugins use ([PLUGINS.md](PLUGINS.md#installing)): a tarball over
HTTPS, only regular files extracted, the commit recorded in each installed
folder's `.installed.json`, the folder it replaces kept for **Previous
version**.

What to know before installing over something:

- a tool or skill of yours with the same id is replaced; it is what **Previous
  version** puts back;
- one that belongs to another add-on is never replaced: the install is refused
  before anything is written;
- an update replaces the changes you made to the add-on's tools from the Tools
  page, and removes a tool the new version no longer brings.

Uninstalling (`DELETE /api/addons/{id}`) removes the folders the add-on
installed, and the settings of the tools that no longer exist. A tool deleted
from the Tools page is simply no longer part of the add-on: there is no other
record of an add-on than the folders it installed.

## Publishing

Add the folder under `contrib/` and an entry to `server/plugins-index.json`:

```json
{"id": "tuya-thermostat", "kind": "addon",
 "name": {"en": "Tuya thermostat"}, "description": {"en": "…"},
 "version": "1.0.0",
 "repo": "speleoalex/myagent", "ref": "main", "subdir": "contrib/tuya-thermostat",
 "detect": [{"label": "tuya", "port": 6668}]}
```

`id`, `name`, `description` and `version` repeat the manifest: the catalog is
shown without downloading the packages, and `version` is what the page
compares with the installed one to offer an update. An add-on kept in another
repository is published the same way, with its own `repo`.

`detect` is optional: it says how `network_scan` recognises the device the
add-on is for, so a scan proposes `addon <id>` for it. Each entry is a
signature with a `label` and one or more conditions, all of which must hold:

| Key | Matches when |
|---|---|
| `port` | this TCP port is open |
| `probe` + `expect` | `GET <probe>` on `port` answers 200 with `expect` in the body |
| `banner` | the answer to `GET /` (Server header, title, page) contains this text, on `port` or on any HTTP port |
| `mdns` | the host advertises this service type, e.g. `_hue._tcp` |

A detect entry comes before the generic signatures of the tool, so on the
same port the add-on wins. See [AGENTS.md](AGENTS.md#finding-what-to-integrate).

## Trust

An add-on's tool is code the agents run on the server's machine, with the
rights of the server's user (see [SECURITY.md](SECURITY.md) for the sandbox an
agent can be given). So the rules are the ones of a plugin: installing requires
the API key whenever the server listens beyond loopback, and the page asks for
confirmation naming the repository for anything outside the catalog.

An agent installs only from the catalog, with `manage_addons`: an agent can be
steered by text it reads (a device's web page, a mail), and the catalog is
the list of packages someone chose to trust. The tool is marked
`restore_point`, so a [restore point](CONFIGURATION.md#restore-points) is
taken before the agent's first call, a turn from a messaging channel cannot
run it and a web chat cannot lend it. Plugins have no such tool.
