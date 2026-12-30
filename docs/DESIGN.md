# Why MyAgent is built this way

Most self-hosted agent platforms assume connectivity and a frontier model.
MyAgent assumes neither, and that assumption is the whole design.

## Small local models are the target, not a compatibility mode

This is the part a feature list can't show. Everything below exists because it
broke with a real 8B model, not because it seemed prudent:

- **Tool calls are parsed from plain model text** when the model has no native
  function calling, so a model without tool support is still an agent, not a
  chatbot.
- **A reply that *tried* to be a tool call and didn't parse** is handed back for
  a retry instead of becoming the answer. One stray quote used to end the turn
  with JSON as the user-visible reply.
- **Identical consecutive calls are dropped**, so a small model can't loop.
- **Textual tool documentation is injected only when the model has no native
  tool support.** Serving both protocols at once makes models write JSON as
  prose: we watched an agent answer `{"error": ...}` instead of calling the
  tool.
- **Deciding and answering use separate temperatures**, and the switch happens
  only when no further tool call is possible: after a tool result the model is
  still deciding.
- **The context window is probed from the backend**, not typed in and hoped
  for. llama.cpp reports its per-slot window; Ollama reports what it loaded.
- **An autonomous wake gets no chat history by default.** A recurring task's
  history is dozens of near-identical copies of itself, and a small model reading
  its own last output will reproduce it: one agent reported the same stale
  failure for three wakes after the problem was fixed. A task that needs its past
  asks for a number of its own runs, request and reply only.
- **Reasoning is a separate channel.** A thinking model's chain-of-thought
  never reaches the conversation, the next prompt, or a voice device's speaker.

- **Tool schemas and skills cost one line each until the model asks for
  them**, so they do not fill a small context.
- **As the context fills, old tool results are shortened first.** A turn's
  cost grows with the square of its length, and the results of calls already
  used are the part the model needs least.
- **What must happen is done by the server, not left to the model**: a skill
  started with `/name`, a check that needs no model, a file delivered to the
  chat by reference.
- **Limits are guards, not ceilings.** Iterations and tool calls are capped per
  agent against a runaway loop, and the caps can be raised: nothing here holds
  back a larger model.

## Tools are files

A tool is a folder with a `tool.json` and an executable `run` in any language,
reading JSON on stdin and writing to stdout. You version it with git, edit it
with your editor, and it hot-reloads, with no admin UI, no database row, no
build step. The AI writes new ones in exactly that format, so there is nothing
to register and nothing to migrate.

See [TOOLS.md](TOOLS.md) for the contract.

## Offline is the default path, not a degraded mode

The bundled Master looks up general knowledge in the offline library *before*
asking the Web Researcher, and the web tools are quarantined in one agent you can
delete. Nothing in the core path needs a socket to the internet; the online
extras are optional and marked as such.

The same principle decides smaller things: the library downloader is a separate
top-level folder you can delete, and `install.sh` draws the line at *content*:
it offers to install a missing package, but the gigabytes of archives are only
ever a command it prints, onto a disk only you can choose.

## One instance, one system user

MyAgent is meant to run on dedicated hardware that is always on: reminders,
checks and messaging channels work only while the machine does.

Each instance runs as one user of the operating system and uses that user's
permissions as its own. What an agent's tools can read, write or execute is
decided by file ownership, groups and `sudo` rules, which an administrator
already knows how to set and inspect. A second permission system inside the app
would have to be kept in step with that one, and could not stop a shell command
anyway.

In a home or a company with several people, each has their own system user and
their own instance, and all of them can use the same model server. Within one
instance there is one trusted user
([setup](INSTALL.md#several-users-on-one-machine),
[threat model](SECURITY.md#the-threat-model)).

## Deliberately not here

- **No visual workflow builder.** An agent is a model, a prompt and a list of
  tools. If you want to draw a graph, [Dify](https://dify.ai),
  [Flowise](https://flowiseai.com) and [n8n](https://n8n.io) do it well.
- **Semantic search is optional, and off by default.** The library is searched
  with the ZIM full-text index and a keyword scorer; choosing an embedding
  model in Settings adds vector search on top of that, over your own documents
  only (an encyclopedia already has a full-text index, so there is no reason to
  embed millions of articles). The original reason for leaving it out has not
  gone away, which is why it stays opt-in: on a disconnected box a second
  resident model costs exactly the VRAM your chat model needs, and while the
  index builds it competes with that model for the same backend. The embedding
  model must be a **local** one: indexing sends the contents of your documents
  to the endpoint, not just your question.
- **No accounts or RBAC inside the app.** The operating system has them:
  [one instance, one system user](#one-instance-one-system-user).
- **No sandbox by default.** Tools run as the server user. That's what makes
  "a folder with a `run` script" powerful, and it's why the API binds to
  `127.0.0.1`. A sandbox exists as a switch on single agents, see
  [SECURITY.md](SECURITY.md#sandboxed-agents).
- **Nothing to compile.** Python standard library + FastAPI on the backend,
  Preact + htm and Bootstrap on the frontend, loaded as plain files; four
  runtime dependencies.

## Next to similar projects

As of December 2026, going by each project's own README, release notes or
paper. These are larger projects, each stronger than MyAgent at what it is
built for:

| Project | Strongest at | MyAgent, by comparison |
| ------- | ------------ | ---------------------- |
| [OpenClaw](https://github.com/openclaw/openclaw) | reach: more than twenty messaging channels, companion apps for phone and desktop, a public skill registry. It states a minimum model, a Qwen3.5 4B on 8 GiB of host memory | Telegram, email and voice satellites only, and a small add-on catalog |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | a learning loop: the agent writes and refines its own skills from experience; several execution backends (Docker, SSH, serverless). It refuses a context window below 64,000 tokens | a simpler, opt-in memory (summaries by topic). Self-change reaches its own code, behind restore points |
| [OpenJarvis](https://arxiv.org/abs/2605.17172) | the same bet, measured: prompts, tools, engine and memory as a spec an LLM searches, so a local Qwen3.5-9B loses 5.6–16.5 points of accuracy against a cloud model where other frameworks lose 25–39 | the stack is fixed and tuned by hand on the 4B. Nothing here searches for a better configuration |
| [Agent Zero](https://github.com/agent0ai/agent-zero) | gives the agent a whole Linux desktop in a container, with a browser, shared documents and rollback | runs on the host without Docker; each agent gets a list of tools instead of a container |
| [Project NOMAD](https://github.com/Crosstalk-Solutions/project-nomad) | an offline knowledge server: Kiwix, school courses, maps, chat over documents | the same kind of library (ZIM archives), with agents that act on it: tools, schedules, devices. No maps, no courses |
| [Khoj](https://github.com/khoj-ai/khoj) (maintenance mode since 2.0.0, December 2026) | a second brain over your notes, with clients for Obsidian, Emacs and WhatsApp | about acting on a machine and its network more than about retrieving notes |

OpenJarvis is the closest to this document's thesis, and the only one above
that measures the cost of the swap: the drop it reports is small in its own
stack and large in frameworks built around a cloud model, because prompts, tool
descriptions and runtime settings there were co-designed for the model being
replaced. That is the same claim as "small local models are the target, not a
compatibility mode", measured from the other side: what a local model can do is
mostly a property of the software around it. MyAgent makes that bet by hand,
for one size; OpenJarvis searches for it.

What MyAgent does not have: a community (it has one maintainer), a skill
registry, more than two messaging channels, mobile apps (the UI installs as a
web app), Windows support outside WSL2, a sandbox that is on by default. How
far a 4B model gets when changing MyAgent's own code is still being measured:
the mechanism (restore point, timed trial, undo) is the same for every model.

What is uncommon to find together: a stated minimum that is tested (a 4B model
on an 8 GB board or a 4 GB GPU), an offline path that includes the library and
the pictures, tools that are plain folders in any language, no Docker, Node or
database needed by the core, and changes to its own code that can be undone.

Naming a size is no longer unusual, as the table above shows. The test of
December 2026 that OpenClaw and other harnesses were not usable with a 4B model
predates `openclaw/small`, the profile a 4B is meant to run under. Redone
against that profile, the sentence no longer holds: OpenClaw completes most of
the work. What the same test does show is where the size is won or lost, and
that the model counts as much as the harness:

- **OpenClaw** sends about four and a half times the prompt of MyAgent's
  minimal agent for the same work.
- **OpenJarvis** spends a little less prompt than MyAgent. With the original
  weights it still fails three cases in every series, one of them because its
  agent truncates a long message.
- **The model, not OpenJarvis:** two failures first put on OpenJarvis went away
  with the original weights. They were an edit it reported but did not make,
  and a missing file it searched for until its turns ran out.
- **Master:** the agent an installation ships passes 48 turns of 58, at its own
  sampling. The minimal agent shows what the size allows, not yet what the
  default agent delivers.

Details and caveats: [the benchmark](BENCHMARK.md).
