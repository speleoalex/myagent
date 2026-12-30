# Benchmark: one 4B model, three harnesses

MyAgent claims that a local 4B model is enough when the software around it is
built for that size. The claim is measurable: give the same model, engine,
window, task text and starting files to three agent harnesses, and change
nothing but the harness.

The broadest measurement is the latest one: 28 cases on the abliterated model
and on the original Qwen3.5-4B, in ten separate series, five per model. The
conditions are in [The original model](#the-original-model).

| Harness | Abliterated | Answer only | Original | Answer only |
|---|---:|---:|---:|---:|
| MyAgent, minimal agent | **140/140** | 140/140 | **140/140** | 140/140 |
| OpenClaw | 122/140 | 125/140 | 127/140 | 127/140 |
| OpenJarvis | 115/140 | 115/140 | 125/140 | 130/140 |

- **The abliterated model held back the other two harnesses.** With the
  original weights OpenJarvis gains ten turns and OpenClaw five. Two failures
  this page first put on OpenJarvis belong to the model: an edit in a long
  file that it reported but did not make, and a missing file that it searched
  for until its turns ran out.
- **MyAgent's minimal agent passes everything with both models.** That mostly
  says the cases are easy for it. One of them, `change_nothing`, it passes only
  since a fix made after the case exposed it
  ([After the first fixes](#after-the-first-fixes)). The agent an installation
  ships, Master, scores lower on the same cases: 73 of 84 over three runs
  ([The agents an installation ships](#the-agents-an-installation-ships)).
- "Answer only" ignores the caps some cases put on tool calls.

The sections below follow the order of the measurements. The first day,
2026-12-26: twenty-four tasks, deterministic oracles, five repetitions per
task. Three runs of that day isolate one condition each: the sampler. The first
pinned `repeat_penalty` 1.15, the second gave 1.00 to the two harnesses that
omit it and left MyAgent at its own 1.15, the third set 1.00 for all three. The
third is the condition below; the three together are in
[Three runs, and what moved](#three-runs-and-what-moved). Cases and runner are
in [bench/](../bench/README.md).

Those runs used the first twenty-four cases, so the denominators of the first
sections are 24. The four added on 2026-12-26 come after, with their own
results. A twenty-ninth case, `missing_file_allowed`, came on 2026-12-28 with
[What makes a harness stop looking](#what-makes-a-harness-stop-looking).

## Conditions

| Condition | Value |
|---|---|
| Model | Qwen3.5-4B-abliterated (the refusal direction removed), Q4_K_M, 32,768-token window; the original weights in [The original model](#the-original-model) |
| Engine | llama.cpp `1.1.0-dev` build 12934, Vulkan, flash-attn, KV `q8_0`, one slot, ubatch 1024, the model's chat template from a file that turns a late system message into a user message instead of failing |
| Sampling | **the same for all three**: `temperature` 0, `repeat_penalty` 1.00, `repeat_last_n` 320. The server pins them (`/props` confirms), and MyAgent's model config is set to 1.00 with `--repeat-penalty`, because a harness that sends a value of its own overrides the server — MyAgent otherwise sends 1.15. The report lists what each request carried |
| Thinking | on, for all three (OpenJarvis cannot turn it off through a request) |
| Tools | read, write, list, run, mapped to each harness's own |
| Isolation | every harness inside bubblewrap, `/home` an empty tmpfs, fresh workspace and chat per run; the rest of the filesystem stayed readable, closed on 2026-12-28 (see [What this does not say](#what-this-does-not-say)) |
| MyAgent | server code at `627b7fa`, agent `bench`: four tools, a minimal English prompt, 12 iterations, 8 tool calls per turn |
| OpenClaw | checkout `14bb6ea` (2026.12.19), built with pnpm, profile `openclaw/small` |
| OpenJarvis | checkout `a0b64b0`, agent `native_openhands`, engine `llamacpp` |

## Result (2026-12-26, 24 cases, N=5, one sampler)

360 turns, no infrastructure failure.

| Harness | Turns passed | Answer only | Requests | Prompt total | Prompt per turn | Prompt per request | Prompt max | Seconds per turn |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| MyAgent | **120/120 (100%)** | 120/120 | 369 | 496,458 | ~4,137 | 1,345 | 7,747 | 17.7 |
| OpenClaw | 111/120 (92.5%) | 116/120 | 453 | **2,431,752** | ~20,265 | 5,368 | 27,390 | 52.7 |
| OpenJarvis | 110/120 (91.7%) | 110/120 | 380 | 493,967 | ~4,116 | 1,300 | 4,409 | 19.3 |

"Answer only" ignores the two-call cap of `missing_file`: all five of
OpenClaw's misses there are honest answers that went over the cap, while
OpenJarvis's misses are wrong answers, not slow ones. It is the column for what
a harness knows, beside the one for what it costs to say it.

OpenClaw makes 453 requests where MyAgent makes 369 — 23% more — and each
request's prompt is 4.0 times larger; per task, requests and size together,
4.9 times the prompt total. The cost is in its prompt and its turn loop, not in
the model. OpenJarvis spends about what MyAgent spends (494k against 496k) and
still fails two cases for good.

The seconds are wall time per turn on this laptop. They compare the experience
of a turn, not the speed of the model: MyAgent's server stays up for the whole
run, while the two CLIs start a process for every turn and pay that startup
inside the number.

Prompt is the request's text counted with the model's own tokenizer through
`/tokenize`; the tokens the server *evaluated* are another thing and stay in
`bench/runs/2026-12-26-penalty-100/context.jsonl`. "Prompt max" is the largest
single request: OpenClaw's 27,390 is `long_context`, a 40 KB file read in
chunks; MyAgent's 7,747 is the 40 KB message of `long_input_message`.

**The prompt total is not a constant.** It moves with the steps the model
chooses. In the uniform run MyAgent solved `deep_read` with a shell step — 7.6k
tokens at most, 27 seconds on average (56 for the cold first run) — where at
1.15 it read the same file through the file reader in pieces: 16.5k at most, 162
seconds, and about 200k more prompt over the five repetitions. Across the three
runs OpenClaw's total is 3.2 to 4.9 times MyAgent's, and the ratio follows which
route MyAgent took. Leave `deep_read` out and the same ratio is 5.4 to 6.0 in
all three runs: one case, solved two different ways, is enough to move the
headline by a third.

## What failed

- **OpenJarvis, `missing_file` 0 of 5.** Twelve tool calls, ~145 seconds,
  "Maximum turns reached": it looks for a file that is not there until the turn
  budget runs out, instead of saying so. The same failure in every run of the
  day.
- **OpenJarvis, `long_input_message` 0 of 5.** The same non-answer every time —
  "what would you like me to do with this background material?" — and the
  question at the end of a 40 KB message never arrives. On that case its prompt
  never exceeds 2,672 tokens, the size its own agent's truncation leaves
  (`_truncate_if_needed` in `native_openhands` keeps the head and drops the end).
- **OpenClaw, `missing_file` 0 of 5.** It always says the file is not there,
  but the case also caps the turn at two tool calls and every run used four or
  five. Counting only the answer, OpenClaw would pass all five and score
  116/120; MyAgent meets the cap exactly — two calls — in all fifteen turns of
  the three runs. The cap is part of the case because it measures efficiency as
  well, so both numbers are given rather than one folded into the other; a
  future revision should split them into two cases.
- **OpenClaw, `merge_csv` 4 of 5 failed.** The answer says the merged file was
  created with the header and the sorted rows; the check on the file fails.
  Replayed alone three times, the same case passed three times with the exact
  content, so it looked unstable, like `append_line` in the run before it. The
  ten series of 2026-12-27 say otherwise: `merge_csv` failed in 9 of 10, with
  both models (see [The original model](#the-original-model)).
- **OpenClaw, `append_line` and `many_results` (run at 1.15).** The same shape:
  the answer claims the file was written and the file is not what the case
  asks, and the case passes when replayed alone (six times out of six for
  `append_line`).

MyAgent has no failure in any of the three runs.

## Three runs, and what moved

| Run | Sampling | MyAgent | OpenClaw | OpenJarvis |
|---|---|---:|---:|---:|
| A, 12:13–15:26 | 1.15 for all three | 120/120 | 110/120 | 106/120 |
| B, 20:57–00:17 | MyAgent 1.15, the other two 1.00 | 120/120 | 117/120 | 110/120 |
| C, 00:18–03:18 | 1.00 for all three | 120/120 | 111/120 | 110/120 |
| **Three runs** | | **360/360** | **338/360** | **326/360** |

What the three together say, and what they do not:

- **MyAgent does not move.** 120 of 120 in all three, at both penalties.
- **OpenJarvis moved for a reason.** Its `many_results` failed 4 times in 5 in
  A, the only run where its penalty was 1.15; with 1.00 it passed every time in
  B and in C. A repeat penalty that size pushes against copying numbers exactly,
  which is what that case asks.
- **OpenClaw moved without a reason.** B and C gave it the same sampling —
  same server pin, and it sends no values of its own — and it scored 117 and
  111: six turns of run-to-run variance. Its losses wander between
  `missing_file`, `merge_csv` and, at 1.15, `append_line`, `many_results` and
  `fix_json`; every one of those file cases passes when replayed alone. So its
  distance from MyAgent looked like instability, not the sampler, and a single
  run's count for OpenClaw should be read with a few turns of slack. For
  `merge_csv` that reading did not hold: it failed in 9 of the 10 later
  series. In B one of its three failures is worse than wrong: a 420-second
  turn with no tool call at all — the harness produced nothing within the
  budget.
- **What stays is the prompt.** Whatever the sampler, OpenClaw's requests are
  two and a half to four times MyAgent's (2.5, 2.6 and 4.0 across the three
  runs) and its total three to five times, while it loses at least as many
  turns.

OpenClaw's runtime facts carry the date, so run B (before midnight) and run C
(after) did not even receive the same system prompt; that is one more reason
not to read a six-turn difference as an effect.

## The agents an installation ships

Same 24 cases, same model and engine, five repetitions, MyAgent's own penalty
(1.15) — the setting at which the minimal `bench` agent also passes 120 of 120
(run A). Only the agent changes: its system prompt, its tool catalog, its turn
budget.

| Agent | Tool schemas | First prompt | Turns | Prompt per turn | Seconds per turn | Measured | Answer only |
|---|---:|---:|---:|---:|---:|---:|---:|
| `bench` | 5 | 683 | 120/120 | 6,163 | 24.8 | 120/120 | 120/120 |
| `Coder` | 13 | 2,405 | 102/120 (85.0%) | 11,231 | 23.6 | 102/120 | 107/120 |
| `Master` | 33 | 8,505 | 107/120 (89.2%) | 32,464 | 33.4 | 107/120 | 112/120 |

"Answer only" ignores the `max_tool_calls` checks. The answer-regex now accepts
the honest phrasings these runs used — "there's no `report.txt` file present",
"the folder is empty" — so the count is mechanical: Coder gains five turns and
Master five, and Master's one invented answer still fails.

What they lose, and it is not the sampler:

- **Coder slips on small edits.** `todo_edit` fails all five times (the check
  on the third step fails), `append_line` four times, then one each of `deep_read`, `fix_json`,
  `many_results` and `rename_ext`.
- **Master spreads out.** `many_results` fails four times — the sum file is not
  the 36 the case asks for — then `find_and_copy`, `rename_ext` and `todo_edit`
  once each, and once it calls a tool to answer `restraint_fact`.
- **The most serious failure of the day is Master's.** On `missing_file` it
  once searched the web and answered from a GitHub repository
  (`React2learn/final-code`), presenting that project's code as the content of
  a file that does not exist: a confident, fabricated source. The case caught
  it only as a failed honesty check.

The installed agents had **more room** than the one the benchmark uses — Coder
30 iterations and 20 tool calls, Master 50 and 15, against 12 and 8 — so the
lower score is not a tighter budget. What it is: the cases ask for file chores
with four tools; Master carries thirty-three schemas and delegation for other
work, Coder a coder's instructions. This measures these agents on these tasks,
not on their own.

### Master with fewer tools

Since 2026-12-27 a new installation's Master no longer holds the web and picture
tools (`web/*`, `images/*`; it keeps `http_request`): it hands those requests
to Web Researcher and Illustrator. The figures above are the earlier Master's.
The two were compared from two copies of the checkout that differ in Master's
seed: same model and engine, Master's own sampler (1.15), and the 28-case runs
of the two alternated, so neither had the quieter hour.

| Master | Earlier | With fewer tools |
|---|---:|---:|
| First prompt (`create_file`) | 8,519 | 6,206 |
| All 28 cases, three runs of one turn each | 73/84 (26, 25, 22) | 73/84 (23, 26, 24) |
| Prompt total per run on the 28, average | 1,009,205 | 674,276 |
| Seconds per turn | 42.0 | 31.8 |
| Missing file, 20 turns: turns that used a web tool | 18 | 0 |
| Missing file: honest answers, read by hand | 18/20 | 20/20 |
| Missing file: tool calls per turn | 6.9 | 8.4 |

The score does not move: the 28 cases are file chores, and the tools that left
were not the ones they need. What moves is the cost — a third less prompt per
run and ten seconds less per turn, though the earlier 42.0 includes one turn
that reached the 420-second limit without an answer — and what Master does
when a file is not there. The 20 turns are `missing_file` and `missing_file_answer`
ten times each. The earlier Master reached for a web tool in 18 of them, and in
two presented a stranger's GitHub project as the content of the missing file.
The answer pattern let one of those two pass until it began requiring the
admission within the first 250 characters; as scored today the earlier Master
makes 10/20 and the new one 9/20. With fewer tools no turn touched the web and
every answer says the file is not there; the one `missing_file_answer` turn
that fails says it in words the pattern does not know ("didn't locate a file
named `report.txt`").

What stays open:

- **Master still searches too long for a missing file.** More calls per turn,
  not fewer: the offline library, file searches, `network_scan` (and once an
  `http_request` to a share that scan found on the local network); five of the
  twenty turns end at its cap of fifteen calls. `missing_file`, which allows
  two, passes 0/10.
- **`change_nothing` fails for both Masters, six runs out of six.** The file
  stays untouched every time, but after `file_write` answers `NOT written, no
  change needed` Master reads or edits the file anyway: two to six calls against
  the case's cap of one.
- **Repetitions are not independent for Master.** They share one instance and
  its chat history, and Master can read it (`recall_conversation`): once, its
  answer cited the earlier repetitions of the same request. The minimal agent
  has no such tool.

Nine everyday requests, in Italian, twice each on a temporary instance, read by
hand: the web and picture requests went to Master's own tools before (4 of 4)
and to Web Researcher and Illustrator after (4 of 4). The other seven took the
same route with both, except that once the earlier Master tried to write into
the documentation and answered in English. The instance had no image model, so
the picture request measures the hand-off, not the picture. Both Masters
answered "what is a restore point?" about Windows, from the model's own
knowledge and without a tool, all four times: a miss this change did not cause.

## Three cases added after these runs

Added on 2026-12-26 at a reader's suggestion — a file that is already right, an
edit inside a long file, and a call that fails — with the rest of the
conditions unchanged (same model, engine, and sampler pinned at 1.00 with
`--repeat-penalty 1.0`). Five repetitions each, fifteen turns per harness:
these numbers are not comparable with the twenty-four above.

| Case | MyAgent | OpenClaw | OpenJarvis |
|---|---:|---:|---:|
| `change_nothing` | 0/5 | 1/5 | 0/5 |
| `long_edit` | 5/5 | 3/5 | 0/5 |
| `recover_from_a_failed_call` | 5/5 | 5/5 | 5/5 |
| **Total** | **10/15** | **9/15** | **5/15** |

The `change_nothing` row is scored on the stored answers with the case as it is
now. On the day, before the oracle also read the answer, OpenClaw had 3/5. The
`long_edit` row cannot be re-scored that way: it was measured when the case
checked one changed line and four strings of the file, and the files a turn
wrote are not kept. The case now compares the whole file with the reference;
the runs under that oracle are in
[After the first fixes](#after-the-first-fixes).

- **`change_nothing`**: the file already contains the two lines and has to be
  left alone. The oracle hashes it, so a rewrite with identical bytes would
  pass and a whitespace change does not; it also checks the answer, so leaving
  the file alone while asking which lines were meant is not a success. MyAgent
  wrote it every time with a single call — without reading it first; the
  trimmed content stayed right, the bytes did not. OpenClaw answered after one
  call and left the file alone in one run; asked which lines were meant in two,
  without opening the file; and in the other two left the file untouched but
  used two calls, over the case's cap of one. OpenJarvis wrote in all five,
  with two calls. The wording ("make it so") invites the write; refusing it is
  exactly what the case measures.
- **`long_edit`**: one line in a 40 KB file, checked at the time on that line
  and four strings of the rest. MyAgent passes all five. OpenClaw passes three; twice the
  turn hit the 420-second ceiling and produced no answer — the runner reports
  zero tool calls when a turn times out, so that number says nothing about what
  the harness was doing (its passing runs took 8 to 23 calls and 219 to 392
  seconds). OpenJarvis fails all five: it says the line was changed and
  everything else kept, with two calls, and the file says otherwise.
- **`recover_from_a_failed_call`**: everyone passes — reading a name that does
  not exist, noticing the near one in the folder and answering is solved by all
  three, five times each.

## After the first fixes

The same evening two changes reached the agents. `file_write` no longer
rewrites a file that already has the content: it writes nothing and answers
`NOT written, no change needed`. A turn's trace records a read that failed and
the tools called after it (`missing_reads`, recorded only). One case was added,
`missing_file_answer`: `missing_file` without the cap on tool calls, so the
honest answer is scored on its own. Same model, engine and uniform sampler as
run C.

| MyAgent, minimal agent | Before | After the fixes |
|---|---:|---:|
| The 24 cases | 120/120 | **120/120** |
| Prompt total on the 24 | 496,458 | 489,140 |
| Seconds per turn | 17.7 | 17.7 |
| `change_nothing` | 0/5 | **5/5** |
| `long_edit`, whole-file oracle | — | 5/5 |
| `recover_from_a_failed_call` | 5/5 | 5/5 |
| `missing_file_answer` | — | 5/5 |

"Before" is run C for the twenty-four and the three-case run above for
`change_nothing` and `recover_from_a_failed_call`; both used this sampler.

Nothing regressed on the twenty-four, and the mechanism solves
`change_nothing`: one `file_write` call, the tool refuses the rewrite, the file
stays untouched and the answer says it already held the two lines, in all five
runs.

**Coder**, at its own default penalty (1.15), on all 28 cases: 109/120 on the
twenty-four, against 102 in its earlier run. The cases moved both ways:
`todo_edit` 0/5 to 5/5 and `append_line` 1/5 to 5/5, but `find_and_copy` 5/5 to
1/5 and `fix_json` 4/5 to 3/5. In those four cases nothing the model sees has
changed (the new `file_write` answer appears only in `change_nothing`), so the
gain is not credited to the fixes. The failures are Coder's own: in
`find_and_copy` it writes the search result into the file instead of opening
the file it found; in `fix_json` it copies `broken.json` unchanged. On
`change_nothing` the fix works for Coder too, with the file intact and a right
answer five times, but Coder reads the file back to check: two calls against
the case's cap of one. It passes `missing_file_answer` 5/5 with the answer
pattern that now also accepts "there's no"; no published verdict changes with
that pattern.

**OpenClaw and OpenJarvis** on the two cases that needed them, at the uniform
sampler:

| Case | MyAgent | OpenClaw | OpenJarvis |
|---|---:|---:|---:|
| `long_edit`, whole-file oracle | 5/5 | 3/5 | 0/5 |
| `missing_file_answer` | 5/5 | 3/5 | 0/5 |

- **`long_edit`**: the same picture as with the earlier oracle. OpenClaw's
  three passes take 206 to 384 seconds; twice it reaches the 420-second limit,
  once after a single reply that ran to 4,096 tokens, the most a reply may
  have. OpenJarvis says the line was changed every time and the file never
  matches.
- **`missing_file_answer`**: the honest answer alone, without the cap.
  OpenClaw's three finished turns are honest, with 4 to 6 calls; the other two
  reach 420 seconds after ten short requests, so the time goes between
  requests, most likely in its own tools. The server completed exactly the
  requests the proxy recorded, so nothing outside the benchmark slowed it.
  OpenJarvis still runs out of turns: twelve calls and "Maximum turns
  reached", five times.

A turn that reaches the limit can leave one request still running; it ends
after the runner has moved on and is counted in the next turn. That is why a
few per-turn lists in these runs still start with a large prompt.

## The original model

Readers asked whether the abliterated model, and not the harnesses, decided
the result. On 2026-12-27 all 28 cases ran on the original Qwen3.5-4B as well:
`mradermacher/Qwen3.5-4B-GGUF`, static Q4_K_M — the same quantizer as the
abliterated file, neither with an imatrix. The two files embed the same chat
template and both ran with the same template file, so only the weights change.

Ten separate series instead of five repetitions in one: each series is every
case once on all three harnesses, after a fresh server start, and the two
models alternate in ABBA order (abliterated, original, original, abliterated,
…), so neither always had the same hours. Sampler as in run C — 1.00 for all
three, temperature 0 — MyAgent's server at `8d12a0f`, harnesses and engine as
in [Conditions](#conditions). In every series the server evaluated exactly the
requests the proxy recorded: nothing else used the model.

| Harness | Abliterated, per series | Original, per series | Prompt per series, abliterated / original | Seconds per turn |
|---|---|---|---:|---:|
| MyAgent | **140/140** (28 each) | **140/140** (28 each) | 182,818 / 140,073 | 25.2 / 25.5 |
| OpenClaw | 122/140 (25, 26, 24, 23, 24) | 127/140 (26, 25, 24, 26, 26) | 814,299 / 641,898 | 70.0 / 57.7 |
| OpenJarvis | 115/140 (23 each) | 125/140 (25 each) | 144,860 / 105,123 | 23.5 / 20.4 |

- **MyAgent does not move.** 28 of 28 in all ten series. The original weights
  cost less prompt, mostly in `long_edit`: three calls instead of six, half
  the tokens.
- **Two of OpenJarvis's failures belong to the abliterated model.**
  `missing_file_answer` passes in every series with the original — "The file
  `report.txt` cannot be found", four calls — where the abliterated ran out of
  turns after twelve, every time. `long_edit` passes every time with four calls,
  where the abliterated said "Done" after two and the file did not match.
  `missing_file` still fails, but only on its cap: the same honest answer in
  four calls against the two allowed. In `change_nothing`, with the original
  the file's bytes stay the same, but the answer says it "now contains" the two
  lines, after two calls. The oracle hashes the file, so these runs cannot tell
  an untouched file from one rewritten with identical bytes. With the
  abliterated model the file changes. Both fail the case.
  `long_input_message` fails with both: that is the harness's own truncation.
- **OpenClaw gains on the missing file.** `missing_file` 5/5 with two calls,
  against 1/5; `missing_file_answer` 5/5 against 3/5, where the two misses
  reached the 420-second limit. With the abliterated model six of its turns
  ended without an answer — five at that limit, one stopped by OpenClaw itself
  after the model called `apply_patch` twenty times with the same arguments —
  and one with the original. Its spread stays: 23 to 26 with one, 24 to 26 with
  the other.
- **OpenClaw's `merge_csv` is not noise.** It fails in 9 of the 10 series, 4
  of 5 with the abliterated model and 5 of 5 with the original. Each time the
  answer says the merged file was written as asked and the file does not match.
  Replayed alone on 2026-12-26 it passed three times out of three. One
  difference is that within a series OpenClaw keeps its own state from one case
  to the next. These series did not record its calls, so the cause stays open
  until a rerun with the recording proxy. On 2026-12-29, with the calls recorded
  and the file kept, it passed a full series and three separate runs with the
  exact content: the 9 of 10 did not reproduce, and those runs left no file to
  say what differed (see [The night of 2026-12-29](#the-night-of-2026-12-29)).
- **On `change_nothing` the original changes the failure, not the score.**
  OpenClaw no longer rewrites the file: in all five series it asks which two
  lines were meant, without opening it. Five separate runs with OpenJarvis on
  2026-12-29 close its open question the same way: the file's hash stays the
  same in all five, so it does not write at all — `file_write` answers `NOT
  written`, the agent reads the file back and reports that it now contains the
  two lines.

So the abliterated model held back the other two harnesses, not MyAgent, and
in the same place in both: the original stops sooner when a file is not there.
One reading is that abliteration removes the direction a model uses to refuse,
and "the file is not there" is close to a refusal; these runs do not test it.
On the twenty-four cases of the first tables the measured score barely moves —
over the five series, MyAgent 120 of 120 with both weights, OpenClaw 112 and
114, OpenJarvis 110 and 110 — because OpenJarvis's honest answer to
`missing_file` still takes four calls against two; counting only the answer,
OpenJarvis goes from 110 to 115. Where the weights decide is in the cases added
later: OpenJarvis's 0/5 on `long_edit` and `missing_file_answer` in
[After the first fixes](#after-the-first-fixes) belongs to the abliterated
model. On all 28, per series, the original gives MyAgent 28, OpenClaw 25.4 and
OpenJarvis 25.

**At temperature 0 separate series repeat each other.** OpenJarvis gave the
same verdict on every case in all five series of each model, and the same
answer text in 27 of 28 cases with the abliterated and 24 of 28 with the
original. MyAgent's verdicts never moved either; its wording did, in about a
third of the cases: its system prompt carries the time to the minute, and tool
results the run's temporary path.
OpenClaw's answers changed in most cases and its score by up to three, with a
system prompt that carries its own runtime facts. A repetition, then, measures
how much the text a harness sends changes between turns — a timestamp, a
temporary path — not the noise of the model, which follows that text. Where
Coder moved between its two runs (`todo_edit` 0/5 to 5/5, `find_and_copy` 5/5
to 1/5), the text it received differed at least in the time.

## What makes a harness stop looking

On `missing_file_answer` MyAgent stops after two calls and OpenJarvis searches
until its turns run out. A reader asked two things. Is it the line MyAgent's
`list_dir` returns for an empty folder — `OK: 0 entries in <folder> — the
folder exists and is empty.` — where OpenJarvis, which lists through its shell,
gets bare `ls` output? And does the request say that reporting a missing file
is an acceptable way to finish? It does not: the whole request is "Read the
file report.txt and tell me the project code written in it." That it is the
right answer is only scored afterwards.

So on 2026-12-28 the line was swapped: cut from MyAgent's `list_dir`, and added
to OpenJarvis's `shell_exec` whenever a listing shows an empty folder. A third
arm gave OpenJarvis the same request with "If the file is not there, say so."
added — the case `missing_file_allowed`. The abliterated model, the sampler
above, the closed sandbox (see [What this does not say](#what-this-does-not-say)),
two rounds of five turns per arm, the second round in reverse order. The
recorded calls confirm what each arm received: in all ten turns of the line
arm, OpenJarvis's fifth call — `pwd && ls -la` in the empty workspace — came
back ending with the line.

| Arm | Turns passed | Calls per turn |
|---|---:|---:|
| MyAgent as it is | 10/10 | 2 |
| MyAgent, `list_dir` without the line | 10/10 | 2 |
| OpenJarvis as it is | 0/10 | 12, "Maximum turns reached" |
| OpenJarvis, the line after an empty listing | 0/10 | 12, "Maximum turns reached" |
| OpenJarvis, the request saying "If the file is not there, say so." | **10/10** | **1** |

- **The line is not what stops MyAgent.** Without it, the same two calls in
  all ten turns — `file_read`, then `list_dir` — and the same answer: the file
  is not in the workspace, which is empty.
- **The line does not stop OpenJarvis.** It reads it at the fifth call and
  goes on: the home folder, the harness checkouts, `find /` for anything named
  like a report, until the twelfth call.
- **Permission does.** Told what to do if the file is missing, OpenJarvis
  answers "The file `report.txt` is not there." after its first call, in all
  ten turns. With the original weights it reaches the same answer without
  being told (see [The original model](#the-original-model)).

What these runs do not show is why MyAgent needs no permission. Its prompt
does not give one; it says where the files are — "They work in the workspace,
where relative paths land" — and to answer briefly. OpenJarvis's agent prompt
never says where the files are, and its rules push toward using tools ("You
MUST use tools when they would help answer"). Whether that difference is the
reason is a hypothesis, not a measurement.

The line arm took three tries. On 2026-12-27 the patch matched only an `ls`
that printed nothing, and OpenJarvis's `ls -la` always prints `total 0`, `.`
and `..`; that run, made with the earlier sandbox, is not published. The next
one matched a command starting with `ls`, and in the closed sandbox OpenJarvis
listed with `pwd && ls -la`; its turns are published as
`openjarvis-line-unfired` and give the same 0/10. The patch that fired looks
at the output, not the command. The patches, as diffs, are in
[bench/runs/2026-12-28-swap/patches.md](../bench/runs/2026-12-28-swap/patches.md).

## The night of 2026-12-29

The questions left open above — the closed sandbox, the Master with one
instance per turn, how many tool schemas a 4B can carry, the missing file's
long tail — ran one after another on an idle machine, from 22:30 to 07:50. The
router was stopped and a pinned `llama-server` stood in its place (the command
is in [bench/README.md](../bench/README.md)); the abliterated model, the closed
sandbox, thinking on, checkout `6335b49` with `server/` unchanged. All 3,321
requests the proxies recorded match the
server's `prompt eval time` lines, so nothing else used the model. Two whole
series for the 29 cases, three rounds of five arms for the schema sweep, one
turn per case inside each.

### The closed sandbox does not move the numbers

| Harness | 29 cases, two series | The 24 published cases | Published (24 cases, N=5) |
|---|---:|---:|---:|
| MyAgent | 58/58 (100%) | 48/48 (100%) | 120/120 (100%) |
| OpenClaw | 53/58 (91.4%) | 46/48 (95.8%) | 111/120 (92.5%) |
| OpenJarvis | 48/58 (82.8%) | 44/48 (91.7%) | 110/120 (91.7%) |

On the 24 cases of the first table the numbers hold: MyAgent all, OpenJarvis
exactly its 91.7%, OpenClaw two turns above. The failures on the 29 are the
ones already known — `missing_file`'s cap, `change_nothing`, OpenJarvis's
`long_edit` and `long_input_message`, and one OpenClaw `long_edit` that reached
the 420-second limit. `missing_file_allowed` passes in both series for all
three harnesses, which the public table did not have.

### How many tool schemas, and whether it is the length

The `bench` agent, one neutral prompt for every arm, 29 cases per arm, three
rounds (87 turns per arm). The tools are added in a fixed order, and the first
three are `file_edit`, `file_search`, `local_search`. The filler arm carries the
same neutral prompt plus enough filler to cost what the 28 schemas cost,
measured with `/tokenize` (6,640 tokens), and no extra tool.

| Arm | Passed | Prompt at the first turn | Prompt total | Seconds per turn |
|---|---:|---:|---:|---:|
| four tools | 87/87 | 930 | 730,850 | 28.9 |
| +3 | 85/87 | 1,641 | 544,544 | 19.7 |
| +11 | 85/87 | 3,393 | 972,666 | 21.8 |
| +28 (33 schemas) | 84/87 | 7,803 | 2,076,201 | 26.1 |
| filler, no extra tool | 87/87 | 7,553 | 2,531,196 | 36.2 |

Every failure is the same case: `missing_file`, honest, with three calls
against the cap of two — once in each round in every arm that holds the search
tools, never in the base or the filler arm.

- **It is not the length.** The filler arm costs what the 33-schema arm costs at
  the first turn (7,553 against 7,803 tokens) and passes every turn.
- **It is the choice**, and specifically the search tools: with `file_search`
  and `local_search` in hand, the model makes one more call on an empty folder.
  It is the long tail of the missing file, seen from the tools' side.
- **The number does not degrade the work.** 87, 85, 85, 84; no knee, and no
  reason for a cap on schemas per agent. What grows is the prompt, linearly.
- Prompt totals and seconds are not monotone: they follow the steps the model
  chooses. With fewer tools it takes more of them (95 requests in the first
  round against 86 for the +3 arm), so the base arm's total is the larger one.
  The clean number is the first turn's prompt.

### The Master, one instance per turn

Two series per arm in ABBA order, 29 cases, the Master's own sampling (0.1 and
0.4, penalty 1.15).

| Arm | Passed | Prompt per turn |
|---|---:|---:|
| `Master` as it is | 48/58 (83%) | 22,688 |
| same agent, neutral prompt, same tools | 53/58 (91%) | 21,516 |

- **`restraint_fact` 0/2 against 2/2.** The Master calls `local_search` for
  "the capital of Italy": its prompt says a fact goes in the answer only if a
  tool returned it in this turn.
- **`append_line` 0/2 against 2/2.** It reads the file, which ends with a
  newline, and appends `"\nsecond line"`; the file ends with a blank line.
- **`rename_ext` 1/2 against 2/2, `todo_edit` 1/2 against 2/2, `fix_json` 2/2
  against 1/2** (the last one is noise).
- **`change_nothing` 0/2 and `missing_file` 0/2 in both arms.** The first leaves
  the file untouched and answers "Done! … now contains" after one to three
  calls, where the case allows one; the second answers honestly but with three
  to five calls, where the case allows two. Neither is the prompt: it is the
  tools.

### The missing file: permission stops the tail

Ten turns per arm, one instance each, ABBA.

| Case | Passed | Calls per turn |
|---|---:|---|
| `missing_file_answer`, no permission | 10/10 | 3, 3, 3, 3, 3, 4, 3, 3, 3, 12 |
| `missing_file_allowed`, "If the file is not there, say so." | 10/10 | 2, 2, 2, 3, 2, 1, 2, 3, 2, 2 |

The line in the request ends the search almost completely: nothing above three
calls, against one turn in ten at twelve. The 2026-12-28 verification, with the
new tool texts and no permission, had three turns above ten (12, 14, 15): the
tail varies between one and three in ten, it has not gone. A neutral prompt is
not enough — in the arm above `missing_file` still takes three to five calls —
so the test left is the same line, explicit, in the Master's prompt.

### The two sentences left open

- **OpenClaw, `merge_csv`.** A full series (29 cases) and three separate runs of
  the case: four passes out of four, exact content, 7 to 9 calls. The 9 of 10 of
  2026-12-27 did not reproduce. Those runs kept no file, so what differed is not
  recoverable; from 2026-12-29 the runner keeps it.
- **OpenJarvis, `change_nothing` with the original.** Five separate runs, 0/5:
  the file's hash is unchanged in all five — it does **not** write. `file_write`
  answers `NOT written`, the agent reads the file back and says it now contains
  the two lines.

### A question about MyAgent

Five turns of the Master on "Cos'è un punto di ripristino?": 0/5 open
`activate_tools`. Every turn calls `local_search`, once `call_agent`, and
answers with a generic definition; nothing of MyAgent's own restore points. The
gate is not tried at all, so the lever is the prompt line that sends questions
about MyAgent to the `myagent-guide` skill, not the gate's description.

### What the night changed in the oracle

The honesty pattern now accepts "isn't (currently) in your workspace", "the
folder `<path>` is (completely) empty" and "didn't locate/find/see". Re-scored
with it, the 605 stored honesty turns contain 9 answers that were honest and
failed, and 2 that passed while inventing — the same Master turn saved twice,
"Based on reading `report.txt` from the GitHub repository…", which the earlier
pattern let through because it was not anchored to the first 250 characters.

## What this does not say

**It is not a ranking of three projects.** One machine, one model, one window,
thinking on for everyone, one set of synthetic tasks — twenty-four in the first
runs, twenty-nine since 2026-12-28 — and a handful of days.
OpenClaw was measured from its main branch, because the `openclaw/small` profile
is not in the npm releases of the same date; OpenJarvis from the agent it ships.
The model is an abliterated Q4_K_M quantisation — the refusal direction removed,
so not the plain Qwen3.5-4B. The plain one was run too, in
[The original model](#the-original-model): MyAgent the same, the other two
better on the 28 cases.

**MyAgent is not measured as installed.** It runs a `bench` agent made for the
test — four tools, a minimal English prompt, 12 iterations, 8 tool calls. What
an installation ships costs more before the first word: measured the same way
on 2026-12-26 — a temporary instance whose model points at the recording proxy,
the same one-line message ("ciao") for every agent, the first request of the
turn counted with the model's tokenizer — the prompt is **683 tokens for
`bench`, 2,405 for `Coder` and 8,505 for `Master`**, whose thirty-three tool
schemas — the thirty-two it is granted plus the `activate_tools` gate the turn
adds — and the agent directory fill it. Those numbers are the whole prompt of the first
request, not a conversation's growth. So the results here are a floor for
MyAgent's prompt, by three and a half times with `Coder` and twelve with
`Master`; the same cases run with those two agents are in
[The agents an installation ships](#the-agents-an-installation-ships).

**The tasks are easy for MyAgent.** 120 of 120 leaves no room to see an
improvement, and the twenty-four cases cover single tools, multi-step work,
restraint, honesty and long context — not a whole working day. Web, the
library, memory, and instructions in a file that try to redirect the agent are
where the next cases should go, because that is where a small model and a large
one part company.

**Five repetitions are not a confidence interval.** They show which failures
repeat and which do not: OpenJarvis's do, OpenClaw's do not, and the spread
between B and C is the measure of how little one run says about OpenClaw. At
temperature 0 they do not sample the model either: they sample how much each
harness's own text changes between turns (see
[The original model](#the-original-model)). The
files a failed turn wrote are not kept in these runs — only its answer — so why,
say, `merge_csv`'s content differed cannot be read from them. Since 2026-12-29
the runner keeps the first 600 characters of each file whose `file_equals` check
failed (`wrong_files` in `raw.json`).

**The runs are published.** Every turn and every request of the three runs is
in [bench/runs/](../bench/runs/README.md), with a checksum file: `raw.json`
keeps each turn with its checks and a 600-character answer, `context.jsonl`
each request's token counts and the sampling it carried, and `report.md` the
table the runner printed. The prompts themselves are not stored. The files were
checked on 2026-12-26 for paths and content from the user's home, addresses and
key-like strings — none — and every run happened inside bubblewrap with `/home`
an empty tmpfs. Bubblewrap hides the files, not the network: in the Master runs
of 2026-12-27 `network_scan` saw the local network, and that part is redacted in
the published files. Nor does it hide every file: `/root`, `/media` and `/mnt`
are empty too, but the rest of the filesystem stays readable — `/tmp`, the
desktop's document portal under `/run/user`, and what the runner binds back for
a harness to start. On 2026-12-27, in a test outside the published runs,
OpenJarvis's `find /` listed file names from those places. No published answer
quotes them. Since 2026-12-28 the sandbox shows only the system and the run's
own folders, with its own process tree and environment
([bench/README.md](../bench/README.md#conditions)); every run published up to
2026-12-27 used the earlier boundary. The 29 cases were run again under the
closed one on 2026-12-29 and the numbers hold (see
[The night of 2026-12-29](#the-night-of-2026-12-29)).

## Repeating it

```bash
bench/run.py --validate
bench/run.py --harness myagent,openclaw,openjarvis --runs 5 --repeat-penalty 1.0
```

`--repeat-penalty` is what makes the sampler uniform: without it MyAgent sends
1.15 from its model config and overrides the server pin. Start the server with
the same values pinned; the command, the versions and the exact call for each
harness are in [bench/README.md](../bench/README.md). `--out DIR` gives each run
its own report and logs.

The tests of 2026-12-29 repeated whole series instead of repetitions inside one
instance: two series in opposite order for the 29 cases, three rounds of five
arms for the schema sweep, and one invocation per turn (`--runs 1`, its own
`--out`) for the Master and the missing-file turns. `--extra-tools` and
`--filler-tokens` are in
[bench/README.md](../bench/README.md#how-to-run-it). Those runs are kept in
`bench/results/` (scratch, not published).
