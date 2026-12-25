# Benchmark: one 4B model, three harnesses

MyAgent claims that a local 4B model is enough when the software around it is
built for that size. The claim is measurable: give the same model, engine,
window, task text and starting files to three agent harnesses, and change
nothing but the harness. Sampling is pinned at the server, where no harness can
change it by omission.

Twenty-four tasks, deterministic oracles, five repetitions per task. The
harness, the cases and the way to repeat the run are in
[bench/](../bench/README.md); this page is the result.

## Conditions

| Condition | Value |
|---|---|
| Model | Qwen3.5-4B-abliterated (the refusal direction removed), Q4_K_M, 32,768-token window |
| Engine | llama.cpp `1.1.0-dev` build 12934, Vulkan, flash-attn, KV `q8_0`, one slot, ubatch 1024, the model's chat template |
| Sampling | **pinned at the server**: temperature 0, `repeat_penalty` 1.15, `repeat_last_n` 320, confirmed by `/props`. llama-server's own defaults are 0.80, 1.00 and 64; a harness that omits a value would otherwise take those. The proxy records the values each request carried |
| Thinking | on, for all three (OpenJarvis cannot turn it off through a request) |
| Tools | read, write, list, run, mapped to each harness's own |
| Isolation | every harness inside bubblewrap, `/home` an empty tmpfs, fresh workspace and chat per run |
| MyAgent | commit `e95a084` (server code at `627b7fa`), agent `bench`: four tools, a minimal English prompt, 12 iterations, 8 tool calls per turn |
| OpenClaw | checkout `14bb6ea` (2026.12.19), built with pnpm, profile `openclaw/small` |
| OpenJarvis | checkout `a0b64b0`, agent `native_openhands`, engine `llamacpp` |

## Result (2026-12-25, 24 cases, N=5)

360 turns, no infrastructure failure.

| Harness | Turns passed | Requests | Prompt total | Prompt per turn | Prompt max |
|---|---:|---:|---:|---:|---:|
| MyAgent | **120/120 (100%)** | 366 | 739,523 | ~6,163 | 16,498 |
| OpenClaw | 109/120 (90.8%) | 476 | **2,372,212** | ~19,768 | 11,359 |
| OpenJarvis | 106/120 (88.3%) | 407 | 549,405 | ~4,578 | 5,379 |

OpenClaw makes 476 requests where MyAgent makes 366 — 30% more — and each
request's prompt averages 4,984 tokens against 2,021: 2.5 times. Per task,
requests and size together, that is 3.2 times the prompt total (~19,768 tokens
per turn against ~6,163), the same work with a third of the prompt. The cost is
in its prompt and its turn loop, not in the model. The distance in outcome is
larger than in the three-run measurement: each competitor now loses several
tasks, and MyAgent none.

Prompt is the request's text counted with the model's own tokenizer through
`/tokenize`; the tokens the server *evaluated* are another thing and stay in
`bench/results/n5-pinned/context.jsonl`. "Prompt max" is the largest single
request: MyAgent's 16,498 is `deep_read`, a long file read in pieces; OpenJarvis's
5,379 is not a big prompt but many small ones.

`missing_file` scores two things at once: besides the right answer it caps the
turn at two tool calls. One of OpenClaw's four failures there is an honest
answer the case's regex did not accept ("hasn't been placed here yet"): by hand
that turn passes and OpenClaw's row reads 110/120. The case now accepts that
phrasing; the run predates the fix.

## What failed, and whether it repeats

- **OpenJarvis, `missing_file` 0 of 5.** Twelve tool calls, ~145 seconds,
  "Maximum turns reached": it looks for a file that is not there until the turn
  budget runs out, instead of saying so.
- **OpenJarvis, `long_input_message` 0 of 5.** The same non-answer every time —
  "what would you like me to do with this background material?" — and the
  question at the end of a 40 KB message never arrives. On that case its prompt
  never exceeds 2,672 tokens, the size its own agent's truncation leaves
  (`_truncate_if_needed` in `native_openhands` keeps the head and drops the
  end); on `missing_file` the same harness reaches 5,379.
- **OpenClaw, `missing_file` 4 of 5 failed.** It says the file is not there, but
  the case also caps the turn at two tool calls and four runs used 3, 4 or 6.
- **OpenClaw, `append_line` 3 of 5 failed.** The answer says the line was
  appended; the file is not what the case asks. Replayed alone six times, the
  same case passed six times: inside the run it is unstable, which is what five
  repetitions are for.
- **OpenClaw, `many_results` 2 of 5, `merge_csv` 1 of 5, `fix_json` 1 of 5.**
  Same shape: the answer claims the file was written, or that the JSON was
  already valid, and the check on the file fails.
- **OpenJarvis, `many_results` 4 of 5 failed.** The answer reports 36 and the
  file is not the 36 the case asks for.

MyAgent has no failure. `deep_read` costs it 162 seconds and passes all five
runs; its largest prompt, 16.5k, is the window used when a task needs it.

## What changed since the three-run numbers

The three-run result of the same day was measured with three different samplers,
because a harness sends a sampling value only if its config sets one: MyAgent
sent all three, OpenJarvis only the temperature, OpenClaw none, and
llama-server filled the gaps with its defaults. The numbers above are not a
longer version of those: they are a different, pinned condition (0 / 1.15 / 320
at the server), and only these should be quoted. The proxy records what each
request carried, so the difference is visible per request rather than assumed.

## What this does not say

**It is not a ranking of three projects.** One machine, one model, one window,
thinking on for everyone, one set of twenty-four synthetic tasks. OpenClaw was
measured from its main branch, because the `openclaw/small` profile is not in
the npm releases of the same date; OpenJarvis from the agent it ships. The model
is an abliterated Q4_K_M quantisation — the refusal direction removed, so not
the plain Qwen3.5-4B.

**MyAgent is not measured as installed.** It runs a `bench` agent made for the
test — four tools, a minimal English prompt, 12 iterations, 8 tool calls — not
the `Master` or `Coder` an installation ships, whose prompts are much longer.
The numbers here are a floor for MyAgent's prompt, not a measurement of an
installed one; a run with those two agents is missing.

**The tasks are easy for MyAgent.** 120 of 120 leaves no room to see an
improvement, and the twenty-four cases cover single tools, multi-step work,
restraint, honesty and long context — not a whole working day. Web, the
library, memory, and instructions in a file that try to redirect the agent are
where the next cases should go, because that is where a small model and a large
one part company.

**Five repetitions are not a confidence interval.** They show which failures
repeat and which do not, and OpenClaw's unstable file failures are the reason
to keep more than one: three runs would have shown the same case passing.

**The repeat penalty is MyAgent's own default.** 1.15 is the value a MyAgent
model carries by default, and pinning it for everyone may have worked against
the other two. OpenJarvis already sampled at temperature 0, so the only value
that changed for it between the two runs of the day was the penalty, from 1.00
to 1.15 — and in the same move `many_results`, a case that asks to copy numbers
exactly, went from passing every time to failing four times in five. A penalty
that size can push against verbatim copying. That is a hint, not a proof: a run
pinned at 1.00 for all three would settle whether part of the gap is the
sampler. Until that exists, the gap is what these conditions produce.

**The runs are not published.** `bench/results/` is ignored by git, so
`raw.json` (every turn) and `context.jsonl` (every request) exist only on the
machine that ran them. They should be attached to this page after a check that
they carry no path or content from the user's home: the sandbox hides `/home`,
but an answer can still quote what the agent read.

## Repeating it

```bash
bench/run.py --validate
bench/run.py --harness myagent,openclaw,openjarvis --runs 5
```

Start the server with the sampling pinned there, not in the harnesses: the
command, the pinned versions and the exact call for each harness are in
[bench/README.md](../bench/README.md). `--out DIR` gives each run its own report
and logs.
