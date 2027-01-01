# Architecture

MyAgent is an AI agent platform built around **atomic agents** (model +
system prompt + tools). Stack: FastAPI backend (`server/`), Preact + htm and
Bootstrap 5 frontend with no build step (`ui/`), plain-JSON storage. An optional
messaging plugin lives in `connectors/`, installed separately
(`docs/PLUGINS.md`).

It runs **without internet**: a local model serves inference, `local_search` /
`local_read` answer from the offline library (`~/myagent/library`), and
`http_request` reaches IoT devices on the LAN. Web tools are an optional online
extra.

## Repository layout

```text
server/
├── main.py            # FastAPI entry point
├── requirements.txt
├── app/
│   ├── config.py      # all paths and env vars
│   ├── models.py      # Pydantic models (Agent, ModelConfig, Settings, ...)
│   ├── engine/        # executor, LLM provider, model probe, live runs
│   │   ├── providers/ # one module per model provider
│   │   └── turn/      # the parts of an agent's turn, one module each
│   ├── mcp/           # MCP client, connection manager, naming, result mapping
│   ├── routers/       # /api/* endpoints
│   ├── storage/       # JSON stores, sessions
│   └── tools/         # tool registry + internal tool handlers
├── config/            # bundled seed: default agents, models, settings.json
└── tools/             # bundled seed: default tool folders
ui/                    # static SPA (index.html, js/, css/, vendor/)
connectors/            # optional Telegram plugin: source only, NOT deployed
                       # with the core (installed to ~/myagent/plugins/)
```

## Request flow

1. The frontend sends to `POST /api/chat/stream` (SSE) or `POST /api/chat`. A
   file attached in the web chat is uploaded first, as it is, with
   `POST /api/chat/attachments?name=` (raw body, max 20 MB) into
   `workspace/_attachments/`; the message carries only its `path` (plus a
   downscaled preview for a picture). The executor gives every other
   attachment a file there too; a text file
   enters the prompt up to a share of the model's window, the rest stays in
   the file.
2. `server/app/routers/chat.py` → `AgentExecutor`
   (`server/app/engine/executor.py`).
3. `AgentExecutor` loops: LLM call → parse tool calls → execute tools →
   repeat (bounded by per-agent `max_iterations` and `max_tool_calls`, renewed
   up to three times the set numbers while the calls bring something new: `Limits._renew_budget`).
   `run_stream()` is the single implementation, an async generator of SSE
   events; `run()` drains it for non-streaming callers (`POST /api/chat`,
   `call_agent`).
4. `LLMProvider` (`server/app/engine/llm_provider.py`) makes the call. It
   holds what every provider shares (retries, the adaptations after a 400,
   fitting the context window, the trace) and hands the rest to the model's
   provider module: see [Model providers](#model-providers).
5. `ToolRegistry` (`server/app/tools/registry.py`) dispatches each tool call
   to an external subprocess or an internal Python handler.

SSE events: `token`, `reasoning`, `tool_start`, `tool_result`, `clear_tokens`,
`notice`, `agent` (Auto mode: the resolved agent id, sent before the first token
so the UI labels the bubble at once), `error`, `done`, `stopped` (from the
live-run manager) and `agent_event`, a delegated sub-agent's live activity
wrapped as `{"path": ["agent", "ids"], "calls": [0, 2], "event": {inner event}}`.
The `path` is the delegation chain from the top level, *flattened*: each
delegation level prepends its sub-agent's id to an inner `agent_event` instead
of re-wrapping it: one envelope shape at any depth. `calls`
holds, for each agent of the path, the number of the call that started it;
`tool_start` and `tool_result` carry the same number as `call`, and consumers
pair events by it, not by arrival order. A `tool_result` may carry `resources`,
files delivered to the chat (see *Resources* under
[Tool system](#tool-system)); `GET /api/files/{path}` serves them.

## Executor details (`server/app/engine/executor.py`, `server/app/engine/turn/`)

- **Tool-call deduplication**: a call that already succeeded in the turn with
  the same arguments is not run again, even with other calls in between. A call
  whose answer can change runs again until it gets the same answer twice: a
  failed call, a device tool, a tool declared `volatile` ([TOOLS.md](TOOLS.md)).
- **Files the answer names**: after a turn with a tool, a file the final answer
  names, absent from disk and named by no tool call of the turn, is recorded as
  `unbacked_files` in the turn's trace and debug log. A file `file_read` failed
  on and that does not exist is recorded as `missing_reads`, with the tools
  called after it. Only recorded
  (`server/app/engine/turn/claimed_files.py`).
- **Two temperatures**: `temperature` for tool-calling decisions,
  `response_temperature` for the final answer. The switch happens only when no
  further tool call is possible (tool budget spent, or last iteration); after a
  tool result the model is still *deciding*, at the tool-calling temperature.
- **Native tool calling is the default**: the `tools` array is sent and the
  endpoint's answer decides. A 400 downgrades to the text protocol below and the
  rejection is remembered process-wide. For
  llama.cpp the probe comes first: a chat template without tool support
  (`/props` → `chat_template_caps.supports_tools: false`) makes the server drop
  `tools` and still answer 200.
  `ModelConfig.supports_tools` overrides the probe (`null` = auto, `false` = text
  protocol, `true` = skip the probe); the form exposes *Tool calling: Auto /
  Native / Text*.
- **Text protocol (fallback)**: ONLY without function calling is the tool schema
  injected into the system prompt; in native mode the `tools` payload is the
  documentation, and injecting both made models emit JSON as prose. Textual calls
  are parsed by `server/app/engine/toolcall_parser.py` (JSON and Python-style
  calls in plain text, Claude's `<invoke>` markup and Qwen's
  `<function=…><parameter=…>`). Results come back as a `TOOL RESULTS:` user turn, and the
  assistant turn replays the call the model just made, marker line plus canonical
  JSON: a bare `(used tool: X)` marker was copied as the next reply and ended the chain. A
  reply that meant to be a call but does not parse (one stray quote is enough) is
  not accepted as the final answer: the model sees the problem and is asked to
  resend it, at most twice per turn. An answer that merely *mentions* a tool is
  never a call: in native mode the parser engages only on an explicit JSON call
  shape or Qwen's call markup, which llama.cpp sometimes leaves in the text
  instead of returning a structured call, and a Python-style `tool("...")` with
  no key=value arguments is prose, not a call with empty arguments. Agent system prompts should not re-document
  their tools with JSON examples: the platform documents them in the active
  protocol. A text call is recognised only once the reply is complete, then taken
  back with `clear_tokens`; while it streams the chat folds it under
  *Generating...* from its first line (`AnswerText` in
  `ui/components/chat-message.js`).
- **Agent chaining**: `call_agent` delegates a message to another agent (max
  depth 5), gated per agent: `callable` says whether an agent may be called at
  all, `callable_agents` who it may call (empty = nobody, missing = everybody).
  An agent holding `call_agent` is told who it can reach and what each can do:
  the system prompt gets an **Available Agents** directory, one minimal line per
  reachable agent with its description and tool ids, and `call_agent`'s
  `agent_id` is an `enum` of those ids. Both derive from the `agent_can_call()`
  gate that enforces the call.
  Between agents only `message` in and `reply` out travel, never the parent's
  history. One addition: when the sub-agent delivered files (an image it drew, a
  document it wrote), a closing note names them, because the trace goes to the UI
  and not to the calling model. The sub-agent's activity
  streams live: `call_agent_handler` passes an `event_sink` to the sub-executor's
  `run()`, which forwards tokens and tool events as `agent_event` envelopes onto
  the parent's queue (`push_sub_event`), drained by the parent's tool loop
  *while* the tool task runs (`_follow`). They land between the parent's
  `tool_start` and `tool_result` for the step, where the UI nests them in a
  collapsible sub-agent block, and the forwarded `tool_result` events are the
  real `step_summary` projections.
- **Delegations that follow one another run together.** Several consecutive
  `call_agent` calls start at once (`_started_together`, four at a time), each
  awaited at its own turn, in call order. Only
  delegations: any other two tools may depend on each other. Each call is
  numbered by the trace step it becomes (`_CALL`, a context variable set in the
  call's own task), how a sub-agent's events and trace find it. Sub-agents on one
  local model with a single slot still queue there.
- **A delegation can also run in the background** (`server/app/engine/jobs.py`).
  An agent with `background_jobs: true` gets one optional parameter on
  `call_agent`, `background`, and only at the top level of a turn with a chat to
  report to (`AgentExecutor.may_background`: web chat, connector chat or an
  autonomous agent's own session).
  With `background: true` the call returns at once (`JOB_STARTED`) and the work
  becomes a *job*: a task with a `job` block (`TaskJob` in `models.py`), hidden
  from the task list and tools, run by `JobRunner` on the autonomy tick in a
  session of its own (`job_<task id>`). Jobs are watchable and stoppable like chat
  turns through `LiveRunManager` (`/chat/stream/attach?session_id=job_…`,
  `/chat/stop?session_id=job_…`). A job turn cut by the tool budget is not forced
  to answer: it writes a DONE/NEXT note (`JOB_CUT`) and the next turn continues
  from it (`JOB_CONTINUE`), up to `MAX_TURNS`; a turn repeating the previous
  calls ends the job as blocked. When the job ends, the result returns as a new
  turn of the caller in the launching chat, *report* in `reply_to`: the web chat
  (`unread` if no longer current), a connector chat (`deliver_reply`), or an
  autonomous session (the report waits while the agent is disabled). Only the
  `JOB DONE|FAILED|STOPPED` header stays in the conversation, and the job's
  delegation step opens the trace, drawn as a sub-agent block under a notice row.
  Then task and job session are deleted. Constants: `MAX_RUNNING` jobs at once,
  `MAX_PER_CHAT` at work per chat (one that ended and waits to report does not count), `MAX_CHAIN` jobs chained from one report. On
  restart a working job is reported interrupted. The chat polls `GET /chat/jobs`
  (unreported jobs with `reply_to`) to draw its jobs and reload history when
  another chat's ends; `POST /sessions/{id}/seen` clears `unread`.
- **A tool call can become a job too.** When an external tool outruns its
  `timeout` and its `tool.json` declares `background_timeout` (`shell_exec`
  does), `ToolRegistry` hands the process to `JobRunner.adopt` instead of killing
  it, and the model gets `RUNNING` with job id and pid. No agent setting is
  needed, the schema unchanged; the turn needs a chat to report to. The job has no
  work turn: `JobRunner` waits for the process (no `MAX_RUNNING` slot) and kills
  its group past `background_timeout`, on stop or shutdown. The report is the
  caller's turn, headed `JOB DONE|FAILED|STOPPED <id> (tool '<id>')` and opened by
  the tool's step. `MAX_PER_CHAT` and `MAX_CHAIN` count these too; over a limit
  the call is killed at `timeout`. A program that a `shell_exec` command leaves in
  the background (`server &`) is not a job: the call ends with the command and the
  program goes on by itself.
- **What a sub-agent reported survives the turn**: its reply is the only record
  of what it found, and no `tool` message enters `conversation[]`. The
  caller gets it back two ways, from data already in every session file: the
  newest delegations are quoted **verbatim** in the system prompt (`## Agent
  findings`, built by `_build_findings_section` from
  `storage.sessions.delegation_history(session)`, handed by the four turn paths to
  `run`/`run_stream` next to `memory_context`), and any full text is read on
  demand with **`recall_delegation`**. The
  section is *not* gated on `memory_enabled` (session state, not long-term
  memory) and, like `## Memory`, rides the system prompt and never enters
  `conversation[]`. Ids (`d1`, `d2`, …) number from the oldest. Sub-agents receive none of this.
- **Thinking is a separate channel** (`server/app/engine/reasoning.py`): a
  reasoning model's chain-of-thought arrives in a dedicated delta field
  (`reasoning_content`, `reasoning`) or inline as ` thinking…</think>` in the
  content (Gemma 3 / MedGemma: `<unused94>…<unused95>`, special tokens reaching
  the text only with llama-server `--special -r '<end_of_turn>'`).
  `ReasoningSplitter` peels it off *while it streams* (a stateful scan across chunk boundaries). It leaves as `reasoning` SSE events and
  `ChatResponse.reasoning`, never as `token` text: the answer alone reaches
  `conversation[]` (and the next prompt), the channels, and a voice satellite's
  speaker. The chat shows it collapsed above the answer; the session stores it on
  the display message. Qwen3/DeepSeek templates **prefill** ` thinking`, so the
  model emits only the closing tag, and streamed answer text is then reclaimed
  with `clear_tokens`; an unterminated block (token cap mid-thought) stays
  reasoning. Whether a turn thinks is decided in this order:
  `ChatRequest.reasoning` (the chat's lightbulb, when touched), then
  `Agent.reasoning`, then `ModelConfig.reasoning`; `None` at every level leaves
  the template alone. `call_agent` forwards only the first
  (`AgentExecutor.reasoning_choice`): a router's setting does not reach its
  specialists, which apply theirs. "Off" is each provider's own words (its
  `apply_reasoning`): the template argument plus zero thinking budget on
  llama.cpp, `reasoning_effort: "none"` on remote APIs and Ollama (whose `/v1`
  ignores `chat_template_kwargs` without error), a `thinking` block on Anthropic.
- **Live runs**: generation is decoupled from the HTTP client
  (`server/app/engine/live.py`): close the tab, re-attach later, or stop a run.
  In-flight runs live in memory; finished turns are persisted by the session
  store. When the connection drops, the chat waits for the server (the browser's
  `online` event, retries from 1 to 15 s), reloads in place and re-attaches; a
  message with no response goes back to the queue and is not sent again if the
  server stored it (`lostConnection` in `ui/pages/chat.js`). A chat runs one turn
  at a time: a message sent while it is busy, from another window or device, gets
  a 409 and waits in that page's queue (`chatBusy`). A chat left
  mid-answer (*New chat*, resuming another) goes on in the history:
  `GET /api/sessions` marks it `running`, `SessionStore.persist_finished` marks
  it `unread` at the end, and deleting it stops the run first. The page asks
  before leaving only when something would be lost (`mayLeave`): a temporary
  chat at work, or messages still queued.

## Model providers

Each provider is one module in `server/app/engine/providers/`, and
`ModelConfig.provider` is its name. The rest of the app speaks OpenAI chat
completions end to end (messages, tools, stream chunks): a provider on that wire states only where it differs.

- `ollama`, `llamacpp`: servers you run. They get the extended sampling options
  (`top_k`, `min_p`, `repeat_penalty`, ...) and the chat template's arguments,
  and only they can become the fallback default model or an embedder.
- `openai`: any remote OpenAI-compatible API (OpenAI, OpenRouter, Groq,
  vLLM...), Bearer `api_key`, standard sampling options only. An unknown provider
  name is treated as this one.
- `anthropic`: the native Messages API (`/v1/messages`, `x-api-key`). The request
  is translated on the way out and the typed SSE events back into OpenAI-shaped
  chunks on the way in (`thinking_delta` to the reasoning channel,
  `tool_use`/`input_json_delta` to incremental `tool_calls`).
- `claude_code`: not HTTP. It runs the Claude Code CLI (`claude -p`) as a
  subprocess and uses it as a plain model, answering with the account the CLI is
  logged into. The CLI's own tools, MCP servers, settings and CLAUDE.md are
  switched off and its system prompt replaced by the agent's; the history is
  folded into one user turn, and MyAgent's tools are called in the text protocol.
  The model's `base_url` is the command or path of the executable (default
  `claude`); an optional `api_key` is passed to the CLI as a `claude setup-token`
  token or an Anthropic API key, for a server account that cannot log in
  interactively.

**Adding a provider** means adding one module there, nothing else: a `Provider`
subclass (`providers/base.py`) exposed as `PROVIDER`, found by the package
itself. The base class already behaves as an OpenAI-compatible server, so a
server on that wire needs a name, a label and a default URL, plus overrides for
what it does differently: auth headers, endpoint, accepted sampling options, how
reasoning is switched off, how its probe finds the context window. A provider on
another wire also implements `to_wire()` and `chunks()` (see `anthropic.py`); one
that is not an HTTP endpoint implements `open_stream()` (see `claude_code.py`).

The UI keeps no list of its own. The model form reads
`GET /api/models/providers` (each provider's `describe()`: label, default URL,
local or remote, the option fields it accepts, whether it can list its models)
and the model lists read `local` from each model. A provider can have UI texts in
its own words, found by name in the i18n files: `models.provider<Name>` for the
label, `models.providerHelp<Name>`, `models.contextHelp<Name>`,
`models.options<Name>Help`, `models.model<Name>Placeholder` and
`models.model<Name>Hint`, where `<Name>` is the provider name in CamelCase
(`claude_code` becomes `ClaudeCode`). Each one is optional: without it the form
shows the provider's own label and the general text for a local or a remote
server.

## Privacy: masking and temporary chats

What the user sees, and what each feature does not cover, is in
[PRIVACY.md](PRIVACY.md). How it is built:

- **One place masks.** `LLMProvider.chat_completion_stream` is the call every
  model request goes through, auto-router and memory compactor included. It asks
  `app/engine/privacy.py` once, before the HTTP/CLI split; with masking off the
  same object goes out untouched. Otherwise `app/engine/masking.py` (pure
  functions, no I/O) returns masked messages and tool enums, plus an `Unmasker`
  restoring the streamed chunks. It withholds the tail of each stream (answer,
  reasoning, tool-call arguments) that could still become a placeholder, and
  writes values into tool-call arguments as JSON string content. The trace, after
  this point, records what left. Values masked in messages and restored into the
  answer (`Unmasker.values`, not schema-only ones) go to `context.masked`, which
  the chat greys out and counts.
- **The turn's choice** is a `ContextVar` (`privacy.TurnChoice`: the chat's
  shield and the id of a temporary chat), like the operator in
  `storage/channel_sessions.py`: tool calls, sub-agents, the auto-router and
  spawned tasks inherit it; a concurrent turn does not. `privacy.from_session`
  sets it where a web-chat turn starts (chat endpoints, uploads and transcription,
  a job's report); `privacy.from_job` where a background job's own turn starts,
  from the copy in the job record. Outside them it is empty; each call follows
  its model's flag. The rule is `privacy.masks()`: `always`, then the shield if
  touched, then the model.
- **The sources are read at call time** by `privacy.recognizer()`, which
  recompiles only when one changed: stored secrets, the dictionary
  (`config/privacy.json`) and, from the connectors plugin, its optional
  `privacy_sources()`: address-book names, bot tokens and passwords, `ids` (each
  handle as written inside a session id when that differs, plus numeric handles)
  and `phones` (handles that are phone numbers). Secrets and ids are found as
  written, with no word boundary; a dictionary `PHONE` by its digits
  (`masking.phone_digits`). A password under its label (`pii_formats.passwords`)
  joins the secrets for that payload: `Masker.scan`, the first of the two passes,
  collects them.
- **The user's rules** (`rules` in `config/privacy.json`) are rows of the same
  table: `pii_formats.user_rule` compiles the pattern once per settings change and
  resolves its check against `CHECKS` (`none`, `digits`, `luhn`, `mod97`,
  `taxcode`, `vat`). The file carries data, never code. A pattern matching the
  empty string would cover every character, so it is refused when saved, as is one
  that does not compile or exceeds 500 characters; a row stops at 200 matches in
  one text. They run with `Recognizer.formats`, the *Rules and dictionary* box,
  and reach the pictures line by line.
- **A picture is covered too**, in the same place and by the same table of
  placeholders: `privacy.mask_call` reads the payload's pictures first
  (`engine/picture_privacy.py`: `data:` URI decoded, tesseract through
  `engine/ocr.py`, words cached by hash of the bytes in `cache/pictures/`), the
  same sources look for their values in what it read, and `masking.mask` gets
  `pictures={url: prepared}`: each `image_url` part is replaced by
  `prepared.render(masker.tag)`, which paints the boxes with this payload's
  Masker placeholder. A value on screen and in the text are one `[NAME_1]`, and
  the answer comes back restored. Reading is several ways at once (the grey
  picture, the same larger, two binarizations, a smoothed page read as one block,
  `--psm 6`), joined under a confidence floor. A reading with mean confidence
  under 50 is read again at the three quarter turns, and the boxes of a turned
  page map back onto the picture as it came. Two picture-only additions: a
  tolerant match against the dictionary and the address book (`difflib` over runs
  of words, the value kept is the dictionary's spelling), and a token shaped like
  an identifier (12 characters with letters and digits, 16 digits) covered whole,
  against a misread character splitting a real IBAN. A picture that cannot be read
  is not sent: the part becomes `masking.NOT_SHOWN`, and `mask_call` returns how
  many were withheld, which the turn carries as `context.pictures_withheld`.
  `privacy.load()["pictures"]` is the settings switch: off, `mask_call` reads no
  picture, and the call goes out with its text masked and its pixels untouched.
  `engine/ocr.py` also reads the screen for the Desktop channel, so `PLUGIN_API`
  is 2. The same copy can be seen without sending anything:
  `POST /api/system/privacy/file` (`privacy.file_preview`) takes a `data:` URI and
  answers the covered picture (`picture_preview`, read once with `store=False`,
  so no words are cached) or, for any other file, its text masked, through
  `readerkit.py --text` in a process of its own (`privacy._document_text`: a
  reader is code, never imported by the server). A picture is recognized by type
  or bytes (`picture_privacy.looks_like_picture`): a JPEG labelled
  `application/octet-stream` is covered, never read as a document. **Faces** are
  covered when the settings say so (`privacy.load()["faces"]`, off by default):
  `engine/face_detect.py` runs YuNet (OpenCV, `server/models/yunet.onnx`, MIT)
  through `cv2.FaceDetectorYN` on the picture as it came, and `covers()` turns
  each box into a `Cover` labelled `[PERSON]`, not a Masker placeholder. `find`
  answers None, never `[]`, when OpenCV or the model is missing ("cannot tell"),
  and `mask_call` withholds the picture, as for one that cannot be read. OpenCV
  is an optional capability in `engine/libraries.py`. The UI shows it in a
  window, from the Try box (*Try a file*) and from the button in the corner of
  every picture in a chat.
- **The detectors** (`app/engine/pii_detect.py`), the boxes ticked in
  `privacy.json` (`detectors`; `rules` is masking's own sources 0-2, which
  `privacy.recognizer` leaves empty and without formats when unticked), run
  inside `privacy.mask_call` before masking: the payload in paragraphs
  (`pieces`), each read once per detector and cached by hash, by any of the NER
  models in-process (`pii_ner.py`, onnxruntime + tokenizers; catalog `MODELS`:
  our fine-tune with a `SECRET` tag, the original, and three multilingual models
  (Tamarillo's two, bardsai's), each with its label-to-kind map, config, tokenizer
  and int8 model pinned by sha256 into its own folder of `config.PII_MODELS_DIR`,
  kept while `verified.json` matches the pin, fetched from the page's Download
  button or on tick, removed by its Delete one (`pii_ner.remove`, refused while
  ticked or downloading), and `pii_ner.unload` from its Free-memory one (instance
  dropped, files kept); the catalog's `loaded` says when one is in memory; a
  piece is read whole, in overlapping windows of the length the tokenizer
  truncated at, never truncated; a `SECRET` span is cut by `_secret_bounds`) and/or
  a local chat model (`_ask`: a `ContextVar` keeps `masks()` false,
  `LLMProvider.response_format` holds a JSON schema on local servers, and `parse`
  keeps only values really in the text). Findings enter `masking.mask` as rank 3, matched over the
  whole payload like dictionary entries, except that a single word is matched as
  written (`Recognizer(as_written=True)`); `select` lets a span holding a
  higher-ranked one of its kind, or a detector span holding a dictionary one, take
  that rank. A detector that fails or hits its guard leaves the call to the
  others: `context.mask_degraded` in the turn, `pii_detect.problem()` in
  `health.report`. First-time values become proposals in `privacy.json`
  (`privacy.suggest`), never from a temporary chat. A NER model loads at its
  first piece and, only with the Settings -> Privacy `unload_idle` switch, is
  dropped after 10 minutes unused (`pii_ner.IDLE_S`, `set_idle_unload` applies to
  what is loaded), like a Piper voice: 0.7-0.8 GB each, per instance.
- **A temporary chat** is a flag on the session. `SessionStore` holds a
  re-entrant lock around "is it still current?" and the following write;
  `persist` drops that write, `archive_current` deletes instead of archiving, and
  a new chat never takes the replaced id. `routers/sessions.py:_replace_current`
  stops the chat's run and jobs before replacing it and deletes its `tmp-<id>/`
  folders after. `storage/attachments.py` puts files under those folders while the
  choice names a temporary chat; `trace.enabled()`, `memory_note` and the
  compactor read the same choice.
  compactor read the same choice.

## Context window (probed, not typed)

The context window is a property of what the backend is *serving*, so MyAgent
asks for it rather than requiring configuration. `server/app/engine/model_probe.py`
caches and resolves; what each server is asked is in its provider module:

- **llama.cpp**: `/props` (`default_generation_settings.n_ctx`, the per-slot
  window). The probed value wins; an explicit override can only lower it. A
  **router** (`llama-server --models-preset models.ini --models-max 1`: several
  models, loaded on demand, one in memory at a time) is the same provider: each
  MyAgent model names the preset to use in its *model name* field, and the router
  swaps models as agents take turns. The probe never loads a model (a load evicts
  the one in use): an unloaded one reports the `-c` of its preset, and the
  reasoning switch is detected once it is loaded. Give one preset `alias = default` for configs that name no model.
- **Ollama**: `/api/show` (trained maximum) + `/api/ps` (window of the loaded
  instance). An explicit `context_window` is also *requested* (`num_ctx` in the
  payload). Without one, MyAgent assumes what Ollama serves by default (4096, or
  `/api/ps`; override the assumption with `MYAGENT_OLLAMA_DEFAULT_CTX`) instead of
  silently multiplying VRAM use. A *cloud* model (tag `cloud` or `*-cloud`) is the
  exception: it runs on ollama.com, uses no local VRAM and never appears in
  `/api/ps`, so its trained maximum is its window.
- **openai (remote)**: a `/v1/models` entry's `context_length` / `max_model_len`
  when the gateway declares one (OpenRouter, vLLM, LiteLLM). Precedence: explicit
  → probed → 32768 safety net. The value only bounds message truncation; nothing
  is allocated on our behalf.
- **anthropic**: `GET /v1/models/{id}` declares `max_input_tokens` (the context
  window) outright. Same precedence and truncation-only semantics as the other
  remote provider.
- **claude_code**: the CLI declares nothing, so 200k is assumed unless an explicit
  `context_window` is set; the probe only checks that the executable is installed.

Probe answers are cached per (provider, base_url, model) with a 300s TTL and
invalidated when a model config is saved or deleted.
`GET /api/models/{id}/probe` (`?refresh=1` to bypass the cache) returns the raw
probe plus the resolved window; the UI shows it in the model form and as a
`… ctx` badge in the models list.

## The default model falls back, and is never rewritten

Every bundled agent runs on the model chosen in **Settings**. When that model
is unreachable or gone, `server/app/engine/default_model.py` runs the turn on
whichever local backend *is* answering rather than failing, because otherwise a
fresh install (whose seeded default points at llama.cpp on `:8080`) could not
answer a single message even with Ollama running.

The order is deterministic: a reachable registered local model, then a model
pulled into Ollama that nobody registered yet (tool-capable first), then any
reachable llama.cpp instance. Four properties are deliberate:

- **Nothing is written.** `settings.json` keeps the user's choice, used again as soon as the model comes back.
- **A remote default is taken at its word**: never probed, never replaced. A
  gateway that doesn't serve `/v1/models` probes as unreachable, and diverting a
  turn away from it would be worse than the problem.
- **A model with an API key is never chosen automatically.** Silently moving a
  conversation onto a paid remote service is not a fallback, it's a bill.
- **It is announced**, as an SSE `notice` event stored in the session, shown
  above the answer it explains.

`GET /api/system/ready` reports the same decision (and warms its cache) for the
home page, which shows a banner only when nothing can answer.

## Automatic agent selection ("Auto")

The chat's agent selector, and a connector binding, can be set to **Auto**
instead of a specific agent. The client sends the sentinel `agent_id: "auto"`;
`server/app/engine/agent_router.py` resolves it to a real agent **before** the
executor is built, so everything downstream (executor, session recording, trace)
sees only the resolved id. One resolver, three entry points: the web chat router,
`POST /api/chat` with a `session_id`, and the connectors plugin.

- **One bare LLM call per message** (no executor, no tools, temperature 0, 25 s
  timeout): a compact agent directory (the same per-agent line the delegation
  directory uses) plus the message, answered with a single id or `unknown`. The
  parse is forgiving (ids matched inside prose, reasoning stripped) but never
  invents an id outside the candidates.
- **Candidates** are the agents `enabled` **and** `callable` (machine selection
  honors the same opt-out as delegation) plus `master`, the natural entrypoint for general
  questions even though its seed is not delegatable.
- **Follow-ups stick**: the agent that answered the previous turn is named in
  the prompt as the preferred pick for retries and continuations ("try again",
  "more detail" name no topic at all).
- **Every failure is a fallback, declared**: unknown, timeout, no reachable
  model → the chat's last-used agent (then `master`, then the first enabled
  agent), with a notice above the answer. The id `auto` is reserved: neither the
  agents API nor `manage_agents` will create an agent with it.
- **Other agents' turns are quoted, not imitated.** The stored conversation
  strips tool scaffolding, so another agent's direct answers read as assistant
  messages from an assistant that never uses tools, and a small model copies that
  (measured: 0/3 tool calls with them inline, 3/3 without). In Auto mode the
  history entries another agent answered are flagged (`ChatMessage.foreign`,
  prompt-time only), kept out of the message list and quoted verbatim in a system
  section instead. The executor hands back the
  **whole** history, flag stripped. A manual
  agent switch keeps its verbatim history: the flagging only happens on Auto.
- The UI restores Auto across reloads from a session flag (the per-turn
  `agent_id` always holds the resolved agent) and labels each answer with the
  agent that produced it.

## Tool system

Tools are an **overlay of two layers**, with no install step:

- the bundled catalog `server/tools/` (`config.DEFAULT_TOOLS_DIR`) is the
  read-only *native* layer, always visible and updated in place;
- `~/myagent/tools/` (override: `MYAGENT_TOOLS`) is the *user* layer: tools the
  user or the AI created, plus copy-on-write copies of edited native tools. It is outside the install dir.

The user layer wins each id collision. Editing a native tool calls
`registry.ensure_override()`, which copies the folder (group layout and vendored
deps included) into the user layer before writing; the bundled original is never
modified. **Reset** (`POST /api/tools/{id}/reset`) deletes that copy so the
bundled version shows again, with no import or re-download, and native tools
cannot be deleted (`DELETE` only removes user-created ones). Nothing is seeded:
`config.ensure_tools_dir()` just creates the empty user dir.

`GET /api/tools` annotates every folder tool with `origin` (`native` | `custom`),
`has_override` (a user copy shadows a bundled tool) and `modified` (that copy
differs; a byte-identical leftover copy is not a modification). For native tools
the *bundled* layout owns the `category`, so a legacy flat copy of a grouped tool
keeps its group and stays covered by a `<group>/*` grant. `language` comes from
the `run` shebang (through a shell launcher to the script it execs) and is
`Python` for internal tools; like `category` it is derived, never read from
tool.json.

The UI groups the list by what can be done: your own tools (edit, delete),
built-in ones (edit → local copy, reset) and system (internal) tools, reference
material in a collapsed section.

Each tool is a folder with two files:

- `tool.json` - metadata (name, description, parameters as OpenAI JSON Schema,
  timeout, max_output, enabled)
- `run` - executable script in any language (`chmod +x`); arguments as JSON on
  stdin, result to stdout

**Groups (categories)**: a subfolder of the tools dir *without* its own
`tool.json` is a group, its subfolders scanned as ordinary tools one level deep
(e.g. the bundled `file_management/` holds `file_read`, `file_write`,
`file_edit`, `list_dir`, `file_search`, `file_append`, `make_dir`, `file_move`,
`show_file`, `write_pdf`; `library/` holds `local_search` and `local_read`;
`images/` holds `generate_image`, `edit_image` and `remove_background`; `web/`
holds `web_search`, `browse_web`, `web_research` and `browser`;
`self_management/` holds `manage_agents`, `manage_tools`, `manage_code`,
`manage_addons` and `manage_mcp`). The group name becomes the tools' `category`;
ids stay global (the leaf folder name). An agent's `tools` list can grant a whole group with
`<group>/*` (e.g. `file_management/*`), the folder analogue of `mcp:<server>/*`,
expanded per turn by the registry. The UI
shows a group as one block: a master checkbox for the wildcard, or per-tool
checkboxes.

`self_management/` is granted per tool and **never** by wildcard: the wildcard
re-expands against the folder every turn, so a member added later would silently
widen an agent's power over MyAgent. The agent form enforces it by moving the
group out of the picker into its own box (`BOXED` in `ui/lib/agent-form.js`),
which only emits explicit ids.

An optional `group.json` (`{name, description}`) gives a group the one line the
lazy-activation catalogue shows; see `docs/TOOLS.md`.

Internal tools (`"internal": true`) are async Python handlers registered via
`registry.register_internal()`: `call_agent`, `recall_delegation` (the other half
of delegation: what an agent reported earlier), the memory tools
(`memory_search`/`memory_read`/`memory_note`), `notify_user`, `manage_tasks` (the
agent lists, schedules, edits and cancels its OWN tasks) and `autonomy_control`
(it switches its self-check on and off and reports whether it runs tasks on its
own).

**`recall_conversation`** (`server/app/tools/conversation_tools.py`, in the
`memory` category, not gated on `memory_enabled`) reads earlier conversations in
two steps: a list, optionally filtered by `query`/`channel`, then the messages of
one `id`. Only what the two sides said comes back, no tool rows, as quoted data.
Two rules:

- **The server decides who reads what.** A channel turn reads the chats of the
  address-book contact it answers, on every channel, any agent, archived ones
  included (`Connectors.person_sessions`); a chat matching no contact (a group, a
  stranger on an open bot) reads only itself. The web chat (holding the API key,
  seeing every session) reads everything; any other turn (a scheduled wake) reads
  nothing. Autonomous sessions are logs, never listed. The chat being answered is
  not listed either (already in context, and listed it took the first slot) but is
  readable by `id`, to page back.
- **Result size is a share of the room left** (`ROOM_SHARE`, 25 % of
  `AgentExecutor.free_room`): a page on a small window, a whole chat on a large
  one, the cut declared, `start=` to page.
- **A query ranks and trims.** Chats holding every word first, then the
  `PARTIAL_OTHERS` (3) with most words (a list written "for tomorrow" asked for
  "today"), then the `RECENT_OTHERS` (2) newest of the rest, for a chat named by
  words it never used; a large window no longer lists every chat. Each entry is
  its title, never the matching message. The rest is declared, with the
  call that lists it. One chat is shown in full, room permitting: best match, else
  newest.

**Hot reload**: the registry re-scans the folder with mtime caching on every
access; adding or editing a tool needs no restart.

**Resources (files delivered to the chat)**: a tool that wants the user to SEE a
file (image, generated HTML, any binary) writes it under the workspace and prints
a one-line marker on stdout:
`[[resource:<workspace-relative-path>|<mime>|<title>]]` (single definition:
`server/app/tools/resources.py`, MCP's `resource_link` applied to folder tools).
Output truncation preserves marker lines; the executor extracts them right after
`execute()`: the model sees a one-line "shown to the user: <path>" note (bytes
never enter the conversation), while the UI receives `{path, mime, title, size}`
on the trace step, which rides the existing pipeline (SSE `tool_result`, the
`done` trace, the persisted tool message). `GET /api/files/{path}` serves the
bytes (read-only, traversal-guarded, `Content-Security-Policy: sandbox` so
generated HTML runs in an opaque origin). The chat renders a resource strip per
message: images inline, HTML as a live sandboxed preview (collapsible iframe fed
by an authenticated fetch, `ui/viewer.html` for a full tab; the API key never
enters a URL either way), the rest as download cards. The model may embed a
delivered image with `![alt](_resources/<name>)`, the only image syntax the
Markdown renderer accepts. Connectors deliver resources through their transport:
`CoreClient.chat` returns them next to the reply, `BaseConnector` re-checks
workspace containment and calls the per-channel `send_file`; Telegram sends
photos/documents, a voice satellite keeps "not supported" and the files stay
visible in the channel session from the web UI. Files under
`workspace/_resources/` are never auto-pruned (sessions reference them
indefinitely), unlike `_attachments/`, swept after 24h; MCP image/blob content
lands there too and shows the same way. Bundled `show_file` (`file_management/`)
flags an existing file (one outside the workspace is first copied into
`_resources/`), `write_pdf` renders Markdown to PDF and flags it, and
`library/local_read` delivers a ZIM article's images through the same channel. See
[TOOLS.md](TOOLS.md), "Returning files to the user".

**Views (a picture of the current state)**: a third keyword,
`[[view:<path>|<mime>|<slot>]]`, for a frame showing what something looks like
NOW (a desktop's screen, a satellite's screenshot), not a result. It lands in the
same `resources` list with the slot (`{"view": slot}`), so every consumer keeps
working; the next frame of the same slot supersedes it. `collapse_views()`
(called once from `AgentExecutor._build_trace`) keeps only the newest frame per
slot for the `done` trace and the session file, dropping older ones from disk
(moved to `_resources/views/` while debug is on, swept after two days). A device
tool declares `"view": true` in its `tool.json`; `take_photo` does not: a photo
taken on request is a result. See [TOOLS.md](TOOLS.md), "Declaring a view".

**Sources (documents read to answer)**: a second marker of the same shape,
`[[source:<path or URL>|<mime>|<title>]]`, parsed by the same regex in
`resources.py`. `extract()` returns it in a third list riding the step as
`sources` next to `resources` (SSE summary, trace, stored tool message), and
replaces it with nothing in the model-facing text: tools and UI build the list. A separate key keeps it
out of every consumer that sends files (connectors, `call_agent`'s note,
`notify_user`) without a filter. `collectDelivered` in `ui/lib/chat-turn.js` walks
the steps (sub-agent traces included), keeps one entry per document and moves the images of the step that
read a source under it; the chat draws them under the reply as "Sources
consulted". `local_read` declares every document it reads, linking the same file
`export=true` writes.

**Native agent catalog**: agents follow an older model: the bundled
`server/config/agents/` seeds `~/myagent/config/agents/` on first run, and
`GET /api/agents/native` / `POST /api/agents/native/{id}/import` list, import or
reset individual native agents, flagging local modifications. Tools need no such
endpoints, since the overlay makes every native tool present. The Agents page
hides the difference: the catalog is merged into one card grid, where a deleted
agent stays as a dimmed card with an Import button and an edited one carries a
*modified* badge and a reset button, the two states the Tools page draws.

A native agent's name and description are English in its file. The UI shows them in its own language
while they are the shipped text: `I18n.native()` (`ui/js/i18n.js`) looks the text
up in a dictionary keyed by the English original, at the end of each language's
file in `ui/js/i18n/`. An edited text has no entry and shows as written. When a
shipped text changes, add an entry for the new one and keep the old: every install
keeps the copy it was seeded with.

See [TOOLS.md](TOOLS.md) for the full contract and a worked example.

## MCP servers (second tool source)

External [MCP](https://modelcontextprotocol.io) servers are a second source of
tools alongside the folders. One JSON file per server under
`~/myagent/config/mcp/`; the UI lives in the Tools area at `#/tools/mcp`.

- **Transports**: `stdio` (the server is a child process, spoken to in
  newline-delimited JSON-RPC) and Streamable HTTP (`url`, optional bearer / extra
  headers). Protocol surface: `initialize`, `tools/list` (paginated), `tools/call`,
  `ping`, plus `notifications/cancelled` on timeout and `tools/list_changed` to
  invalidate the cache (on HTTP it only arrives if a server interleaves it into a
  reply, since there is no background listen stream, so the TTL and the Refresh
  button are the real mechanism). Legacy HTTP+SSE transport, and
  resources/prompts/sampling, are out of scope.
- **No new dependencies**: the client is `server/app/mcp/client.py` (asyncio
  subprocesses + the httpx already in use), the only module that knows the wire
  format, behind five methods (`connect`, `list_tools`, `call_tool`, `ping`,
  `aclose`).
- **Authorization (OAuth 2.1)**: `server/app/mcp/oauth.py` is the only module
  that knows the authorization wire format: protected-resource and
  authorization-server discovery (RFC 9728 / 8414, skipped when a preset
  carries the endpoints), dynamic client registration where offered, PKCE
  (S256) plus `state` and the RFC 8707 `resource` parameter, token refresh and
  revocation. Tokens live in `~/myagent/config/mcp/tokens/<id>.json` and not in
  the server's own config: the manager reconnects when a config changes, so a
  token there would force a reconnect on every refresh. A 401 with a token in
  hand refreshes once and replays; a 401 that survives makes the server's state
  `auth`, which the UI shows as "needs authorization" and the model hears as a
  request to ask the user. The browser round trip is a redirect to
  `/api/mcp/oauth/callback`, exempt from the API key because it is a browser
  navigation, and protected by the one-shot `state` the server keeps in memory.
- **Presets**: `server/mcp-presets/<id>/preset.json` plus an icon, read in
  place like the bundled tools, skills and readers (`app/mcp/presets.py`). A
  preset is data only: the address or command, the OAuth endpoints and scopes,
  and the steps to activate the server at the provider. The catalogue never
  touches the network.
- **Tool names**: a remote tool becomes `mcp_<server_id>_<name>`, sanitized to
  `^[a-zA-Z0-9_-]{1,64}$` (remote OpenAI-compatible gateways reject dots), with a
  short digest appended when the name had to be rewritten or truncated. The *tool*
  half is never recovered by parsing, since that mapping lives in the tool
  metadata and a server id may contain underscores; only the server segment is
  read off the fixed prefix, to route a connect. An agent can hold
  `mcp:<server_id>/*`, meaning every tool the server exposes.
- **Lazy and isolated**: `ToolRegistry.ensure_mcp()` (called once per turn)
  connects only the servers the current agent references. The wait is capped by
  `connect_timeout` while the connect continues in the background
  (`asyncio.shield`), so a cold `npx -y` costs one degraded turn instead of
  blocking it. A server that is down contributes no tools and never breaks a
  turn; failures reach the model in-band as `ERROR: ...`, like any tool error. A
  failed refresh keeps the previous list.
- **Definitions**: discovery results are cached in memory with a TTL and mirrored
  to `~/myagent/config/mcp/cache/`, so the agent tool picker keeps showing a
  server's tools (marked unavailable) while it is offline instead of dropping them
  from every agent. Input schemas are flattened to a plain object schema
  (`$ref`/`anyOf`/union types resolved), because llama.cpp grammars and strict
  gateways reject the full JSON Schema surface; descriptions are truncated as
  third-party text that lands in the prompt.
- **Results**: content blocks are flattened to text; images, audio and blob
  resources go into `~/myagent/workspace/_attachments/` and are referenced by a
  note, never inlined as base64. A text block that is JSON of a listing (a list
  of records, or a `{"items": [...], "nextPageToken": ...}` wrapper) is shown as
  `key: value` records instead, nested records included with indentation:
  2882 -> 2178 tokens on a 20-record payload, 3117 -> 2107 on one whose records
  carry headers, body and parts. It is used only when it is shorter; a
  standalone nested document is merely compacted (still valid JSON, so a
  payload the model has to pass on survives); text that is not JSON is
  untouched. How much of a result may reach the model is not a constant: the
  turn hands each call the same share of its free room the file tools read from
  `MYAGENT_RESULT_CHARS` (`result_budget` in `app/mcp/manager.py`), and a
  server's own *Maximum output* caps it when it is set.
- **Teardown**: stdio servers are child processes, so `server/main.py` has a
  FastAPI `lifespan` whose shutdown closes every connection (bounded by
  `MYAGENT_MCP_SHUTDOWN_TIMEOUT`, default 10s).

Endpoints: `GET/POST /api/mcp`, `GET/PUT/DELETE /api/mcp/{id}`,
`POST /api/mcp/{id}/refresh`, `POST /api/mcp/test` (probes an unsaved draft and
returns `{"ok": false, "error": ...}` with HTTP 200 on failure),
`POST /api/mcp/import` (a Claude Desktop / VS Code `mcpServers` blob),
`GET /api/mcp/status`, `GET /api/mcp/presets` and
`GET /api/mcp/presets/{id}/icon`, `POST /api/mcp/{id}/auth/start`,
`GET /api/mcp/oauth/callback`, `GET`/`DELETE /api/mcp/{id}/auth`. The tool
catalogue reaches the UI through the unified `GET /api/tools` (each MCP entry
marked `source: "mcp"`). Secrets (`bearer`, `oauth.client_secret`, `env` and
`headers` values, and the OAuth tokens from `GET …/auth`) are returned as they
are, like every secret of the app (see SECURITY.md, *Where the secrets are*). Configuring a stdio server means running a
local command, the same capability `POST /api/tools` grants by writing an
executable `run` script.

## Device tools (third tool source)

Tools a device declares and runs: the screen, the position, the camera of
whoever is chatting, and what a satellite offers. Unlike the registry and MCP,
the chat page's tools belong to **one turn**: the definitions arrive with the
message and are valid for that request only. A connectors device's are
offered to every turn of the agents its channel serves: a satellite serves
those with the flag, a Device channel those in `Binding.agents`. The
user-facing side and the wire contract are in
[TOOLS.md](TOOLS.md#tools-that-run-on-the-users-device).

- `server/app/engine/device_tools.py` holds both halves. `DeviceTools` is the
  device of a turn: the cleaned definitions and `call()`, which never raises.
  `DeviceCalls` is how a call reaches a browser: a `device_call` event on the
  turn's `LiveRun`, a future resolved by `POST /api/chat/device-result/{id}`.
- Whoever starts the turn sets `executor.device`. Today only
  `POST /api/chat/stream` does. A wake or a channel turn leaves it `None`.
- The always-reachable devices come from `remote_devices(state, agent)`,
  which asks the connectors plugin (`Connectors.devices(agent)`, then each
  running connector's `device(agent)`). `DeviceConnector` in
  `channels/remote_device.py`, the Device channel and the base of the
  satellite's, decides first whether it serves the agent (`serves()`); then it lists the device's tools
  with `GET /tools`, cached for a minute, and carries a call as `POST /tool`.
  The Desktop channel (`channels/desktop/`: one tool with an `action`
  argument, points in pixels of a 1000 x 1000 picture or a `target` text that
  tesseract finds on the screen) is the same connector with VNC as the
  transport: it replaces `_offered_tools()`, `_run_tool()` and `verify()`,
  and its VNC client is `channels/rfb.py`.
- `AgentExecutor._device_defs()` adds the definitions after the agent's own:
  the turn's device first, when `Agent.device_tools` is on, then the remote
  ones. It drops a tool that `returns` an image when the model has no vision,
  and one declared `attended` when the turn is `unattended` (a wake, and the
  sub-agents and jobs it starts). They are never
  behind the lazy-tools gate. `_launch` sends a call to the device
  that declared it instead of the registry.
- `DeviceDeclaration.replaces` names server tools the turn's device stands in
  for: `_turn_tool_defs` drops them from the agent's definitions (visibility
  only, like the lazy gate). The chat's `browser` group, the tools of the
  browser extension (`browser-extension/`, lent to the chat through a
  `MessagePort` when it runs in the extension's side panel), sets aside
  `browser` and `browse_web`.
- `call_agent` hands the device to the called agent, whose own flag decides.
- A picture comes back through the resource channel, so the user sees it, and
  reaches the model in a turn-control user message that is flattened to
  `[image]` after one round and never stored.

## Tools switched on for a chat

`ChatRequest.tools` lists registry tools the user switched on for the web
chat. It travels with every message, like `model_override`, and is kept on
the current session as `tools_on` for the UI. The chat router copies it to
`executor.chat_tools`. A channel session ignores it, and the executor drops
it when `external` is set.

- A tool the agent holds behind the lazy-tools gate is visible from the first
  round: it joins `_lazy_tools`, the same set the device tools use.
- A tool the agent lacks is **lent** if `lendable()` in `engine/turn/permissions.py` allows it
  (not the gate, not a `restore_point` tool). Its definition joins the
  turn's, so `_may_call` lets it run, and `_granted_tools()` counts it, so a
  skill that needs it is offered and is not refused.
- `call_agent`, jobs and wakes build their own executor, so nothing lent
  goes past the chat's agent.
- `agent_router.invocation_agent` counts the lent tools for the chat's own
  agent: a skill whose missing tool was lent keeps the chat where it is.

The chat's **+** (`ui/components/inject-menu.js`) reads
`GET /api/chat/inject?agent_id=`: the skills the user may start and the tools
they may switch on, each with what picking it does. The answer comes from the
same rules the turn applies (`invocation_agent`, `lendable`), so the menu
never offers what the turn refuses. A picked skill is sent as the text
`/id arguments`: the request has no field for it, and the server recognises
it as if typed. The menu is made for a phone: a first page with the file, the
device's tools and one row each for skills and tools, which open their own
page (the tools by category past `FLAT_TOOLS`), and one search over all
three. The task form asks the same endpoint with `lend=false`: a task lends
nothing, so a tool its agent lacks moves the skill to an agent that has it,
or makes it missing.

## Long-term memory (per-agent)

Opt-in, off by default: an agent with `memory_enabled: true` remembers across
chats. The store is plain Markdown, readable and hand-editable:

- **Store** (`server/app/storage/memory.py`): one directory per agent under
  `~/myagent/memory/<agent_id>/`, with a `memory.md` injected whole into the
  prompt (the `## Memory` section) plus flat `chunks/<YYMMDDHHMMSS>.md` files, one
  per archived item. `memory.md` is split by load-bearing markers: `## Profile` is
  user prose (a durable profile, edited by hand, never touched); `## Topics` holds
  one line per subject (cap 25), replaced by a new fact on the same subject.
  `## Notes` and `## Recent` are the pre-topics indexes: files written then still
  hold them, nothing writes them any more. Explicit "remember this" facts come
  first in `memory_search` results. A topic pushed out by the cap leaves
  `memory.md` only; its chunk files stay on disk and searchable. A chunk is
  frontmatter + body, the body ONLY the summary (or the full note text): complete
  transcripts live in the sessions store, the single ground truth, and memory
  never duplicates them. Storage only, no LLM calls; per-agent `asyncio.Lock` held
  for file I/O only; atomic writes.
- **Compactor** (`server/app/engine/memory_compactor.py`): fires in the background
  after a persisted turn. When the session's cleaned conversation exceeds
  `agent.memory_threshold` (estimated tokens, default 4000), the oldest turns are
  summarized with the agent's own model (no lock held; an LLM call takes 10-60s
  locally), written as a chunk, filed under a topic in `memory.md`, and spliced out
  of `conversation[]`. The summary also goes into
  `session["memory"] = {archived_user_turns, context[]}`, never into
  `conversation[]`. A `memory_note` lands straight in `## Topics` with no LLM. Every chunk records its `topic` in the
  frontmatter. A `memory_search` with no keyword match still lists the most recent
  entries (vague queries like "what do you remember?" would read as an empty
  memory); a chunk must hold at least half of the query's words, and a number adds
  to the score but matches nothing alone, unless the query is only numbers (every
  chunk holds dates); `memory_read` on a conversation chunk names the session with
  the full transcript. The prompt carries only the titles of the `## Topics`
  entries, on one line (`## Memory topics: memory_read (a | b | ...)`);
  `memory_read` with a title returns that topic's text. A compaction still running
  when the NEXT turn starts is **cancelled** (`cancel_compaction(session_id)`,
  called by all four turn paths): its result would be discarded anyway (phase C
  aborts on `live.is_active`), and on a single-slot local server that generation
  competes with the answer the user waits for. Cancelling is safe because the
  pipeline is crash-safe: the next compaction reuses any chunk already written,
  matched by content hash.

Crash safety: chunk file → topic line in `memory.md` → session splice, in that
order, with a content-hash dedup making the retry idempotent (`add_topic` is a
no-op on the same text). Nothing leaves a conversation before it is durable in
memory, and a chunk whose line was never written is still found by
`memory_search`, which scans the files. A failed or garbage summary aborts the
whole pass.

Memory holds only what was compacted, and a short chat never is. So after its
results `memory_search` adds one line: how many earlier chats in
`recall_conversation`'s scope mention the query, and the call that reads them. The
chat being answered is not counted.

**Forgetting a subject** (`server/app/engine/memory_forget.py`, the Recollections
tab, `#/agents/memory/<id>`). A subject is more than its line: chunks keep every
superseded version, sessions keep the summaries and the talk, the run log and
tasks may name it, and a session still holding it in `conversation[]` hands it
back to the compactor next turn. Forgetting is two POST calls (the subject's name
must not end in the access log):
`POST /api/agents/{id}/memory/forget/preview` returns everything that holds the
subject and writes nothing, `POST /api/agents/{id}/memory/forget` removes what the
user picked. What is tied to the subject by construction (a chunk's `topic`, a
session summary filed under it) comes back ticked; what only names the searched
words is proposed with an excerpt. A transcript is never edited word by word: a
session is left, deleted, or cleared of what the model reads (`conversation[]` and
the summaries; the transcript stays). A session with a turn in progress is skipped
and reported. Only the UI and the API forget, never the model. Debug logs and
files an agent wrote are out of reach.

Access: memory is strictly per-agent (`call_agent` transfers none), and
`memory_enabled: false` (the default) is a hard exclusion: the three internal
tools `memory_search` / `memory_read` / `memory_note` refuse even when attached.
With the flag on but no tools attached, the agent gets "passive" memory (it
remembers but cannot explore or annotate).

## Autonomous (live) agents

An agent is **live** when enabled and holding at least one enabled task
(``TaskStore.is_live``), computed and never stored: there is no switch. Disabling a task stops it, disabling the agent
stops all, a restart changes nothing because tasks are files. The optional
``autonomous`` block only customizes the safety rails (rate limit, error
tolerance, wake timeout, notify target).

Its **task list** says WHEN it acts and to do what; a routine is a task with a cron expression. An install with the old
``live`` key is migrated at start (``migrate_live_switch``): tasks of an agent
that was off are disabled.

**Autonomous** is a task of its own kind, the self-check
(``Task.kind == "introspection"``, at most one per agent), created hourly by the
switch (``TaskStore.set_introspection``, ``PUT
/api/autonomy/{id}/introspection``, ``autonomy_control`` start/stop) and only
enabled or disabled after that. Its prompt is usually empty, meaning
``prompts.INTROSPECTION``, read at every wake and never copied into the task. Its
wake frame (``build_wake_prompt`` with ``state``) is the prompt, then
``introspection_state`` (clock, the install's problems from ``engine/health.py``
when any, the agent's other enabled tasks with failing and undelivered first, its
running background jobs), and none of the "carry the task out now" lines, because
NOOP is its normal answer. ``due`` sorts it after tasks due with it, it is never
the "Next scheduled" line, and a non-manual self-check answering NOOP is not
added to the run log. Problems are empty on a healthy install and cost no tokens
there: the default model as ``resolve_default`` decides it, tools failing three
times in a row (counted in ``ToolRegistry.execute``, which every run passes
through; kept in memory, cleared by a success) and a code rollback newer than the
task's ``last_run``. ``GET /api/system/problems`` serves the first two to
*Settings → Diagnostics*.

- **Tasks** (`server/app/models.py` ``Task``, `server/app/storage/tasks.py`): one
  JSON per task in ``~/myagent/config/tasks/<id>.json``, with ``agent_id``, a
  ``prompt`` (phrased as an order) and a schedule, either a 5-field ``cron`` or a
  one-off ``at`` (neither = due immediately, how an external poke queues work).
  UI, API or the agent's ``manage_tasks`` list, edit, disable and cancel them.
  ``next_at`` is the ONLY field the scheduler reads; ``TaskStore`` alone computes
  it, on save and after each run.
- **Cron** (`server/app/engine/cron.py`): ~35 stdlib lines for ``*``, ``n``,
  ``a-b``, ``a,b,c`` and ``/step`` on any of them; ``next_after`` iterates by day
  (not minute), so cost is bounded by skipped days. Two deviations from POSIX:
  day-of-month and day-of-week are ANDed, not ORed; no names or ``@daily``
  macros. No dependency added.
- **Scheduler** (`server/app/engine/autonomy.py`, in the FastAPI lifespan): one
  supervisor loop (5s resolution) re-reads the agent store every scan (a switch
  takes effect in seconds, no restart) and spawns one wake per agent with work
  due. A wake runs ONE task; tasks due together run one after the other, soonest
  first, each with its own turn, outcome and reply. One wake per agent at a time. A wake whose agent folder is
  unreachable fails before the model starts (``FolderConfig.missing``).
  Rescheduling only after success (``TaskStore.advance``); a failed task stays due
  and is retried after its own wait (``Task.errors``, ``Task.retry_at``), holding
  no other task back. Runtime state (last wake and outcome, history) persists in
  ``~/myagent/autonomy/<id>/state.json``: no wake storm on restart.
- **Wake turn**: a normal executor turn in the session ``autonomous_<agent_id>``
  (source ``autonomous``, visible in the UI), through the LiveRunManager and on
  the same lock as connector chats. The wake prompt lists due tasks as orders
  plus one line naming what comes next. A
  reply of exactly ``NOOP`` with zero tool calls skips persistence (a 20-minute
  routine must not grow the session); any tool call is recorded. Agents with
  ``memory_enabled`` get memory.md injected and compact as usual; the others have
  the saved conversation capped.
- **Reaching the user**: ``notify_user`` hands the text to a running connector
  through ``app.state.connectors`` (the connectors plugin). Recipients are
  addressed BY NAME from the address book (``to``); the configured binding/chat
  is the fallback when no name is given, in that order. Best-effort, with a clear error without the plugin.
  A wake's reply text is only logged. A notification may carry ``subject`` and
  ``attachments``: the core resolves the paths (workspace or agent folder,
  containment re-checked, 5 files of 15 MB at most) and reads the bytes, or
  downloads an http(s) URL (public addresses only, every redirect re-checked; a
  web page is refused with "link it instead"). A text promising an attachment
  ("in allegato", "please find attached") with none is refused before sending.
  The connector's ``notify(chat_id, text, subject, files)`` renders them (base
  class: subject in the first line, each file through ``send_file``; mail
  overrides with a Subject header and MIME attachments). Files a transport cannot
  carry come back by name and are reported to the agent, never silently dropped.
  Without the hook (older plugin) the core falls back to ``send`` with the subject
  folded in.
- **Scheduling for OTHER agents** (opt-in, ``Agent.schedule_others``, default
  off): the executor injects an optional ``agent_id`` into ``manage_tasks`` and
  ``autonomy_control``, pinned by an ``enum`` to the agents this one may act on
  (``_with_scheduling_targets`` / ``agent_can_schedule``: enabled, ``callable``,
  not itself). Injected rather than declared in ``tool.json``: without the grant
  the schema must not mention it (a documented parameter reads as an invitation),
  and the handlers refuse it against the same list. Omitted (or "self") means the
  caller, the whole behaviour when the flag is off. Every message naming a target
  says so ("Task t-3 created for agent 'sysadmin'"):
- **Safety rails**: per-hour rate limit (rolling count of wakes, one per run); a
  growing retry delay after a failure (1 min doubling to 30 min, kept as
  ``retry_at``) that never gives up, because disabling the task or the agent is
  the user's decision. ``max_consecutive_errors`` decides when the SERVICE tells
  the user, through the agent's notify target, and again on recovery: an agent
  whose wakes fail cannot report it, having no turn. Plus the ``wake_timeout_s``
  wall and per-turn ``max_iterations`` / ``max_tool_calls``. A failed wake records
  the outcome WITHOUT advancing ``next_at``: it stays due and is retried, and the
  Tasks page shows the error instead of the last success.

Endpoints: `GET /api/autonomy/status`, `POST /api/autonomy/{id}/wake` (manual trigger), `POST /api/autonomy/{id}/stop`,
`POST /api/autonomy/{id}/resume`. Tasks are a resource of their own:
`GET|POST /api/tasks`, `GET|PUT|DELETE /api/tasks/{id}`,
`POST /api/tasks/{id}/run` (due now), `GET /api/tasks/{id}/runs` (from the run
log ``<autonomy>/<id>/runs.json``, last ``RUN_LOG_MAX`` = 50 wakes) and
`GET /api/tasks/preview?cron=` (next occurrences, so the form never reimplements
cron in JS). Task reads carry ``running_since`` while a wake runs them, never
stored. `DELETE /api/agents/{id}` removes the agent's autonomy state, run log and
tasks (long-term memory is deliberately kept).

An avatar is a file, not a field: `PUT /api/agents/{id}/avatar` takes a data URI
(PNG, JPEG, WebP or GIF, sniffed by magic bytes, 1 MB at most; the UI sends a
256 px square), `DELETE` removes it, `GET` serves it, and every agent read
carries a read-only `avatar` (the file's mtime, "" when none), used by the UI as
"has a picture" and as the image URL's cache key. Nothing in the agent's JSON
points at it, so a cloned or exported agent cannot inherit another's picture; the
files live in `<avatars>/<id>.<ext>` (`MYAGENT_AVATARS`, default
`$MYAGENT_HOME/avatars`) and go away with the agent. Native agents ship a picture
in `server/avatars/` (PNG, with the SVG it is rendered from), read under the
user's folder like the tools' two layers: an upload replaces it, `DELETE` brings
it back; nothing is copied.

An agent travels as one file: `GET /api/agents/{id}/export` returns a .tar.gz
with the agent, its tasks (definitions only), the user-layer tools it uses and
their settings without secrets; `POST /api/agents/import` (raw body,
``?overwrite=true`` to replace) installs it with tasks disabled and reports what
is still missing (model, MCP tools, secrets). Layout and safety rules:
`server/app/agent_package.py`.

`notify_user` sends and appends the text to the target chat's own conversation
(subject as first line, the names of files that arrived at the end), so an
unsolicited message joins the history the agent replays next turn and "repeat
that" does not repeat the turn before. The session key is asked of the connector
(`session_id_for`), derived from the binding's `session_prefix`, so nothing else
can compute it. A wake receives no chat history by default; continuity comes from
long-term memory. A task can ask for its own previous runs (`Task.history_runs`):
`autonomy.task_history` finds them by the `task_ids` each wake writes on its user
entry, quoting request and reply only, within a quarter of the context.

`Connectors._prefer` picks the bot when several could send: first those bound to
the calling agent, then the one whose conversation with the recipient moved last.
`notify_user`'s `channel` takes a kind of channel ("Telegram") or a single bot, by
id or name; only when nothing tells the bots apart is the call refused, and the
error lists what `channel` accepts. There is no per-agent default bot.

`notify_user`'s `to` is a list (a comma-separated string splits the same way).
Each name keeps the bot it resolved to, so one call can reach one person on
Telegram and another by mail. A name that does not resolve sends nothing; the
configured `notify_to` delivers what resolves and names the rest. Several
recipients on a bot with `notify_group` (mail) get ONE message: every address in
`To:`, unthreaded. Inside the turn answering one of them it joins that reply and
the others go in `Cc:`; elsewhere it is one send each. Each recipient's history
records the message with `[also to: …]`. A reply-all that comes back is answered
to its sender only, since a session is one person.

A notification is appended to the conversation of the bot it left from, signed
with the sending agent. The reply is answered by the bot's own agent: when that
is a different one, `mark_guest_notifications` has the executor quote the message
as said by another assistant, and the chat labels it "via <agent>".

Inbound provenance is the reverse path: the transport hands `process_message` the
sender's id / @username / display name, `CoreClient.chat` resolves them against
the address book (`Connectors.sender_display`, mirror of `resolve_recipients`)
and the turn prefixes the MODEL-visible message with `[Alessandro via Telegram]`
(`ChatRequest.sender`, `run_channel_turn`). Per message, not per session (in a
group the sender changes every turn), and only on the model's copy: the stored
display message stays what the person typed. The wrapper has no English words, which flipped whole replies to English.

`GET /api/connectors/reach?agent_id=` (served by the plugin) lets the agent form
show, per contact, the bot a notification would leave from and who answers;
`GET /api/connectors/devices?agent_id=` lists the Device channels that give the
agent their tools, under the device switch, since that grant is made in the
channel; `GET /api/connectors/contacts` fills the suggestions for
`autonomous.notify_to`, which stores a person's NAME (the same string
`notify_user`'s `to` takes, resolved by the same code, so a default target is
checkable and survives that person's chat id changing). A raw id still works (a
group's is negative and no address book holds it). None of these routes carries a
credential. Without the plugin they do not exist, the fetches fail and the form
falls back to a text input, the right control there since the id must still be
typeable.

**The `satellite` channel** is a voice device (PC/Raspberry) running the
standalone client in the repo's `satellite/` folder, installed by its own
`install.sh` on the device, not inside myagent. The transport is inverted: the
device calls us. Speech (or text) arrives on
`POST /api/connectors/inbound/{binding_id}`, audio is transcribed server-side by
the same Whisper path Telegram voice notes use, and the reply travels back **in
the same HTTP response**; the device's
`/say` endpoint stays for unsolicited messages, what `notify_user` delivers, and
`/health` answers the UI's test button. One shared key works both ways: the
binding's token. That inbound route authenticates itself: the plugin registers
its prefix in `app.state.self_authenticated_prefixes` and the global
MYAGENT_API_KEY middleware steps aside, a handoff and never an exemption, since
the route enforces the per-binding key with a constant-time compare and an
unknown id answers exactly like a bad key. A satellite has one conversation (chat
id ≡ binding id), and an address-book contact whose `satellite` handle is the
binding id lets agents notify it by name, in the same session as spoken turns.

**A device can be configured back.** A voice device holds settings only it can know are wrong: language, voice, the silence threshold against that room's noise floor. A channel whose manifest declares
`"device": {"config": true, "voices": true}` gets three generic routes:
`GET|PUT /api/connectors/bindings/{id}/device` reads and writes those settings,
`POST .../device/voices` asks the device to download a Piper voice. No channel
type is named in the routes (a channel either offers the connector methods or the
route answers 501), and the UI renders **whatever the device answered**, so a
device that grows a knob grows a control and one without a microphone shows no
thresholds. Three properties hold this together:

- **The device's own file stays the source of truth.** `PUT /device` writes that
  same `config.json`, still hand-editable; a device whose server is unreachable
  keeps running on what it reads there. The remote form is a second door, not a
  replacement.
- **Tuning is remote, identity is local.** The device enforces its own writable
  list: name, language, voice, timeouts, audio thresholds. The shared key,
  `binding_id`, `myagent_url` and the listen host/port are pairing, set once by
  the device's installer; a remote call able to repoint a device at another
  server, or move the port it is reached on, would cut the only wire it could be
  fixed over.
- **The language is sent per request, not stored twice.** The device puts its
  `language` in each inbound payload and the plugin passes it to
  `CoreClient.transcribe` → `app.speech` → the Audio reader → Whisper. Mirroring it onto the binding
  would create a second copy free to disagree with the one the microphone uses.

**The device serves its own page**, at `http://<device>:8899/`
(`satellite/ui.html`, one dependency-free file: a CDN stylesheet would break it
exactly where the device has no internet). It holds a text box that types to the
agent, a Listen button that opens the device's microphone, and the same settings
the MyAgent form writes.  Terminal Enter, the page's
button and its text box converge on one `run_turn()`, so a typed turn and a
spoken one cannot drift. Capture is serialized by a lock, and a second attempt is
told "already listening" rather than queued behind a recording whose speaker has
finished. The page is public (it is markup) while every action carries the shared
key: baking the key in would hand out the credential that also opens myagent's
inbound route. The reply is shown formatted (`reply_html` in the `/ask` and
`/listen` answer): the device escapes it, then turns into tags the markup its
voice strips, found by the same patterns as `speakable()`, so screen and voice
cannot disagree. Emphasis, inline code, http(s) links and bullet lists are
rendered; headings, quotes, code blocks and tables stay as typed. On the kiosk
screen links stay plain text, since a followed one would leave the panel with no
way back.

The page is laid out for its screen (a small touch panel, typically 800x480), so
it is **two screens**: one action (Talk) plus the conversation, and the settings
on their own. Reset sends the connector's
built-in `/reset` rather than clearing the log, because the conversation is
server-side and a cleared screen would leave the agent answering from a history
the user believes gone. The page follows the DEVICE's `language`, since the kiosk
screen has no browser locale to set. Volume is an ALSA mixer setting (`aplay` has
no per-stream gain), found by control name and re-applied at every start.
**`kiosk.sh`** opens Chromium fullscreen on `127.0.0.1/?key=…` at graphical login,
reading the key from `config.json`, so a device with a display comes up showing
the agent.

Voices download **in the background on the device** (tens of MB). `POST .../device/voices` returns as soon as
it starts, and the device publishes `voice_install: {name, state, error}` in
`GET /device` for the form to poll.

**A failure to reach the far end is not a credentials failure.** Channels raise
`Unreachable` (in `channels/base.py`) for transport errors, with the address they
tried, and the router shows it verbatim instead of prefixing "Invalid
credentials". `App.api` also unwraps FastAPI's `{"detail": …}`, so
forms show the sentence rather than the JSON.

**The address book reaches the model through the tool schema.** The plugin
exposes `Connectors.notify_targets()` (contact names, channel labels, the
broadcast word); the core reads it through a late-bound
`ToolRegistry.notify_targets` callable and the executor pins `notify_user`'s `to`
and `channel` to those values per turn (`_with_notify_targets`, deep-copying the
cached definition exactly as `_with_delegation_targets` does for `call_agent`).
Names only, never handles: a model shown an id pastes it into `chat_id` and
skips the lookup that makes the recipient verifiable. The schema costs less
than a separate "list the contacts" tool, which would carry its own definition
in every payload, more tokens than the enum it replaces, plus an iteration; a
prompt section costs more for the same names and constrains nothing. Above 20
contacts the enum is dropped rather than truncated, because the text protocol
would cut it silently. `to: "all"` broadcasts to every contact reachable on
that channel, and names the ones it could not reach in the result.

## Plugins

`~/myagent/plugins/<id>/plugin.py` exposing `register(app)` (plus optional
`startup`/`shutdown` lifespan hooks), loaded by `app/plugins.py` between the core
routers and the static catch-all mount, because Starlette matches routes in
registration order. Every step is guarded: a broken plugin logs a warning and is
reported by `GET /api/plugins` with `loaded: false`, but never stops the server
from starting. Nothing in the core names a specific plugin, and there is no
bundled plugin layer, since shipping one would put optional online code inside
an install meant to work offline. Full contract and isolation rules:
`docs/PLUGINS.md`.

## Data storage

Everything is plain JSON under `~/myagent/` (see `server/app/config.py`, the
only place these paths are computed). Every default below hangs off
`MYAGENT_HOME`, so the whole layout moves with one variable; the per-directory
override in the second column still wins when set. The resolved
library/cache/workspace paths are handed to every tool subprocess, so a tool
never re-derives them from `$HOME`:

| Path | Env override | Contents |
|---|---|---|
| `~/myagent/config/agents/` | `MYAGENT_CONFIG` | one JSON per agent |
| `~/myagent/config/models/` | `MYAGENT_CONFIG` | LLM configs; an `api_key` is stored 0600 and returned as it is (the form covers it) |
| `~/myagent/config/settings.json` | `MYAGENT_CONFIG` | default model, provider base URLs |
| `~/myagent/config/api_key` | `MYAGENT_CONFIG` | the API key when managed at runtime (Settings → API key), 0600; absent = no auth. `MYAGENT_API_KEY` overrides it and makes it read-only |
| `~/myagent/config/mcp/` | `MYAGENT_CONFIG` | one JSON per MCP server (0600: `env`/`headers` may hold secrets) + `cache/` with the discovered tool catalogue |
| `~/myagent/config/privacy.json` | `MYAGENT_CONFIG` | the masking dictionary and the address-book switch, 0600 ([PRIVACY.md](PRIVACY.md)) |
| `~/myagent/config/tasks/` | `MYAGENT_CONFIG` | one JSON per scheduled task (agent + prompt + cron/`at`); user intent, hence config and not runtime state |
| `~/myagent/tools/` | `MYAGENT_TOOLS` | tool folders |
| `~/myagent/library/` | `MYAGENT_LIBRARY` | offline knowledge for the `library/*` tools (ZIM archives, notes); user-placed, never written by the app; `library/fetch.py` in the repo fills it on demand |
| `~/myagent/workspace/` | `MYAGENT_WORKSPACE` | working dir for agents' file operations; relative paths in file/shell tools resolve here. `_attachments/` = 24h scratch for uploads/MCP text blobs; `_resources/` = files delivered to the chat (never auto-pruned, served by `GET /api/files/`); a temporary chat's files go in a `tmp-<id>/` folder of each, deleted with the chat |
| `~/myagent/sessions/` | `MYAGENT_SESSIONS` | `current.json` (the web UI's active chat) and `current-<slot>.json` (one per other client: the browser extension's panel keeps its own, `#/chat?slot=`), `history/`, `channels/` (connector chats), `archived.json` (the chats put away from the list: id and the `updated_at` they had then, so a new message brings one back by itself; `POST /api/sessions/archive`) |
| `~/myagent/memory/` | `MYAGENT_MEMORY` | per-agent long-term memory: `<agent_id>/memory.md` + `chunks/*.md` |
| `~/myagent/autonomy/` | `MYAGENT_AUTONOMY` | live agents' runtime state: `<agent_id>/state.json` (the schedule itself lives in `config/tasks/`) |
| `~/myagent/connectors/` | `MYAGENT_CONNECTORS_DIR` | connectors *plugin* state: bot bindings (0600), grants, contacts, kill switch |
| `~/myagent/plugins/` | `MYAGENT_PLUGINS` | installed plugins (code, replaceable; state never lives here) |
| `~/myagent/logs/` | `MYAGENT_DEBUG_FILE` | `debug.log` (turn narrative) + `api.log.md` (every model call, Markdown), when the debug trace is on in Settings |

On first run, if `~/myagent/config` (or `~/myagent/tools`) doesn't exist,
it is seeded by copying the bundled defaults; existing data is never
overwritten. On later runs, bundled tools missing from `~/myagent/tools` are
seeded individually (so upgrades deliver newly shipped tools), while existing
tool folders are never touched.

**The API key has two sources, and the env one wins.** `MYAGENT_API_KEY` is the
deployment-level pin (systemd drop-in, container, read-only install);
`config/api_key` is the runtime one, created/rotated/removed from Settings via
`GET|PUT|DELETE /api/system/api-key`. Consequences, all deliberate: the gate
middleware in `server/main.py` is registered **unconditionally** and resolves the
key per request (`config.get_api_key()`, mtime-cached); middleware cannot be
added to a running app, and requiring a restart to enable auth would kill
in-flight turns; the env var makes `api_key_status()["editable"]` false so the
router answers 409 and the UI renders the field read-only, because an API call
must not overwrite the decision of whoever launched the process; and the key is
returned **in clear** by that GET, unlike every other stored secret (see
`routers/secrets.py`): it is this server's own credential, which the caller just
presented, and hiding it would only prevent copying it to another device.

Sessions store the full recursive execution trace (tool calls and responses
of sub-agents included), so a chat can be archived, listed and resumed with
its complete history.

Connector chats (`sessions/channels/<key>.json`, one per external chat, keyed
by e.g. `telegram_bot_12345`) use the **same session format** as web chats,
the shared factory lives in `server/app/storage/sessions.py`, plus two
provenance fields: `channel` (the external chat key) and `source` (the
connector type, sent by the connector in `ChatRequest.source`). They stay out
of the history listing while active; a `/reset` archives the conversation into
the regular `history/` (fresh id, provenance preserved), where the web UI
shows it with a source badge. Because a channel file is never closed by "new
chat", it is size-rotated: past `MYAGENT_CHANNEL_ROTATE_BYTES` (default 2 MiB)
the log is archived into `history/` and the file restarts with the same
compact LLM conversation, so the bot keeps its context.

## Frontend

Static SPA in `ui/`, served by FastAPI at `/` (mounted after the `/api/*`
routers). Hash routing and `App.api(method, path, body)` live in `ui/js/app.js`;
chat streaming uses `fetch` on `/api/chat/stream`. UI strings go through
`i18n('key')`, one dictionary per language in `ui/js/i18n/` (`en`, `it`, `fr`,
`de`, `es`). Only English is a `<script>` in `ui/index.html`: `js/i18n.js` writes
the tag of the language in use, and `I18n.LANGUAGES` is what Settings offers. The
other four are fetched when chosen, about 156 KB gzipped a visit does not
otherwise read. English is the reference: a key a language lacks shows in
English, but every dictionary is kept complete. Everything the server sends is
gzipped (a `GZipMiddleware` subclass in `server/main.py`, which leaves partial
content alone): the shell is about 340 KB on the wire instead of 1.2 MB, and
`text/event-stream` is left alone, so the chat's stream is never buffered. No
build step; Bootstrap is vendored under `ui/vendor/`, and so are the three fonts
(`ui/vendor/fonts/`, precached by `sw.js`): Atkinson Hyperlegible Next for the
interface, its mono for tool calls and code, Literata for agents' answers. The
greys are `hsl()` of the instance color's hue (`--tint-h`, `--tint-s`, set by
`App._applyAccent`) in the design tokens at the top of `ui/css/style.css`.

Types are JSDoc comments, and nothing compiles them. `jsconfig.json` turns on
`checkJs` for `ui/`, so an editor that speaks TypeScript (VS Code does) underlines
a wrong call as typed; `npx -p typescript tsc -p jsconfig.json` runs the same
check and must print nothing. TypeScript is not a dependency. The UI's files are
plain scripts sharing one scope, so a `@typedef` in one (`ListRow` in
`ui/components/list.js`, `Answer` in `ui/lib/chat-turn.js`) is known to all;
`types/ui.d.ts` only declares what comes from the vendored scripts. The common
components in `ui/components/` are typed, with what they are built on (the hooks
in `ui/lib/pages.js`, the chat messages in `ui/lib/chat-turn.js`); the rest gets
types where needed. The check reads a component's body and every plain function
call; what a page writes inside an `` html`...` `` template, props included, is a
string to it and unchecked.

Assistant answers go through a small hand-rolled Markdown renderer in
`ui/lib/markdown.js`. LaTeX math (`$…$`, `$$…$$`, `\(…\)`, `\[…\]`) is rendered by
KaTeX, vendored in `ui/vendor/katex/`, **MathML output only**, so no stylesheet
or font files ship and the browser draws the formula. Math is lifted out of the
*unescaped* source before the Markdown pass (KaTeX needs raw LaTeX) and
substituted back as MathML; fenced blocks and code spans are skipped, so a `$` in
code stays a dollar sign, and an unterminated delimiter (the normal state
mid-stream) stays literal. Models also write LaTeX with no delimiters (`si scrive
5,\overline{324}`): a word holding a command of two or more letters is tried as
inline math and kept only if KaTeX parses all of it, so a Windows path or half a
formula stays text. Rendered formulas are memoized because `Markdown.render`
re-runs on every streamed token.

The UI need not be served by MyAgent: it is plain static HTML with relative asset
paths, so any web server can host it, and `App.serverBase` (Settings →
*Appearance* → *Advanced* → *MyAgent server*, or a one-shot `?server=` parameter;
stored in `localStorage`, empty = same origin) points it at the API. Same origin
means the folder the page came from (`App.pageBase()`), so it also works behind a
reverse proxy under a path such as `/myagent/`. Every request, the two streaming
`fetch`es in `chat.js` included, is built through `App.apiUrl(path)`; a literal
`/api/...` URL would talk to the host serving the static files. The server side is
`MYAGENT_CORS_ORIGINS` (comma-separated origins; unset = no CORS layer,
same-origin only). The CORS middleware is added AFTER the API-key middleware,
making it the outer layer: a preflight carries no `Authorization` header, so the
key check must not see it first.

### Voice messages

The chat's microphone records with `MediaRecorder` (webm/opus, mp4 on Safari,
32 kbps), posts the recording to `POST /api/chat/transcribe` and sends the turn
at once: the transcript is the message, the recording rides along as an audio
attachment and `transcribed: true` buys the model the `SECTION_VOICE` note
(answer, or ask to repeat, never guess). One transcription path serves the
chat, the voice satellite and Telegram: `app/speech.py`, which runs the
Audio reader's transcription (`server/readers/readerkit.py --serve`, see
[READERS.md](READERS.md)) as a process of its own that keeps whisper loaded between messages, with whisper's VAD filter
on (without it, silence comes back as a stock subtitle line). One request at a
time, one JSON line each way; a crash, a timeout (300 s) or a cancelled request
kills the worker and the next request starts another, and 10 minutes unused
(`WHISPER_IDLE_S`) drop it, for the Orin's memory. Starting the process and
loading the model were about 2.5 s of every message; whisper also gets every
core, where ctranslate2 takes 4 by default. On an i7-1360P a 3 s sentence went
from 8.2 s to 4.9 s, 5.5 s for the first one after a pause. The caller sends the
language the speaker most likely uses (the chat its UI language, Telegram the
sender's app language, the satellite its configured one) as a hint, not a
command: whisper forced into the wrong language translates instead of
transcribing, so a detection at 0.9 or above wins. Below that the hint wins,
because short clips are where detection fails: a 6 s "Ciao, come stai?" came
out as Portuguese at 0.70.

The server decides what the model gets, because only it knows which model will
answer. With `supports_audio` the recording is inlined as `input_audio`,
converted to wav by ffmpeg (OpenAI and llama.cpp take wav or mp3 only), and
the note adds that the recording wins over the transcript. Without it the
recording is dropped from the turn, so it never appears in the attachment
manifest as a file for `file_read` to transcribe a second time. The
transcript is kept in every case: history, title, memory and the auto-router
live on text, and the next turns re-read text, not audio. The session stores
the flag, so the history marks the message and regenerating it runs it as voice
again; editing its text makes it a typed message and leaves the recording out.

### Spoken replies

The chat's *read replies* switch (stored in the browser: it belongs to the
device) and the *listen* button under each answer read a reply aloud. The page
does the work, in `ui/lib/speech.js`: it cuts the streamed tokens at sentence
ends, strips the Markdown (a port of the satellite's `speakable()`, kept in
step by hand because the satellite is a standalone client), and fetches each
sentence from `POST /api/chat/speak` as soon as it is complete. The WAVs are
scheduled back to back on one `AudioContext`, so the first sentence plays while
the model is still writing and there is no gap between the next ones. The server
reads with Piper (`piper-tts`, installed by `install.sh`) and a voice from
`$MYAGENT_HOME/cache/voices`. The reply is read in the language the user spoke,
when the turn was a voice message (`POST /api/chat/transcribe` returns the
language whisper heard), else in the UI's: an Italian UI answered in English
must not be read by an Italian voice. Without a server voice for that language,
the page uses the browser's `speechSynthesis`, but only if the browser has a
voice). `capabilities.speak` lists the languages the
server reads.

Settings -> General -> Voice manages the voices (`app/voices.py`, routes under
`/api/system/voices`). It lists the installed voices, plays a sample sentence
(`/api/chat/speak` with `voice`) and deletes a voice. It also sets which voice
reads each language, the `voices` setting saved with the page: without a choice,
or when the chosen voice was deleted, the first voice by name reads, and the
setting is not rewritten. *Add a voice* asks Hugging Face for the catalog
(`rhasspy/piper-voices`, `voices.json`), only when the button is pressed: it is
a request to a third party, so it never runs at startup or on a timer. The page
filters the catalog by language and plays each voice's sample from Hugging
Face, again only on a click. One voice downloads at a time, in the background,
and the page polls the progress: a voice is 20-140 MB. Each voice downloads its
`.onnx.json` first, then its `.onnx` through a `.part` file, so an interrupted
download never leaves a voice that seems installed. `install.sh` offers the
first voice through the same code (`python -m app.voices download <name>`). The
voice satellite keeps its own copy, because a standalone client cannot import
the app.

Piper runs inside the server process, unlike whisper: loading a voice costs
0.9 s and reading a sentence 0.07-0.3 s. The voice is dropped after 10 minutes
unused (`VOICE_IDLE_S`), for the Orin's memory, and `heap.give_back` returns
what it held to the system. A turn
started with the switch
on sends `spoken: true`, and the executor adds `SECTION_SPOKEN`: the user
hears this reply, you are already speaking, never use a tool for it, plain
sentences without tables, lists, links or code. The page strips the markup
either way, so a model that ignores the note still sounds right; what the note
adds is the shape, and the fact itself. Without "already" and "no tool" a
model asked for "an audio reply" went looking for a way to make one: a cloud
model ran espeak from the shell in 3 runs of 3, none with the current wording. A voice satellite turn sets it too. `call_agent` does not pass
it on: a sub-agent's reply goes to its caller, not to a speaker. `clear_tokens`
can only silence what is still queued; a sentence already heard stays heard.

### Hands-free conversation

The headset button in the chat keeps the microphone open: every utterance is a
voice message, sent by itself, and its reply is read aloud whatever the *read
replies* switch says. Everything happens in the page (`Microphone.listen` in
`ui/lib/microphone.js`); the server sees ordinary voice messages. An
AudioWorklet measures the level every 50 ms, on the audio thread because a
background tab runs timers once a second. Speech is 150 ms above a threshold,
the end of it 700 ms below (the satellite's `silence_ms`). The threshold is
twice the recent peaks of what was not speech, never under -40 dBFS. A
`MediaRecorder` runs all the time and starts over after 3 s without speech, so
an utterance keeps the syllable spoken before the level crossed the threshold;
the silence in front of it is dropped by whisper's VAD filter.

A reply read aloud comes back through the microphone, as much as the browser's
echo cancellation leaves of it. The first second of sound from the speakers
only raises the floor, so the reply's echo does not count as speech and a voice
louder than it does. Talking over the reply holds it (`Voice.hold()` suspends
the `AudioContext`, or pauses `speechSynthesis`): if the transcript has words,
the reply stops and the utterance is sent at once (the answer still being
written is stopped as by *stop and send*); if it is empty (a cough, a door),
the reply goes on where it was. Leaving the chat, or switching to another one,
ends hands-free.

Hands-free switches the lightbulb off: a reasoning model is heard only once it
has finished thinking, which with the 4B model took over 20 s. Switched back on
by hand it stays on, and when hands-free ends the chat's own choice comes back,
unless it was changed meanwhile.

### Installable (PWA)

`ui/manifest.webmanifest` + `ui/sw.js` + `ui/js/pwa.js` make the UI installable as
an app, with the shell offline. Everything is relative (`start_url` and `scope`
are `"."`), so it also installs from a subpath. The manifest needs its MIME type
registered (`mimetypes.add_type` in `server/main.py`): Python's table does not
know `.webmanifest` and browsers reject a manifest served as `text/plain`. The
file on disk is a template: a route in `server/main.py` (registered before the
static mount, which would answer first) serves it with the instance name, or the
host name when none is set, as `name` and `short_name`, and the instance color as
`theme_color`, so two servers installed on one phone are not both *MyAgent*. The
route serves it `no-cache`, so a rename reaches the browser on the next visit; the
installed app re-reads the manifest only when reinstalled.

Three properties of the service worker are load-bearing:

- **Nothing under `/api/` is ever cached.** The shell is static and versioned; API
  answers are live state, and a stale agent list or a replayed chat turn is worse
  than an error. Requests to a *remote* server (`App.serverBase`) are
  cross-origin, which the worker skips.
- **`index.html` is network-first**, everything else cache-first. Every asset in
  it carries a `?v=N` buster, so the HTML is the only unversioned file: served
  from cache first, an upgrade would never be seen. Offline, the cached copy
  answers.
- **The precache list is derived from `index.html`**, not written in `sw.js`:
  duplicating the `?v=N` stamps means one file rots. Each navigation re-derives
  the list from the HTML just fetched, caches what is missing and deletes
  superseded `?v=` copies. What `index.html` leaves out (the four dictionaries
  other than English, KaTeX fetched when the chat opens) is not precached either:
  it is cached on first use, so an install works offline with the language and
  features it actually used.

The installed app is also a **share target**: `share_target` in the manifest puts
it in Android's share sheet (and any browser implementing it), so a file or link
shared from another app opens MyAgent on the chat with it attached to the box,
*not sent*. A worker cannot hand a response body to a page, so `sw.js` parks the
files in a cache of its own (`myagent-share`, kept across upgrades, emptied when
the page takes them) and answers the share with a 303 to `#/chat?share=<id>`;
`ui/lib/share-target.js` reads them back and the chat drops the id from the
address before asking, so a reload cannot attach the same share twice. One share
at a time: anything still parked when the next arrives is a share nobody opened.
A link arrives as its text plus the URL, and both go in the box. Only the
installed app appears in the sheet, so this needs the secure context below;
Safari implements none of it.

The worker takes over as soon as it installs, so an open page keeps running the
old scripts under the new worker; `pwa.js` watches the hand-over and shows a toast
asking to reload, never reloading by itself (a turn may be streaming). The
browser installs a new worker only when `sw.js` changed, which is why every
release bumps its `CACHE` constant, even when only `?v=` stamps moved.

Install and worker both require a **secure context**: `localhost` qualifies, a
plain-http LAN address does not, and browsers offer neither without saying why.
Settings → *Install app* reports that case in place of the install button;
Settings → *Diagnostics* has a "clear cache and reload" escape hatch. For the
LAN/VPN case, `MYAGENT_SSL_CERTFILE` / `MYAGENT_SSL_KEYFILE` (`_tls_files()` in
`server/main.py`) hand a certificate to uvicorn, so HTTPS needs no reverse proxy.
The key is optional (`ssl.load_cert_chain` reads it out of a combined PEM) but the
paths are validated up front, because uvicorn surfaces a typo as a bare
`FileNotFoundError` from the `ssl` module. The certificate must be *trusted*: on
an origin with a certificate error Chrome still refuses a service worker, so
clicking through a self-signed warning buys nothing.

Icons in `ui/icons/` are the bootstrap-icons `bi-robot` glyph (U+F6B1, the one the
navbar shows) rendered white on a blue gradient.

## Key files

| Task | File |
|---|---|
| Agent executor: state, construction, `run` / `run_stream` | `server/app/engine/executor.py` |
| The parts of a turn, one module each (the list is in `__init__.py`): loop, system prompt, offered tools, tool round, limits, permissions, attachments, context fit, earlier turns, history | `server/app/engine/turn/` |
| Text-based tool-call parsing | `server/app/engine/toolcall_parser.py` |
| Chain-of-thought splitting (streaming) | `server/app/engine/reasoning.py` |
| LLM communication (what all providers share) | `server/app/engine/llm_provider.py` |
| Model providers, one module each | `server/app/engine/providers/` |
| Masking (finding and swapping private data, restoring the stream) and the turn's privacy choice | `server/app/engine/masking.py`, `server/app/engine/privacy.py` |
| What masking looks for: formats with a check digit; detectors (the NER models' catalog, a local model) | `server/app/engine/pii_formats.py`; `server/app/engine/pii_detect.py`, `server/app/engine/pii_ner.py` |
| Context window / capability probe | `server/app/engine/model_probe.py` |
| Default-model fallback (never persisted) | `server/app/engine/default_model.py` |
| Automatic agent selection (classifier, foreign-history flag) | `server/app/engine/agent_router.py` |
| Live (client-decoupled) runs | `server/app/engine/live.py` |
| Long-term memory store (memory.md + chunks) | `server/app/storage/memory.py` |
| Memory compaction pipeline | `server/app/engine/memory_compactor.py` |
| Autonomy scheduler + wake turns | `server/app/engine/autonomy.py` |
| Scheduled-task store (`next_at` is computed here) | `server/app/storage/tasks.py` |
| Cron parser / next-occurrence solver | `server/app/engine/cron.py` |
| One agent turn on a channel session | `server/app/engine/channel_turn.py` |
| Plugin discovery + lifecycle | `server/app/plugins.py` |
| Connectors plugin (messaging bots) | `connectors/plugin/` (see `docs/PLUGINS.md`) |
| Tool discovery/execution | `server/app/tools/registry.py` |
| Internal tool handlers, one module per family (wired in `server/main.py`) | `server/app/tools/*_tools.py`; `notify_user` also uses `notify_recipients.py` and `notify_attachments.py`, and `tool_args.py` reads arguments as a model writes them |
| MCP wire protocol (stdio + HTTP) | `server/app/mcp/client.py` |
| MCP connections, discovery, policy | `server/app/mcp/manager.py` |
| Data models (Pydantic) | `server/app/models.py` |
| Paths and env vars | `server/app/config.py` |
| API endpoints | `server/app/routers/` |
| Frontend JS | `ui/js/` |
| Installable app (manifest, offline shell) | `ui/manifest.webmanifest`, `ui/sw.js`, `ui/js/pwa.js` |
| Files shared into the app from the phone's share sheet | `share_target` in `ui/manifest.webmanifest`, `parkShare` in `ui/sw.js`, `ui/lib/share-target.js`, and the share effect in `ui/pages/chat.js` |
