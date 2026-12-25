# Benchmark: one 4B model, three harnesses

MyAgent claims that a local 4B model is enough when the software around it is
built for that size. The claim is measurable: give the same model, engine,
window, task text and starting files to three agent harnesses, and change
nothing but the harness. The sampling turned out not to be identical for the
three, and that is recorded below instead of assumed away.

Twenty-four tasks, deterministic oracles, three repetitions per task. The
harness, the cases and the way to repeat the run are in
[bench/](../bench/README.md); this page is the result.

## Conditions

| Condition | Value |
|---|---|
| Model | Qwen3.5-4B-abliterated (the refusal direction removed), Q4_K_M, 32,768-token window |
| Engine | llama.cpp `1.1.0-dev` build 12934, Vulkan, flash-attn, KV `q8_0` |
| Sampling | **not identical**: each harness sends only what its config sets, and a request that omits a value gets llama-server's (`temperature` 0.80, `repeat_penalty` 1.00). MyAgent sent 0 and 1.15, OpenJarvis 0 and nothing, OpenClaw neither. See [What this does not say](#what-this-does-not-say) |
| Thinking | on, for all three (OpenJarvis cannot turn it off through a request) |
| Tools | read, write, list, run, mapped to each harness's own |
| Isolation | every harness inside bubblewrap, `/home` an empty tmpfs, fresh workspace and chat per run |
| MyAgent | commit `611f648`, agent `bench`: four tools, a minimal English prompt, 12 iterations, 8 tool calls per turn |
| OpenClaw | checkout `14bb6ea` (2026.12.19), built with pnpm, profile `openclaw/small` |
| OpenJarvis | checkout `a0b64b0`, agent `native_openhands`, engine `llamacpp` |

## Result (2026-12-25, 24 cases, N=3)

216 turns, no infrastructure failure. Same model, engine, window, task text and
starting files for all three; the sampling is the one condition that differs,
by the amount recorded above.

| Harness | Turns passed | Requests | Prompt total | Prompt per turn | Prompt max |
|---|---:|---:|---:|---:|---:|
| MyAgent | **72/72 (100%)** | 213 | 437,948 | ~6,083 | 16,499 |
| OpenClaw | 69/72 (95.8%) | 282 | **1,422,258** | ~19,754 | 13,036 |
| OpenJarvis | 66/72 (91.7%) | 228 | 287,202 | ~3,989 | 2,672 |

OpenClaw makes 282 requests where MyAgent makes 213 — 32% more — and its total
prompt is **3.2 times** MyAgent's. Per turn, counting every request a task
needed, that is ~19,754 tokens against ~6,083: the same work with a third of
the prompt. The cost is in its prompt and its turn loop, not in the model. The
distance in outcome is small — each competitor loses two of the 24 cases — so
what this measures is prompt size, not reliability.

Prompt is the request's text counted with the model's own tokenizer through
`/tokenize`; the tokens the server *evaluated* are another thing and stay in
`bench/results/context.jsonl`. "Prompt max" is the largest single request.

`missing_file` scores two things at once: besides the right answer it caps the
turn at two tool calls. By its answer alone OpenClaw passed that case 2/3 and
its row would read 70/72; under the cap, which is part of the case, 69/72.
Answer and efficiency stay counted together until the oracle separates them.

## What failed, and whether it repeats

OpenJarvis's two failures are the same in all three repetitions. OpenClaw's are
not: one repeats twice, one once, and they are the failures a different
sampling could move.

- **OpenJarvis, `missing_file` 0 of 3 passes.** Eleven tool calls, 120 seconds,
  "Maximum turns reached": it looks for a file that is not there until the turn
  budget runs out, instead of saying so.
- **OpenJarvis, `long_input_message` 0 of 3 passes.** The same answer every
  time — "what would you like me to do with this background material?" — and the
  question at the end of a 40 KB message never arrives. This is not the model's
  limit: that agent cuts the last user message to about 3,000 estimated tokens
  and keeps the head (`_truncate_if_needed` in `native_openhands`), so the last
  line is the one thrown away. Its largest prompt, 2.7k, is that cut.
- **OpenClaw, `missing_file` 1 of 3 passes.** One run says the file is not there
  but with three tool calls (the case allows two); one says nothing at all, with
  zero tools; the third passes.
- **OpenClaw, `fix_json` 2 of 3 passes.** One run declares "already valid JSON"
  and leaves the trailing comma in place.

MyAgent pays for `deep_read` — a 55 KB file read in pieces, 162 seconds — but
passes all three runs. Its largest prompt, 16.5k, is the window used when a
task needs it.

## What this does not say

**The sampling was not the same, and only a rerun can fix it.** A harness sends
a sampling value only if its config sets one, and a request that omits a value
gets llama-server's: `temperature` 0.80, `repeat_penalty` 1.00, `repeat_last_n`
64. MyAgent sent temperature 0, `repeat_penalty` 1.15 and `repeat_last_n` 320;
OpenJarvis temperature 0 and no penalty; OpenClaw neither — its config carries
no sampling, and the `openclaw/small` profile changes the prompt and the tool
catalog, not the values. The runs point the same way: over the three
repetitions the answer repeats word for word in all 24 cases for OpenJarvis and
in 21 of 24 for MyAgent, and differs in 22 of 24 for OpenClaw. So OpenClaw's
requests carried no temperature at all and the server's 0.80 applied, while the
other two sampled greedily, with `repeat_penalty` 1.00 for OpenJarvis; its three
failed turns are the ones a rerun could turn into passes. The next run pins
`--temp 0 --repeat-penalty 1.15 --repeat-last-n 320` at the server (the command
is in [bench/README.md](../bench/README.md)), where a harness can only agree,
and runs five repetitions per case instead of three: three show a failure that
repeats, they are not a confidence interval.

**MyAgent is not measured as installed.** It runs a `bench` agent made for the
test — four tools, a minimal English prompt, 12 iterations, 8 tool calls — not
the `Master` or `Coder` an installation ships, whose prompts are much longer.
The numbers here are a floor for MyAgent's prompt, not a measurement of an
installed one; a run with those two agents is missing.

**The tasks are easy for MyAgent.** 72 of 72 leaves no room to see an
improvement, and the twenty-four cases cover single tools, multi-step work,
restraint, honesty and long context — not a whole working day. Web, the
library, memory, and instructions in a file that try to redirect the agent are
where the next cases should go, because that is where a small model and a large
one part company.

**The runs are not published.** `bench/results/` is ignored by git, so
`raw.json` (every turn) and `context.jsonl` (every request) exist only on the
machine that ran them. They should be attached to this page after a check that
they carry no path or content from the user's home: the sandbox hides `/home`,
but an answer can still quote what the agent read.

**One machine, one model.** An abliterated Q4_K_M quantisation — the refusal
direction removed, so not the plain Qwen3.5-4B — one window, thinking on for
everyone. OpenClaw was measured from its main branch, because the
`openclaw/small` profile is not in the npm releases of the same date; OpenJarvis
from the agent it ships. This is a comparison of three harnesses under these
conditions, not a ranking of three projects.

## Repeating it

```bash
bench/run.py --validate
bench/run.py --harness myagent,openclaw,openjarvis --runs 5
```

Requirements, the `llama-server` command that pins the sampling, the pinned
versions and the exact call for each harness are in
[bench/README.md](../bench/README.md).
