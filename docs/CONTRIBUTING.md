# Contributing

Issues and pull requests are welcome. The pieces are small on purpose, so a
first contribution does not need the whole codebase.

## Where to start

| You want to add | What it is | Guide |
| --- | --- | --- |
| a tool | a folder with a `tool.json` and an executable, in the language you prefer | [TOOLS.md](TOOLS.md) |
| support for a device, or for a service that needs an account | the same tool, published in `contrib/` as an add-on | [ADDONS.md](ADDONS.md) |
| a device the network scan recognizes | one line in `server/tools/network_scan/signatures.json` | [what the scan does](AGENTS.md#finding-what-to-integrate) |
| a file format | a folder with a `reader.json` and a `reader.py` | [READERS.md](READERS.md#writing-a-reader) |
| a skill | a folder with a `SKILL.md` | [SKILLS.md](SKILLS.md#writing-one) |
| an MCP server in the catalog | a folder in `server/mcp-presets/` with a `preset.json` and an icon, no code | [MCP.md](MCP.md) |
| a model provider | one module in `server/app/engine/providers/`, found without being registered | [ARCHITECTURE.md](ARCHITECTURE.md#model-providers) |
| a messaging channel or a plugin | a folder with a manifest and a Python module | [PLUGINS.md](PLUGINS.md) |
| a benchmark case | a JSON file in `bench/cases/`: a task, its files, a check with one right answer | [bench/README.md](../bench/README.md#the-29-cases) |
| a UI language | one file in `ui/js/i18n/` with every key of `en.js`, plus its code in `LANGUAGES` (`ui/js/i18n.js`) | the existing ones |

Tools, skills and readers also work from your own `~/myagent`, without touching
the repository: write one there, use it, and send it when it is good.

A report is a contribution too. See [reporting a problem](#reporting-a-problem).

## Running your copy

You need Python 3.10+ on Linux or macOS; on Windows, use WSL2. Fork the
repository on GitHub, then:

```bash
git clone https://github.com/<you>/myagent.git
cd myagent
./install.sh --dev      # dependencies inside the checkout, no service
MYAGENT_HOME=/tmp/myagent-dev MYAGENT_PORT=8899 server/.venv/bin/python server/main.py
```

Open <http://127.0.0.1:8899>. To answer, the agents need a model: a local
server or an API key ([requirements](INSTALL.md#requirements)).

**Keep `MYAGENT_HOME` on a separate folder while you develop.** Without it the
server uses `~/myagent`, where the agents and conversations of your real
installation are. The separate folder starts out as a new installation; delete
it to start again.

After a change:

- **tools, skills and readers** are picked up without a restart;
- **Python code of the server** needs one: stop it and run it again;
- **a UI file** needs a new `?v=` where `ui/index.html` lists it, and a new
  `CACHE` name in `ui/sw.js`, or browsers keep the old copy. For a dictionary
  other than English, raise `VERSION` in `ui/js/i18n.js` instead of the `?v=`.

[ARCHITECTURE.md](ARCHITECTURE.md) says how the parts fit, and ends with a
table of [which file does what](ARCHITECTURE.md#key-files).
[DESIGN.md](DESIGN.md) says why they are built that way.

## Before you open a pull request

- **One change per pull request**, as small as it can be.
- **For a change to the core** (the turn loop, privacy, security, storage), open
  an issue first, so that we agree on the direction before you spend the time.
  The additions in the table above need no permission.
- **If you touched `ui/`**, the type check must print nothing (it needs Node, and
  this version of TypeScript: 7 reports errors the project does not check for):

  ```bash
  npx -p typescript@5.9.3 tsc -p jsconfig.json
  ```

- **If you touched `bench/cases/`**, `python3 bench/run.py --validate` must pass. It
  checks the cases themselves and needs no model.
- **If you say that a change helps a small model**, measure it: separate runs,
  the old and the new version alternated, the results in the pull request. "No
  measurable difference" is a useful answer too. [BENCHMARK.md](BENCHMARK.md)
  lists what has already been tried.
- **New UI text** goes in all five dictionaries of `ui/js/i18n/`. If you do not
  speak one of the languages, say so in the pull request.
- **Documentation changes with the code** it describes, in the same pull
  request. `README.md` and `README.it.md` say the same things.
- **Say what you tried**: the steps, the system, and the model if one was
  involved. There is no public test suite yet, so this is what the review
  starts from.
- **Code, comments and commit messages are in English.** Comments say why, not
  what.

Code written with an AI assistant is fine, as long as you have read it, tried it
and can answer for it.

## What fits, and what does not

- **Few dependencies.** Python standard library + FastAPI on the backend, Preact
  + htm and Bootstrap on the frontend, loaded as plain files with no build step.
  Before adding a dependency, check whether the standard library does it in a
  few lines.
- **It must work well with a small model, and not hold back a large one.** What
  has to happen is done by the code, not left to the model's cooperation. Text
  the model reads (prompts, tool descriptions, results) stays short: the outcome
  first, then the data.
- **It must work offline.** A feature may need the network, but the rest of the
  application must not stop without it.
- **No accounts or roles inside the app.** Each instance belongs to
  [one system user](DESIGN.md#one-instance-one-system-user), and the operating
  system decides what it can do.

## Reporting a problem

[Open an issue](https://github.com/speleoalex/myagent/issues) with what you did,
what you expected and what happened, plus the system, the version (the commit)
and the model.

When a small model goes wrong, the most useful thing is the exact text it
received and answered. Switch debug on in Settings, repeat the turn, and look in
`~/myagent/logs/api.log.md` (`logs/` in your `MYAGENT_HOME`, if you set one).

> **Never attach that file whole.** It holds conversations word for word, with
> whatever the agents read: documents, addresses, messages, possibly passwords.
> An issue is public. Copy only the calls of the turn in question, and replace
> personal data and keys before you paste them.

**A security problem** does not go in a public issue: use
[Report a vulnerability](https://github.com/speleoalex/myagent/security/advisories/new),
which only the maintainer reads.
[SECURITY.md](SECURITY.md) says what counts: some things, such as a tool running
with the server user's permissions, are how MyAgent is meant to work.
