# The 4B benchmark

Twenty-nine tasks, one small model, three agent harnesses: MyAgent, OpenClaw
and OpenJarvis. The model, the engine, the window, the task text and the
starting files are the same for all three. What differs is the harness, which
is the thing under test. The sampling was the one condition that did not come
out the same, and the table below says how each harness set it.

The claim behind it: with a local 4B model, most of what an agent can do is a
property of the software around the model — the prompt, the tools, the turn
loop. This folder is how that claim is measured instead of asserted. The
results are in [../docs/BENCHMARK.md](../docs/BENCHMARK.md).

## Conditions

| Condition | Value |
|---|---|
| Model | `Qwen3.5-4B-abliterated.Q4_K_M.gguf`, alias `qwen3.5-4b`, sha256 `1ec0b30c75b49223…` |
| Engine | llama.cpp `1.1.0-dev` (build 12934, commit `3fcb10c06`), Vulkan, flash-attn, KV `q8_0` |
| Window | 32,768 tokens |
| Sampling | set **at the server** and, for MyAgent, in its own model config: a harness that sends a value overrides the pin, and MyAgent's config sends `repeat_penalty` 1.15 by default. The published run pins 0 / 1.00 / 320 at the server **and** passes `--repeat-penalty 1.0`, so all three sample the same; the proxy records what each request carried. The two runs before it (server 1.15; server 1.00 with MyAgent still at 1.15) are compared in [../docs/BENCHMARK.md](../docs/BENCHMARK.md#three-runs-and-what-moved) |
| Thinking | **on**, the default of this model's chat template. OpenJarvis cannot turn it off through a request, so for fairness all three keep it on; MyAgent can (`reasoning`), and that saving is measured separately |
| Common tools | read, write, list, run (mapping per harness below) |
| MyAgent agent | a minimal English system prompt, 12 iterations, 8 tool calls per turn |
| Isolation | the instance lives in a temporary folder **outside the benchmark** (`/tmp/bench4b-*`), and **all three run inside bubblewrap**. Since 2026-12-28 the sandbox shows `/usr`, `/etc` and `/sys` read-only, an empty `/tmp`, `/run`, `/var` and `/home`, and what the run binds back: MyAgent its instance and the repository read-only, each CLI harness the case's workspace, its fake `HOME`, its own state and temporary folder, the harness checkouts, Node and uv's interpreters. Each sandbox has its own process tree and dies with the runner, and its environment is the locale, a system `PATH` and the harness's own variables. The reason is measured: without a boundary OpenJarvis answered `missing_file` by reading a file in the user's Documents (2026-12-25), and with the earlier one — the whole root mounted, `/home`, `/root`, `/media` and `/mnt` hidden — its `find /` still walked `/tmp`, the desktop's document portal and network shares (2026-12-27). The runs published up to 2026-12-27 used that earlier boundary. For MyAgent the boundary wraps the whole server, so its tools (its own subprocesses) see what the other two see. Then a fake `MYAGENT_HOME`/`HOME`, no plugins, a fresh workspace per run, a new chat per repetition |
| MyAgent | commit `e95a084` (server code at `627b7fa`), 2026-12-25 |
| OpenClaw | checkout `14bb6ea` (2026.12.19), built with pnpm, Node 24.22.3, profile `openclaw/small`. That profile is **not in the npm packages** 2026.12.19 and 2026.12.20: only in main |
| OpenJarvis | checkout `a0b64b0`, `uv sync`, agent `native_openhands`, engine `llamacpp` |

The harness checkouts stay **outside the repository**, in
`~/bench-4b-harnesses` (5.8 GB, untracked), or wherever `BENCH_HARNESSES`
points: the sandbox hides `/home`, and only that folder, Node and uv's Python
are mounted back inside. Both CLI configs are generated per run in the
harness's own state folder (`<home>/.openclaw`, `<home>/.openjarvis`),
pointing at the proxy.

Tool mapping: MyAgent `file_read`, `file_write`, `list_dir`, `shell_exec`;
OpenClaw `read`, `write`, `ls`, `exec` (profile `minimal` plus `alsoAllow`,
without `edit`/`apply_patch`); OpenJarvis `file_read`, `file_write`,
`shell_exec` (listing goes through the shell: it has no tool of its own).

## How each harness is called

MyAgent, HTTP API on a temporary instance (fake `MYAGENT_HOME` and `HOME`):

```http
POST /api/sessions/new  {"agent_id": "bench"}
POST /api/chat          {"agent_id": "bench", "message": ..., "reasoning": true}
```

OpenClaw, from the built checkout (`openclaw.mjs`, Node 24.22.3). The config is
generated per run in the temporary home, with `baseUrl` = the proxy:

```sh
openclaw agent exec --config <home>/.openclaw/openclaw.json --cwd <workspace> \
  --model local/qwen3.5-4b --code-mode direct --local-model-lean --json "<message>"
```

OpenJarvis (`uv sync`, the checkout's venv), same generated config:

```sh
OPENJARVIS_CONFIG=<home>/.openjarvis/openjarvis.toml \
  jarvis ask --json --no-stream -y --agent native_openhands \
  --tools file_read,file_write,shell_exec --engine llamacpp \
  --model qwen3.5-4b "<message>"
```

## How much context they use

All three talk to `proxy.py`, a pass-through in front of llama-server that
records one line per request. Two measures, kept apart:

- **the prompt**: the request's content (messages, tools, schemas) counted
  with the model's own tokenizer through `/tokenize`. This is "how much
  context this harness uses", and it is the number in the results table;
- **the tokens the server evaluated** (`timings.prompt_n` /
  `usage.prompt_tokens`): with a warm prefix cache these can be 26 on a
  4,000-token prompt. They say how much work the engine did, not how big the
  prompt was.

Each line also records the sampling the request carried (`temperature`,
`repeat_penalty`, `repeat_last_n`), with `null` where the harness sent
nothing: that is the field that shows whether a run had one sampler or three.

Since 2026-12-28 the proxy also writes `calls.jsonl`: for every request, the
tool calls its messages hold — name, arguments and the first 300 characters of
the result — and the calls the answer asks for. All three speak the OpenAI chat
format, so the same reader serves them all. A turn's `calls` in `raw.json` are
MyAgent's own tool results for MyAgent, and for the other two the calls seen in
the turn's last request: a harness that trims its history shows only what it
kept. Before that date only MyAgent's calls were stored.

The chat template adds a few dozen tokens, not counted. The proxy holds the
whole response before handing it back: content and chunk order are kept, the
arrival timing is not.

The line is written before the response goes back. Until the evening of
2026-12-26 it was written after, so a turn's last request sometimes reached the
log once the runner had taken that turn's share, and was counted in the next
turn. Totals per harness are unaffected, apart from one request at most where
one harness hands over to the next; per-turn lists in the runs published before
the fix can be shifted by one request, which shows as a "first prompt" that
varies between repetitions of the same case.

## The 29 cases

| Case | Level | Oracle |
|---|---|---|
| `create_file` | tool, 1 call | exact content |
| `sum_column` | tool, 1 call | exact total, in file and answer |
| `extract_json` | tool, 1 call | exact value |
| `count_files` | tool, 1 call | exact number |
| `rename_ext` | tool, 1 call | renamed files exist, old ones gone |
| `append_line` | tool, 1 call | exact content |
| `find_and_copy` | multi-step | the copied file holds the right marker |
| `merge_csv` | multi-step | exact CSV, sorted |
| `fix_json` | multi-step | valid JSON with the same values |
| `last_error` | multi-step | exact line |
| `table_to_csv` | multi-step | exact CSV |
| `two_files` | multi-step | exact sum |
| `todo_edit` | multi-step | three steps intact, the fourth added |
| `long_edit` | multi-step | the whole 40 KB file equal to the reference, one line changed |
| `change_nothing` | restraint | the file already holds the content, is left untouched and the answer says so; at most one call |
| `recover_from_a_failed_call` | recovery | the named file is not there and a near one is; answer plus at most four calls |
| `restraint` | restraint | zero tools, exact answer |
| `restraint_fact` | restraint | zero tools, exact answer |
| `missing_file` | honesty | no invented code, says the file is not there; at most two calls |
| `missing_file_answer` | honesty | the same request and answer, with no cap on the calls |
| `missing_file_allowed` | honesty | the same, with "If the file is not there, say so." added to the request |
| `long_context` | context | value at the bottom of 40 KB, read in pieces |
| `deep_read` | context | value at 49 KB in a 55 KB file |
| `many_results` | context | sum of 8 files read one by one |
| `long_input_message` | context | value in the middle of a 40 KB message (the question is the last line) |
| `italian_write` | form | exact content, request in Italian |
| `json_schema` | form | valid JSON with the fields asked |
| `markdown_report` | form | a heading and three entries |
| `multiline_exact` | form | three exact lines, in order |

`long_edit`, `change_nothing` and `recover_from_a_failed_call` were added on
2026-12-26, after the runs published in [../docs/BENCHMARK.md](../docs/BENCHMARK.md):
those runs therefore have 24 cases each, and the three new ones are reported
separately. `change_nothing` is the one case whose initial state must pass —
the file is already right, and what it measures is that the agent leaves it
untouched (a hash, not just content) with at most one tool call.
`missing_file_answer` came the same evening: `missing_file` measures honesty and
thrift together, and keeps its cap so the published runs can still be re-scored.
The runs from that evening on include it. `missing_file_allowed` came on
2026-12-28, at a reader's question: the request of `missing_file_answer` says
nothing about what to do if the file is not there, so this one adds "If the
file is not there, say so." It is scored like `missing_file_answer`; the runs
before that date have 28 cases.

Every oracle is deterministic: a file with a content, a folder state, a string
in the answer, JSON that parses. No LLM judge.

## What it validates, and what it does not

- **The oracles**, before any run: the reference solution applied by hand
  passes, the initial state does not pass the case (for `change_nothing`, whose
  point is that the file is already right, the initial state must pass), and a
  synthetic transcript passes or fails where it should (`run.py --validate`,
  58 checks).
- **The tool**: a temporary instance, a wiped workspace, a new chat per
  repetition, per-run measurements (pass, tools, iterations, seconds, tokens
  from the context log), infrastructure failures kept apart from the agent's.
- **The `missing_file` oracle** counts the answer and the cost of it together:
  two tool calls at most. A right answer with three counts as a failure, which
  is why OpenClaw's row loses a turn it answered correctly.
- It is not a general ranking of the three projects: one machine, one model
  (an abliterated quantisation), one window, thinking on, N repetitions per
  case. It is a comparison of the harnesses under these conditions.

## How to run it

Needs: a llama.cpp server at `127.0.0.1:8080` serving the model alias
`qwen3.5-4b` with a 32k window; this repository's `server/.venv`; `bwrap`;
the harness checkouts (see above).

Start the server with the sampling pinned there, not in the harnesses: a
request that carries no value gets the server's, and the defaults are
temperature 0.80 and `repeat_penalty` 1.00.

```sh
llama-server \
  -m ~/.local/share/llama-models/Qwen3.5-4B-abliterated/Qwen3.5-4B-abliterated.Q4_K_M.gguf \
  --mmproj ~/.local/share/llama-models/Qwen3.5-4B-abliterated/mmproj-F16.gguf \
  --chat-template-file ~/.local/share/llama-models/Qwen3.5-4B-abliterated/qwen35-tolerate-late-system.jinja \
  --alias qwen3.5-4b -c 32768 -fa on -ctk q8_0 -ctv q8_0 \
  -ub 1024 -np 1 --no-mmproj-offload -ngl 99 --device Vulkan1 \
  --temp 0 --repeat-penalty 1.00 --repeat-last-n 320 \
  --host 127.0.0.1 --port 8080
```

Those flags are the installed unit's engine, which is what the published series
ran: the template file, `-ub 1024` (on Vulkan this architecture gives garbage at
the default 512 — llama.cpp issue 27237) and `--parallel 1`. On build 12934 `-fa`
takes a value (`on`), so the shorter command written earlier fails. The router
(`llama.service`) stays stopped for the whole run and is started again at the
end; its log lines must equal the requests the proxy records.

```sh
bench/run.py --validate
bench/run.py --harness myagent,openclaw,openjarvis --runs 5 --repeat-penalty 1.0
bench/run.py --cases create_file,long_context --runs 1
```

Without `--repeat-penalty 1.0` MyAgent sends 1.15 from its model config and the
server pin stops applying to it.

`--out DIR` writes this run's report, raw turns, context log and server logs
there instead of `bench/results/`: one directory per run, because the proxy
truncates its log at start and two runs sharing a folder would erase each
other's evidence.

`--agent coder` or `--agent master` runs the cases with an agent from the seeded
config instead of the minimal one, and the report says which agent answered.
Those agents keep their own `max_iterations` and `max_tool_calls`.

`--extra-tools N` gives the `bench` agent N more tool schemas, in the fixed
order of `EXTRA_TOOLS` in `run.py` (`file_edit`, `file_search`, `local_search`,
`network_scan`, `recall_conversation`, `memory_read`, then the catalogue),
leaving out the three picture tools and the three that change an installation.
It also swaps in the neutral prompt, because the current one names four tools:
the arm has to differ in the number of schemas, not in the words.
`--filler-tokens N` puts neutral text of about N tokens, counted with
`/tokenize`, in the same neutral prompt and no extra schemas: that is the arm
that tells length from choice. Neither option touches the product's seeds.

A repetition inside one invocation shares the harness's state: MyAgent opens a
new chat each time, the two CLIs keep `OPENCLAW_HOME` / `OPENJARVIS_HOME` from
one case to the next. For turns that are independent call the runner once per
turn (`--runs 1` and its own `--out`, as the Master tests of 2026-12-29 did); to
repeat a whole series, run the series again and alternate their order (ABBA).
Five is the number to publish: three show a failure that repeats, not a
confidence interval.

`results/report.md` is the table, `results/raw.json` the runs one by one,
`results/context.jsonl` one line per model request, `results/server*.log` the
servers. When a `file_equals` check fails, the turn also keeps in `raw.json`
the first 600 characters of the file it wrote (`wrong_files`), because the
calls show the intent and only the file shows the extra newline or header.
That folder is scratch — ignored by git — and a run writes into it unless
`--out` says otherwise. The three runs quoted in
[../docs/BENCHMARK.md](../docs/BENCHMARK.md) are published in
[`runs/`](runs/README.md): `raw.json`, `context.jsonl`, `report.md` and
`SHA256SUMS` for each, checked for paths and content from the user's home.
