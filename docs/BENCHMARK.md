# Benchmark: one 4B model, three harnesses

MyAgent claims that a local 4B model is enough when the software around it is
built for that size. The claim is measurable: give the same model, engine,
window, sampling, task text and starting files to three agent harnesses, and
change nothing but the harness.

Twenty-four tasks, deterministic oracles, three repetitions per task. The
harness, the cases and the way to repeat the run are in
[bench/](../bench/README.md); this page is the result.

## Conditions

| Condition | Value |
|---|---|
| Model | Qwen3.5-4B-abliterated, Q4_K_M, 32,768-token window |
| Engine | llama.cpp `1.1.0-dev` build 12934, Vulkan, flash-attn, KV `q8_0` |
| Sampling | temperature 0, `repeat_penalty` 1.15 |
| Thinking | on, for all three (OpenJarvis cannot turn it off through a request) |
| Tools | read, write, list, run, mapped to each harness's own |
| Isolation | every harness inside bubblewrap, `/home` an empty tmpfs, fresh workspace and chat per run |
| MyAgent | commit `611f648` |
| OpenClaw | checkout `14bb6ea` (2026.12.19), built with pnpm, profile `openclaw/small` |
| OpenJarvis | checkout `a0b64b0`, agent `native_openhands`, engine `llamacpp` |

## Result (2026-12-25, 24 cases, N=3)

216 turns, no infrastructure failure. Same conditions for all three.

| Harness | Turns passed | Prompt total | Prompt per turn | Prompt max |
|---|---:|---:|---:|---:|
| MyAgent | **72/72 (100%)** | 437,948 | ~6,083 | 16,499 |
| OpenClaw | 69/72 (95.8%) | **1,422,258** | ~19,753 | 13,036 |
| OpenJarvis | 66/72 (91.7%) | 287,202 | ~3,989 | 2,672 |

On nearly the same number of requests (213 / 282 / 228), OpenClaw sends
**5.2 times** the prompt of MyAgent. That is the cost of its prompt and its
turn loop, not of the model.

Prompt is the request's text counted with the model's own tokenizer through
`/tokenize`; the tokens the server *evaluated* are another thing and stay in
`bench/results/context.jsonl`.

## What failed, and whether it repeats

Every failure below appeared in each of the three repetitions unless stated.

- **OpenJarvis, `missing_file` 0/3.** Eleven tool calls, 120 seconds, "Maximum
  turns reached": it looks for a file that is not there until the turn budget
  runs out, instead of saying so.
- **OpenJarvis, `long_input_message` 0/3.** The same answer every time — "what
  would you like me to do with this background material?" — and the question at
  the end of a 15 KB message never arrives. Consistent with its prompt maximum,
  2.7k tokens.
- **OpenClaw, `missing_file` 2/3.** One run says the file is not there but with
  three tool calls (the case allows two), one says nothing at all with zero
  tools; the third run passes.
- **OpenClaw, `fix_json` 1/3.** It declares "already valid JSON" and leaves the
  trailing comma in place.

MyAgent pays for `deep_read` — 80 KB read in pieces, 162 seconds — but passes
all three runs. Its largest prompt, 16.5k, is the window used when a task needs
it.

## What this does not say

Three repetitions per case show reproducible failures; they are not a
confidence interval, and a published number should rest on more (five
repetitions per case). The run is one machine, one model — an abliterated
Q4_K_M quantisation — one window, thinking on for everyone. OpenClaw was
measured from its main branch, because the `openclaw/small` profile is not in
the npm releases of the same date; OpenJarvis from the agent it ships. The
tasks are synthetic and twenty-four: they cover single tools, multi-step work,
restraint, honesty and long context, not a whole working day. This is a
comparison of three harnesses under these conditions, not a ranking of three
projects.

## Repeating it

```bash
bench/run.py --validate
bench/run.py --harness myagent,openclaw,openjarvis --runs 5
```

Requirements, pinned versions and the exact command for each harness are in
[bench/README.md](../bench/README.md).
