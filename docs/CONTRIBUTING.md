# Contributing

Issues and pull requests are welcome. The pieces are small on purpose, so a
first contribution does not need the whole codebase:

- **A tool**: a folder with a `tool.json` and an executable, in the language
  you prefer ([contract](TOOLS.md)). One that needs an account or special
  hardware goes in `contrib/` as an [add-on](ADDONS.md).
- **A skill**: a folder with a `SKILL.md` ([how](SKILLS.md)).
- **A model provider**: one module in `server/app/engine/providers/`, found
  without being registered ([guide](ARCHITECTURE.md#model-providers)).
- **A messaging channel or a plugin**: [the plugin contract](PLUGINS.md).
- **A UI language**: one file in `ui/js/i18n/` with every key of `en.js`,
  plus its code in `I18n.LANGUAGES` (`ui/js/i18n.js`). index.html lists only
  English: the dictionary of the language in use is the one written onto the
  page, and the others arrive when they are chosen in Settings.
- **A report from a small model.** With debug on in Settings,
  `~/myagent/logs/api.log.md` holds every call to the model word for word:
  the turn where a small model went wrong is the most useful thing to attach
  to an issue.

## The stack

Keep it boring: Python standard library + FastAPI on the backend, Preact + htm
and Bootstrap on the frontend, loaded as plain files with no build step. Four
runtime dependencies. Before adding a fifth, check whether the standard
library does it in a few lines.

Why things are built the way they are: [DESIGN.md](DESIGN.md). How the parts
fit: [ARCHITECTURE.md](ARCHITECTURE.md).
