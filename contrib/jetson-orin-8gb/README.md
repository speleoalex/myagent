# Image tools on a Jetson Orin Nano 8 GB (or any box too small for both models)

Kept apart from `server/` on purpose: nothing in here is part of the app.
`install.sh` at the repo root skips `contrib/`, so a deployment never ships it
and `update.sh` never touches what this folder installs.

**The problem.** On the Orin Nano Super 8 GB the chat model (`llama-server`,
Qwen3.5-4B at 32k context) and the image model (`sd-server`, FLUX.2 Klein 4B)
do not fit in memory together: with llama-server loaded ~1.5 GB are free, and
Klein alone needs ~4.5 GB. No context size or quantization closes that gap.

**The arrangement.** sd-server stays a *disabled* user unit. In the user tool
layer, `generate_image` and `edit_image` are overridden by one wrapper
(`sd-arbitrage-run`) that stops llama-server, starts sd-server, waits for it,
runs the **bundled** tool unchanged, then restores llama-server and waits for
its `/health` before answering. A detached guardian repeats the restore if the
wrapper is killed; on a normal exit the wrapper cancels it (left alive, it fired
after every run and stopped the sd-server of the *next* call, which then timed
out), and a `flock` serializes concurrent wrappers. Sizes are clamped to
768 px; for `edit_image` the wrapper also shrinks a copy of the source (and
mask) to 768 px on the long side, because Klein edits by *reference* and
sd-server feeds the source to the model at whatever size it arrives (this uses
Pillow from the system `python3`; without it the source is passed unchanged).
The reduced size is also sent as the request's `size`, otherwise the unit's
`-W/-H` defaults would turn every edited photo into a square.

**The model.** FLUX.2 Klein 4B (Q4_0) with Qwen3-4B as text encoder, on
stable-diffusion.cpp f93d45b or later. It follows the prompt far better than
SD-Turbo did, writes legible text, and `edit_image` becomes an edit by
*instruction* ("make the cap a red helmet, keep everything else") that changes
only what was asked. Measured on the board (generation only, 4 steps):
768×768 in ~25 s, 1024×1024 in ~41 s, an edit at 768 in ~45 s; llama-server is
healthy again ~9 s after. The model is registered with provider `openai`, so
`edit_image` goes to `/v1/images/edits`, which sd-server maps to Klein's
reference images; `/sdapi/v1/img2img` would be plain img2img instead. That
format has no field for steps/cfg/seed: the unit sets them as server defaults.

Because the override has the same id as the bundled tool, agents and the
`images/*` group grant see nothing different; the Tools page shows the two
tools as *modified*.

## Files

| File | Goes to | Purpose |
|---|---|---|
| `sd-arbitrage-run` | `~/myagent/tools/{generate_image,edit_image}/run` | the wrapper; finds the tool id from its folder and the bundled script under `$MYAGENT_APP_DIR/tools` |
| `install.sh` | — | copies the wrapper and derives each `tool.json` from the bundled one plus a sentence about this board's limits (for `edit_image`: write the prompt as an instruction) |
| `systemd/sd-server.service` | `~/.config/systemd/user/` | example unit, localhost only, `Conflicts=llama-server.service`, **not enabled**; its comment explains the memory flags the Orin needs |

## Install

Prerequisites on the board: MyAgent installed per-user (`./install.sh` as the
user → `~/myagent/bin`), `llama-server` and `sd-server` as `systemctl --user`
units named exactly so, stable-diffusion.cpp built with `sd-server`
(`-DSD_CUDA=ON -DSD_CUDA_CUTLASS_PATH=`; build with llama-server **stopped**,
next to it the board ran out of memory and reset), and an image model
registered in MyAgent (kind *Image*, provider `openai`, base URL
`http://127.0.0.1:7860`, options `{"width": 768, "height": 768}`) and chosen
in Settings → *Image generation*.

```bash
cd ~/src/myagent && ./update.sh            # bundled image tools present
contrib/jetson-orin-8gb/install.sh         # writes the two overrides
systemctl --user disable --now sd-server   # must NOT run on its own
```

Re-run `install.sh` after a MyAgent update if the bundled `tool.json` changed.
To go back to the plain tools: `rm -r ~/myagent/tools/{generate_image,edit_image}`.

## Tuning

Constants at the top of `sd-arbitrage-run`: unit names, readiness URLs
(`/sdapi/v1/options` for sd-server — its `/health` is 404), clamps and
timeouts. Keep `TOOL_TIMEOUT` below the tool.json `timeout` (600) so a stuck
backend ends with a sentence, not a kill.
