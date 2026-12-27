# The published runs

Nine runs, kept so the numbers in
[../../docs/BENCHMARK.md](../../docs/BENCHMARK.md) can be re-counted instead of
trusted. Each folder holds:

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

The three runs of the evening of 2026-12-26 follow the first fixes
([After the first fixes](../../docs/BENCHMARK.md#after-the-first-fixes)): from
these on, `raw.json` also stores MyAgent's tool calls with their arguments. Only
the last of the three ran with the proxy that writes each request's line before
it answers; the other two had started before that fix. Coder's 124 is a
re-score with the answer pattern that also accepts "there's no" (122 as stored).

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

Checked before publishing (2026-12-26): no path or content from the user's home,
no email address, no key-like string. Every run happened inside bubblewrap with
`/home` an empty tmpfs, so an answer can only quote the case's own workspace
under `/tmp`. Hashes are in `SHA256SUMS`.
