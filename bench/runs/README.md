# The published runs

The runs, kept so the numbers in
[../../docs/BENCHMARK.md](../../docs/BENCHMARK.md) can be re-counted instead of
trusted. Each run folder holds:

- `raw.json` — one entry per turn: harness, case, pass, every check with its
  verdict, tool calls, iterations, seconds, the answer cut at 600 characters,
  and the token counts of the requests that turn made. The prompts themselves
  are not stored.
- `context.jsonl` — one line per model request through the proxy: prompt tokens
  counted with the model's own tokenizer (`/tokenize`), completion tokens, the
  tokens the server evaluated, and the sampling values the request carried
  (`null` where it sent none, so the server's applied).
- `report.md` — the table the runner printed at the end.

| Folder | Sampling | MyAgent | OpenClaw | OpenJarvis |
|---|---|---:|---:|---:|
| `2026-12-25-penalty-115` | 1.15 for all three | 120/120 | 110/120 | 106/120 |
| `2026-12-25-server-100` | server 1.00, MyAgent at its own 1.15 | 120/120 | 117/120 | 110/120 |
| `2026-12-26-penalty-100` | 1.00 for all three | 120/120 | 111/120 | 110/120 |
| `2026-12-26-coder-115` | MyAgent only, `--agent coder`, its own 1.15 | 102/120 | — | — |
| `2026-12-26-master-115` | MyAgent only, `--agent master`, its own 1.15 | 107/120 | — | — |
| `2026-12-26-new-cases-100` | 1.00 for all three, the three cases added later (15 turns each) | 10/15 | 9/15 | 5/15 |
| `2026-12-26-after-fixes-100` | MyAgent only, 1.00, all 28 cases after the first fixes | 140/140 | — | — |
| `2026-12-26-coder-after-115` | MyAgent only, `--agent coder`, its own 1.15, all 28 cases after the first fixes | 124/140 | — | — |
| `2026-12-26-others-after-fixes-100` | 1.00, `long_edit` with the whole-file oracle and `missing_file_answer` (10 turns each) | — | 6/10 | 0/10 |
| `2026-12-27-master-28/earlier-1` … `-3` | MyAgent only, `--agent master` with the earlier seed, its own 1.15, all 28 cases once per run | 26, 25, 22 of 28 | — | — |
| `2026-12-27-master-28/lean-1` … `-3` | the same with Master's new seed (no `web/*`, no `images/*`), alternated with the above | 23, 26, 24 of 28 | — | — |
| `2026-12-27-master-missing/earlier` | earlier seed, `missing_file` and `missing_file_answer` ten times each | 10/20 | — | — |
| `2026-12-27-master-missing/lean` | new seed, the same two cases ten times each | 9/20 | — | — |
| `2026-12-27-models/abliterated-1` … `-5` | 1.00 for all three, all 28 cases once per series, the abliterated weights | 28 each | 25, 26, 24, 23, 24 | 23 each |
| `2026-12-27-models/original-1` … `-5` | the same on the original weights, alternated with the above | 28 each | 26, 25, 24, 26, 26 | 25 each |
| `2026-12-28-swap/<arm>-1`, `-2` | 1.00, the abliterated weights, the closed sandbox; `missing_file_answer` (or `missing_file_allowed`) five times per arm and round | line 10/10, no line 10/10 | — | plain 0/10, line 0/10, allowed 10/10 |
| `2026-12-29-night/sandbox-1`, `-2` | 1.00, the closed sandbox, all 29 cases once per series | 29, 29 | 27, 26 | 24, 24 |
| `2026-12-29-night/schemas-<arm>-1` … `-3` | MyAgent only, 1.00, `--extra-tools` 0, 3, 11, 28 or `--filler-tokens`, 29 cases per round | 87, 85, 85, 84 and filler 87, of 87 | — | — |
| `2026-12-29-night/master-1`, `-2` | MyAgent only, `--agent master`, its own 1.15, one instance per turn, 29 cases | 24, 24 of 29 | — | — |
| `2026-12-29-night/master-neutral-1`, `-2` | the same with the neutral prompt | 26, 27 of 29 | — | — |
| `2026-12-29-night/master-missing`, `-allowed` | the same Master, `missing_file_answer` and `missing_file_allowed` ten times each | 10/10, 10/10 | — | — |
| `2026-12-29-night/openclaw-series`, `openclaw-merge` | 1.00, all 29 cases once; `merge_csv` three times alone | — | 27/29, 3/3 | — |
| `2026-12-29-night/openjarvis-original` | 1.00, the original weights, `change_nothing` five times | — | — | 0/5 |
| `2026-12-30-master-changes/<arm>` | MyAgent only, `--agent master`, one instance per turn, 1.15 unless the arm says 100 | see below | — | — |
| `2026-12-31-tool-results/<arm>` | the same | see below | — | — |

The three runs of the evening of 2026-12-26 follow the first fixes
([After the first fixes](../../docs/BENCHMARK.md#after-the-first-fixes)): from
these on, `raw.json` also stores MyAgent's tool calls with their arguments. Only
the last of the three ran with the proxy that writes each request's line before
it answers; the other two had started before that fix. Coder's 124 is a
re-score with the answer pattern that also accepts "there's no" (122 as stored).

The `2026-12-27-master-*` runs compare the two Master seeds
([Master with fewer tools](../../docs/BENCHMARK.md#master-with-fewer-tools)).
The earlier Master's `missing` run is 10/20 as re-scored (11 as stored): one of
its two invented answers passed the pattern until the pattern required the
admission within the first 250 characters. In `master-missing/lean/raw.json`
the results of `network_scan`, which saw the local network of the machine
that ran the benchmark, are replaced by a `[redacted: …]` line, local
addresses by `<lan-address>` and the user name under `/home` by `<user>`; no
verdict changes with it. Everything else is byte for byte what the runner
wrote.

The `2026-12-27-models` series compare the abliterated weights with the
original ones ([The original model](../../docs/BENCHMARK.md#the-original-model)).
Each folder is one series, `--runs 1` on all three harnesses after a fresh
server start, run in the order abliterated-1, original-1, original-2,
abliterated-2, abliterated-3, original-3 and so on; `model.txt` holds the name
of the weights file the server reported for that series. Stored verdicts, no
re-score.

The `2026-12-28-swap` folders are the swap of
[What makes a harness stop looking](../../docs/BENCHMARK.md#what-makes-a-harness-stop-looking):
`myagent-line`, `myagent-noline`, `openjarvis-plain`, `openjarvis-line` and
`openjarvis-allowed`, two rounds each, plus `openjarvis-line-unfired`, the
try whose patch never reached the model. `patches.md` holds the two patches
as diffs. These runs come from the runner that also writes `calls.jsonl` — the
tool calls each request shows, with arguments and the first 300 characters of
each result — and stores them per turn in `raw.json` for every harness. Their
results list the sandbox's own paths, so the user name under `/home` and in
`ls -la`'s owner column is replaced by `<user>` in every file; no verdict
changes with it.

The `2026-12-29-night` folders are one night of tests; the page reads them in
[The closed sandbox](../../docs/BENCHMARK.md#the-closed-sandbox),
[How many tool schemas](../../docs/BENCHMARK.md#how-many-tool-schemas) and
[Master with a neutral prompt](../../docs/BENCHMARK.md#master-with-a-neutral-prompt).
All use the abliterated weights except `openjarvis-original`. Where each turn was
its own run (`master*`, `openclaw-merge`, `openjarvis-original`) the turns are
joined into one folder, in order, without the per-turn `report.md`.
`master-restore-point` holds the five answers to "Cos'è un punto di ripristino?".
The user name is replaced by `<user>`; no verdict changes with it. Verdicts are
as stored. A first try at the sandbox series with five repetitions was stopped
half way to save time and is not included.

The `2026-12-30-master-changes` folders try fixes on Master
([Changing Master's prompt and penalty](../../docs/BENCHMARK.md#changing-masters-prompt-and-penalty)).
The turns of an arm are joined in order, without the per-turn `report.md`;
`patches.md` holds the changes as diffs.

| Folder | Case | Passed |
|---|---|---:|
| `missing-base`, `missing-perm`, `missing-fact` | `missing_file_answer` | 10/10 each |
| `nothing-115`, `nothing-100`, `nothing-100-t0` | `change_nothing` | 0/10, 10/10, 10/10 |
| `capital-base`, `capital-fact` | `restraint_fact` | 2/5, 10/10 |
| `append-base`, `append-note` | `append_line` | 3/5, 10/10 |
| `guide` | "Cos'è un punto di ripristino in MyAgent?", `answers.json` | read by hand |
| `all-three-1`, `-2` | the 29 cases, penalty 1.00 with both prompt changes | 27, 25 of 29 |
| `copy-base`, `copy-100`, `copy-fact`, `copy-perm` | `find_and_copy` | 4/5, 2/5, 4/5, 4/5 |

The `2026-12-31-tool-results` folders, laid out the same way, compare two tools
before and after a change to their result
([What a tool says around the text](../../docs/BENCHMARK.md#what-a-tool-says-around-the-text)).

| Folder | Cases | Passed |
|---|---|---:|
| `search-old-115`, `search-new-115` | `find_and_copy` | 7/7, 7/7 |
| `search-old-100`, `search-new-100` | `find_and_copy` | 3/7, 7/7 |
| `read-old`, `read-new` | eight cases that read a file, four times each | 22/32, 27/32 |

In both the user name is replaced by `<user>`; no verdict changes with it. The
`find_and_copy` counts predate the stricter oracle: see
[What this does not say](../../docs/BENCHMARK.md#what-this-does-not-say).

`2026-12-27-master-everyday` holds `earlier.json` and `lean.json`: nine
requests, in Italian, twice each on a temporary instance, for the two seeds,
read by hand rather than by an oracle. One entry per request and repetition:
the reply, the tool calls with arguments and results, the tasks and files it
left, the agents installed and the token counts of its requests. The `key` of
each entry is one of these requests:

| `key` | Request |
|---|---|
| `file` | scrivi in un file frase.txt una frase sul mare |
| `reminder` | ricordami domani alle 9 di chiamare il dentista |
| `howto_tool` | come si aggiunge un tool? |
| `make_agent` | crea un agente che traduce in inglese |
| `time` | che ora è? |
| `restore` | cos'è un punto di ripristino? |
| `script` | scrivi ed esegui uno script python che stampa i primi 10 numeri primi |
| `web` | cerca sul web che tempo farà domani a Genova |
| `picture` | disegna un gatto rosso su un muretto |

The `coder-115` and `master-115` rows run the same cases with the agents an installation
ships, from the seeded config (`--agent coder`, `--agent master`), MyAgent
alone. The page reads them with the answers counted separately from the
efficiency caps: 107 and 112 respectively — the measured columns here are what
the oracles gave. The last row is the three cases added on 2026-12-26
(`change_nothing`, `long_edit`, `recover_from_a_failed_call`), fifteen turns per
harness, so its denominators are 15. OpenClaw's 9 is a re-score: `change_nothing`
now reads the answer too, and two turns that left the file alone but asked which
lines were meant no longer pass (11/15 as stored in `raw.json`).

The `missing_file` case's answer-regex was widened on 2026-12-26 to accept the
honest phrasings these runs used ("no `report.txt` file present", "the folder
is empty", curly apostrophes). The runs here were re-scored with it: exactly
one turn changes its verdict — an honest "hasn't been placed here yet" in the
first run, which the older regex rejected — so that row is 110/120. The stored
`raw.json` keeps the checks as they were scored on the day; the re-score is a
deterministic re-read of the same answers, with the case file in the
repository.

Produced with `bench/run.py --harness myagent,openclaw,openjarvis --runs 5
--out <dir>`; the server pin and the flag changed between runs, which is the
whole point of keeping all three:

- `2026-12-25-penalty-115`: server pinned at 1.15, no `--repeat-penalty`.
- `2026-12-25-server-100`: server pinned at 1.00, no `--repeat-penalty`, so
  MyAgent kept the 1.15 of its own model config while the other two fell to the
  server's 1.00.
- `2026-12-26-penalty-100`: server pinned at 1.00 **and** `--repeat-penalty 1.0`,
  the only run where all three sampled the same; this is the one the page
  quotes.

Checked before publishing (2026-12-26, 2026-12-27 for the Master runs,
2026-12-28 for the model series and the swap, 2026-12-30 for the night runs and the Master changes,
2026-12-31 for the tool results): no path or content from the user's home, no
email address, no key-like string, no local address, no path from `/run/user`.
Every run happened inside bubblewrap with `/home` an empty tmpfs. That hides the
user's files, not the network — what Master's web and network tools brought in —
nor the rest of the filesystem: in these runs `/tmp` and `/run/user` stayed
readable, and a harness with a shell could list them. The runner closed that on
2026-12-28. Hashes are in `SHA256SUMS`.
