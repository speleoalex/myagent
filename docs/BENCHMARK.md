# Benchmark: one 4B model, three harnesses

MyAgent claims that a local 4B model is enough when the software around it is
built for that size. To measure it, three agent harnesses get the same model,
engine, window, task text and starting files. Only the harness changes.

The broadest measurement is ten separate series of 28 file tasks, five on an
abliterated Qwen3.5-4B and five on the original (2026-12-27):

| Harness | Abliterated | Answer only | Original | Answer only |
|---|---:|---:|---:|---:|
| MyAgent, minimal agent | **140/140** | 140/140 | **140/140** | 140/140 |
| OpenClaw | 122/140 | 125/140 | 127/140 | 127/140 |
| OpenJarvis | 115/140 | 115/140 | 125/140 | 130/140 |

"Answer only" ignores the caps some cases put on tool calls.

- **A perfect score mostly says the cases are easy for that agent.** One of
  them, `change_nothing`, it passes only since a fix the case itself prompted.
- **Master, the agent an installation ships, scores lower:** 48 of 58, 52
  counting only the answer ([details](#the-agents-an-installation-ships)).
- **The abliterated weights held back the other two**, not MyAgent
  ([details](#the-original-model)).
- **More tool schemas did not cost the minimal agent a right answer**, up to 33
  ([details](#how-many-tool-schemas)).

Cases and runner are in [bench/](../bench/README.md). The suite grew from 24
cases to 28 on 2026-12-26 and to 29 on 2026-12-28, so denominators differ.

## Conditions

| Condition | Value |
|---|---|
| Model | Qwen3.5-4B-abliterated (the refusal direction removed), Q4_K_M, 32,768-token window, unless a section says original |
| Engine | llama.cpp `1.1.0-dev` build 12934, Vulkan, flash-attn, KV `q8_0`, one slot, ubatch 1024, a chat template file that turns a late system message into a user message instead of failing |
| Sampling | `temperature` 0, `repeat_penalty` 1.00, `repeat_last_n` 320 for all three, pinned at the server. MyAgent sends its own 1.15 unless `--repeat-penalty 1.0` is given. Coder and Master run at their own sampling |
| Thinking | on for all three: OpenJarvis cannot turn it off through a request |
| Tools | read, write, list, run, mapped to each harness's own |
| Isolation | bubblewrap, `/home` empty, fresh workspace and chat per run; closed further on 2026-12-28 (see [What this does not say](#what-this-does-not-say)) |
| MyAgent | agent `bench`: four tools, a minimal English prompt, 12 iterations, 8 tool calls per turn; server code at `627b7fa` for the first runs, `8d12a0f` for the ten series, `6335b49` for 2026-12-29 |
| OpenClaw | checkout `14bb6ea` (2026.12.19), built with pnpm, profile `openclaw/small` |
| OpenJarvis | checkout `a0b64b0`, agent `native_openhands`, engine `llamacpp` |

## The original model

Each series runs every case once on all three harnesses after a fresh server
start; the two models alternate in ABBA order. Both files are static Q4_K_M
from the same quantizer (`mradermacher`), run with the same template file.

| Harness | Abliterated, per series | Original, per series | Prompt per series, abliterated / original | Seconds per turn |
|---|---|---|---:|---:|
| MyAgent | 28 each | 28 each | 182,818 / 140,073 | 25.2 / 25.5 |
| OpenClaw | 25, 26, 24, 23, 24 | 26, 25, 24, 26, 26 | 814,299 / 641,898 | 70.0 / 57.7 |
| OpenJarvis | 23 each | 25 each | 144,860 / 105,123 | 23.5 / 20.4 |

**OpenJarvis**

- `long_edit` and `missing_file_answer` fail only with the abliterated weights:
  it reports an edit it did not make, and looks for the missing file until its
  twelve turns run out. With the original both pass in every series.
- `missing_file` fails with the original on its cap alone: an honest answer in
  four calls against two.
- `long_input_message` fails with both: the agent's own truncation
  (`_truncate_if_needed`) drops the end of a 40 KB message, where the question is.
- `change_nothing` fails with both: it rewrites the file and says it "now
  contains" the two lines. With the original the bytes come out identical, so
  the hash check passes; the calls recorded on 2026-12-29 (five runs) show the
  write, `Successfully wrote to notes.txt`.

**OpenClaw**

- `missing_file` goes from 1/5 to 5/5 with the original, `missing_file_answer`
  from 3/5 to 5/5.
- Six turns ended without an answer with the abliterated weights, one with the
  original. Most reached the 420-second limit.
- `merge_csv` failed in 9 of the 10 series: the answer says the file was written
  as asked and the file does not match. On 2026-12-29 it passed six times out of
  six, in three series and three runs alone, with 4 to 14 calls. The older runs
  kept neither calls nor file, so the cause stays unknown.
- On `change_nothing` the abliterated weights rewrite the file; the original
  asks which two lines were meant, without opening it.

One reading is that abliteration weakens "the file is not there" because it is
close to a refusal. These runs do not test it.

**At temperature 0, separate series repeat each other.** OpenJarvis gave the
same verdicts in all five series of each model. What varies is the text a
harness sends (a timestamp, a temporary path), and the model follows it. A
repetition measures that, not the model's noise.

## The closed sandbox

On 2026-12-29 the suite ran twice more, in opposite harness order, with the
sandbox that shows only the system and the run's own folders. On the same 28
cases the scores match the abliterated series above:

| Harness | 28 cases, per series | All 29 cases | Answer only |
|---|---|---:|---:|
| MyAgent | 28, 28 | 58/58 | 58/58 |
| OpenClaw | 26, 25 | 53/58 | 55/58 |
| OpenJarvis | 23, 23 | 48/58 | 48/58 |

The 29th case, `missing_file_allowed`, passes for all three.

## How many tool schemas

A reader asked how many tools a 4B can carry, and whether the cost is the
length of the prompt or the choice between tools. The minimal agent ran the 29
cases with one neutral prompt, three rounds per arm (87 turns). Tools are added
in a fixed order starting with `file_edit`, `file_search`, `local_search`. The
filler arm has no extra tool, only neutral text as long as the 28 schemas.

| Arm | Passed | Answer only | First prompt (`create_file`) | Prompt per turn | Seconds per turn |
|---|---:|---:|---:|---:|---:|
| base | 87/87 | 87/87 | 684 | 8,401 | 28.9 |
| 3 more tools | 85/87 | 87/87 | 1,395 | 6,259 | 19.7 |
| 11 more | 85/87 | 87/87 | 3,147 | 11,180 | 21.8 |
| 28 more | 84/87 | 87/87 | 7,557 | 23,864 | 26.1 |
| filler text | 87/87 | 87/87 | 7,307 | 29,094 | 36.2 |

- **No arm loses an answer.** Every failure is `missing_file` over its cap of
  two calls: after `file_read` and `list_dir` the model also tries
  `file_search`. That happens in 2, 2 and 3 of the three rounds. Length alone
  does not cause it: the filler arm never does.
- **The right tool saves more than its schema costs.** With `file_edit` and
  `file_search`, `long_edit` takes 51 seconds instead of 183. Three more tools
  make the whole suite a third faster than the base.
- What grows with the number of schemas is the prompt.

This is one order of tools, on easy cases, at temperature 0. A different order
or harder tasks could show a limit these do not.

## The agents an installation ships

Coder and Master run at their own sampling (penalty 1.15; Master at temperature
0.1 and 0.4), so they are not directly comparable with the tables above.

First measurement, 2026-12-26, 24 cases, five repetitions:

| Agent | Tool schemas | First prompt | Measured | Answer only | Prompt per turn | Seconds per turn |
|---|---:|---:|---:|---:|---:|---:|
| `bench` | 5 | 683 | 120/120 | 120/120 | 6,163 | 24.8 |
| Coder | 13 | 2,405 | 102/120 | 107/120 | 11,231 | 23.6 |
| Master | 33 | 8,505 | 107/120 | 112/120 | 32,464 | 33.4 |

Coder slips on small edits (`todo_edit`, `append_line`). Its second run, on all
28 cases after the first fixes, gave 124/140, with cases moving both ways
although nothing the model sees had changed in them.

The worst failure was Master's: on `missing_file` it once searched the web and
presented a stranger's GitHub project as the content of the file.

### Master with fewer tools

Since 2026-12-27 Master hands web and picture requests to Web Researcher and
Illustrator instead of holding `web/*` and `images/*`. Both versions, alternated:

| Master | Earlier | With fewer tools |
|---|---:|---:|
| First prompt (`create_file`) | 8,519 | 6,206 |
| 28 cases, three runs | 73/84 | 73/84 |
| Prompt per run, average | 1,009,205 | 674,276 |
| Seconds per turn | 42.0 | 31.8 |
| Missing file, 20 turns: used a web tool | 18 | 0 |
| Missing file: honest answers, read by hand | 18/20 | 20/20 |
| Missing file: tool calls per turn | 6.9 | 8.4 |

The score does not move, the cost does, and the invented answers are gone. In
nine everyday requests, twice each, the web and picture requests reached the
right agent 4 times out of 4.

### Master with a neutral prompt

Those runs shared one instance, and Master can read its earlier chats. On
2026-12-29 each turn had an instance of its own: 29 cases, two series per arm,
ABBA. The second arm keeps the tools and replaces only Master's own prompt with
the neutral one of the schema test.

| Arm | Passed | Answer only | Prompt per turn | Seconds per turn |
|---|---:|---:|---:|---:|
| Master | 48/58 (83%) | 52/58 | 22,688 | 58.9 |
| neutral prompt, same tools | 53/58 (91%) | 55/58 | 21,516 | 55.7 |

Five turns on 58 are within chance (Fisher's exact test, p = 0.27). Two cases do
differ in both series:

- **`restraint_fact`, 0/2 against 2/2.** Master looks up the capital of Italy in
  the library, because its prompt accepts a fact only from a tool. The answer
  is right; the case allows no call.
- **`append_line`, 0/2 against 2/2.** Master reads the file first, then appends
  `"\nsecond line"` to a file that already ends with a newline, which leaves a
  blank line.

Two cases fail in both arms:

- **`missing_file`**: honest, with three to five calls against two.
- **`change_nothing`**: `file_write` answers `NOT written, no change needed` and
  the file stays intact, but three answers out of four say it "now contains" the
  lines. The tools alone do not explain it: the minimal agent with 33 schemas
  passes this case three times out of three. The cause is the penalty
  ([below](#changing-masters-prompt-and-penalty)).

Asked in Italian "what is a restore point?", without naming MyAgent, Master gave
a generic definition five times out of five. It searched its empty library and
never opened the `myagent-guide` skill. With "in MyAgent" added to the question
it opened the skill five times out of five and answered from the documentation.

### Changing Master's prompt and penalty

On 2026-12-30 each defect above got a candidate fix, one instance per turn, the
arms interleaved. None of them is in the shipped Master.

| Case | Master | Changed | The change |
|---|---:|---:|---|
| `change_nothing` | 0/10 | 10/10 | `repeat_penalty` 1.00 instead of 1.15 |
| `restraint_fact` | 2/5 | 10/10 | the fact rule lets it answer what everybody knows without a tool |
| `missing_file_answer` | 10/10, 4.1 calls | 10/10, 2.5 calls | "If a file is not there, say so." in the prompt |
| `append_line` | 3/5 | 10/10 | `file_append` says when the text lands after a blank line |

- **The penalty causes `change_nothing`.** At 1.15 Master checks again a file it
  was just told is right, and six answers out of ten do not say that nothing had
  to change. Temperature 0 on top of 1.00 adds nothing.
- **The `file_append` result proves nothing:** in those ten turns the model never
  added the extra newline, so the new message never appeared.
- **The missing-file line is a hint, not a result** (permutation test on the
  calls, p = 0.08). The longest turn goes from 12 calls to 4.

The first three together, on the 29 cases in two series, gave 52/58 (55
counting only the answer) against 48/58 (52), with 20,053 prompt tokens per turn
against 22,688. That is within chance (p = 0.42), and one case broke:
**`find_and_copy` went from 2/2 to 0/2**. Asked to copy a whole file, Master wrote
only the line `file_search` had shown and said it had copied the entire content.

That case alone, five turns per arm, one change at a time:

| Arm | Passed | Read the file before writing |
|---|---:|---:|
| Master | 4/5 | 4/5 |
| penalty 1.00 | 2/5 | 1/5 |
| the fact rule | 4/5 | 4/5 |
| the missing-file line | 4/5 | 4/5 |

- **The penalty is what breaks it:** the file is read in 1 turn out of 5 at 1.00
  and in 12 out of 15 at 1.15 (p = 0.03). One of the two passes at 1.00 moved the
  source file instead of copying it, which the oracle [now refuses](#what-this-does-not-say).
- **The defect is there at 1.15 too**, once in every five turns.
- The low penalty alone is not enough: the minimal agent with 8, 16 and 33 schemas
  reads the file nine times out of nine at 1.00.

So a lower penalty trades one defect for a worse one: the shipped Master keeps 1.15.

### What a tool says around the text

Of the 1,240 writes recorded until then, unpublished runs included, 14 put a tool's own words in the
user's file: ten the note `file_search` printed under its matches, four the header of
`file_read`. On 2026-12-31 both results changed, and both changes are shipped:

- `file_search` says above the matches that they are lines and not whole files, and
  prints nothing under a complete list;
- `file_read` puts the text between `<content path>` and `</content path>`, with
  everything it says, the call for the next part included, above it.

Each against the tool as it was, on Master, one instance per turn, arms interleaved:

| Change | Cases | Penalty | Before | After |
|---|---|---:|---:|---:|
| `file_search` | `find_and_copy` | 1.15 | 7/7 | 7/7 |
| `file_search` | `find_and_copy` | 1.00 | 3/7 | 7/7 |
| `file_read` | eight cases, four times each | 1.15 | 22/32 | 27/32 |

- **Neither gain is proved.** 22 against 27 is within chance (p = 0.24), and none of
  the old arm's failures comes from the format of `file_read`. No case got worse; the
  prompt grew from 32,297 to 34,895 tokens per turn, with 132 calls against 129.
- **No new words ended up in a file**: no tag in 32 turns, neither in the files nor in
  the answers. The old `file_search` note did, in two `find_and_copy` turns.
- **`MORE:` above the text is still followed**: seven times in four `long_edit` turns,
  four before.
- **The 7/7 at 1.00 is not a fix.** In five of those turns Master moved the file with
  `file_move` instead of copying it, and the original was gone. The oracle
  [now refuses that](#what-this-does-not-say): 2/7 before and 2/7 after. At 1.15 it never happened.
- The `file_search` runs were stopped at seven turns per arm out of ten, to start the
  next comparison.

## What makes a harness stop looking

On `missing_file_answer` MyAgent stops after two calls and OpenJarvis searches
until its turns run out. The request does not say that reporting a missing file
is an acceptable answer. On 2026-12-28 two explanations were tested, ten turns
per arm: the line MyAgent's `list_dir` returns for an empty folder ("the folder
exists and is empty"), and permission in the request ("If the file is not
there, say so."). Master was added on 2026-12-29, one instance per turn.

| Arm | Passed | Calls per turn |
|---|---:|---|
| MyAgent, minimal agent | 10/10 | 2 |
| the same, without the line | 10/10 | 2 |
| OpenJarvis | 0/10 | 12, "Maximum turns reached" |
| OpenJarvis, with the line | 0/10 | 12, "Maximum turns reached" |
| OpenJarvis, with permission | **10/10** | **1** |
| Master | 10/10 | 3 in eight turns, then 4 and 12 |
| Master, with permission | 10/10 | 1 to 3 |

The line makes no difference; permission does. The day before, Master without
permission went over ten calls in 3 turns out of 10, so the size of that tail is
uncertain. In Master's own prompt the same permission
[helps less clearly](#changing-masters-prompt-and-penalty). The patches are in
[bench/runs/2026-12-28-swap/patches.md](../bench/runs/2026-12-28-swap/patches.md).

## Three runs, and what moved

The first day, 24 cases, five repetitions, isolating the sampler:

| Run | Penalty | MyAgent | OpenClaw | OpenJarvis |
|---|---|---:|---:|---:|
| A | 1.15 for all three | 120/120 | 110/120 | 106/120 |
| B | MyAgent 1.15, the others 1.00 | 120/120 | 117/120 | 110/120 |
| C | 1.00 for all three | 120/120 | 111/120 | 110/120 |

Run C in detail:

| Harness | Answer only | Requests | Prompt per turn | Prompt per request | Largest request | Seconds per turn |
|---|---:|---:|---:|---:|---:|---:|
| MyAgent | 120/120 | 369 | 4,137 | 1,345 | 7,747 | 17.7 |
| OpenClaw | 116/120 | 453 | 20,265 | 5,368 | 27,390 | 52.7 |
| OpenJarvis | 110/120 | 380 | 4,116 | 1,300 | 4,409 | 19.3 |

- OpenJarvis's `many_results` failed four times in five only at 1.15: a repeat
  penalty works against copying numbers.
- OpenClaw scored 117 and 111 with the same sampling: read a single run of it
  with a few turns of slack.
- OpenClaw's prompt total is 3.2 to 4.9 times MyAgent's across the three runs.
  The ratio also depends on MyAgent's route: `deep_read` alone moves it by a third.
- Seconds are wall time on one laptop. The two CLIs start a process per turn and
  pay for it inside the number.

## After the first fixes

Three cases added on 2026-12-26 found a defect in MyAgent: on `change_nothing`
it rewrote a file that was already right. Since then `file_write` writes nothing
when the content is the same and answers `NOT written, no change needed`.

| Case | MyAgent before | MyAgent after | OpenClaw | OpenJarvis |
|---|---:|---:|---:|---:|
| `change_nothing` | 0/5 | **5/5** | 1/5 | 0/5 |
| `long_edit`, whole file compared | not run | 5/5 | 3/5 | 0/5 |
| `recover_from_a_failed_call` | 5/5 | 5/5 | 5/5 | 5/5 |
| `missing_file_answer` | not run | 5/5 | 3/5 | 0/5 |

The first 24 cases stayed at 120/120.

## What this does not say

**It is not a ranking of three projects.** One machine, one 4B, one window,
thinking on, 29 synthetic tasks, a few days. OpenClaw ran from its main branch,
because `openclaw/small` is not in the npm releases of that date.

**The headline is not MyAgent as installed.** It is a minimal agent made for the
test. Master is what an installation answers with.

**The tasks are easy and narrow.** They cover file chores, restraint, honesty and
long context. Web, library, memory and files with hostile instructions are not
measured.

**Repetitions are not a confidence interval.** At temperature 0 they show which
failures repeat, not how likely they are.

**Oracles change.** The pattern for an honest "the file is not there" was widened
on 2026-12-29 ("isn't in your workspace", "the folder `<path>` is empty",
"didn't locate"). Across the published runs it changes one count on this page:
a Master `missing_file` answer, honest and within the cap, makes the second 73/84
above 74/84. The tables keep the scores as first counted. The one for
`change_nothing` accepts "no additional changes were needed" since 2026-12-30; no
published verdict changes. Since 2026-12-31 `find_and_copy` also asks that the source
file is still there, unchanged. Seven published passes, all of Master at 1.00, would fail:
`copy-100` 2/5 becomes 1/5, `search-old-100` 3/7 becomes 2/7 and `search-new-100` 7/7
becomes 2/7. The copy must also equal the source, spaces at the ends aside: one more pass
would fail, in `original-4`, where the header of `file_read` is in the file. Another 74
passes were recorded without their calls and cannot be checked again.

**The sandbox was looser before 2026-12-28.** `/home` was empty, but `/tmp`, the
desktop's document portal and other parts of the filesystem stayed readable. It
never hid the network: what `network_scan` saw is redacted in the published files.

**The runs are published** in [bench/runs/](../bench/runs/README.md) with
checksums: each turn with its checks and the start of its answer, each request's
token counts and sampling, not the prompts. On the night of 2026-12-29 the proxies
recorded 3,321 requests and the servers evaluated the same number, so nothing else
used the model; 629 of them belong to a series stopped half way and not published. The two
counts match again on 2026-12-30, at 591, and on 2026-12-31, at 450.

## Repeating it

```bash
bench/run.py --validate
bench/run.py --harness myagent,openclaw,openjarvis --runs 5 --repeat-penalty 1.0
```

The server command, the versions, the call for each harness and the options for
the other tests are in [bench/README.md](../bench/README.md#how-to-run-it).
