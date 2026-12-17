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
runs the **bundled** tool unchanged, then restores llama-server and waits until
its startup model is loaded again before answering. A detached guardian repeats
the restore if the wrapper is killed; on a normal exit the wrapper cancels it
(left alive, it fired after every run and stopped the sd-server of the *next*
call, which then timed out), and one `flock` for the whole board
(`/run/lock/sd-arbitrage.lock`) serializes concurrent wrappers, whoever runs
them.

**A busy chat model is left alone.** Stopping llama-server kills whatever it is
answering: a Telegram reply, the satellite, another user's chat. So if a slot
is still processing after 3 s, or a router model is loading for a waiting
request, the tool stops there and answers `ERROR: the chat model on this
machine is busy with another request; nothing was drawn. Try again in a few
minutes, not in this turn.` Nothing is stopped. The check reads `/slots` with
the key from llama-server's own command line (`--api-key-file` or
`--api-key`); in router mode it asks only the loaded models, because `/slots`
for an unloaded one loads it and evicts the current one. If the server answers
with an error (no key, `--no-slots`) the check gives up, logs why and lets the
image go ahead, as before. Sizes are clamped to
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
| `sd-arbitrage-ctl` | `~/myagent/tools/{generate_image,edit_image}/ctl` | the only part that touches the units: `busy`, `images` (llama-server out, sd-server in), `chat` (the reverse); the wrapper calls the `ctl` next to it |
| `install.sh` | — | installs the two tool overrides and the unit, checks the binary and the weights, registers the image model in MyAgent; re-runnable |
| `systemd/sd-server.service` | `~/.config/systemd/user/` | the unit, localhost only, `Conflicts=llama-server.service`, **not enabled**; its comment explains the memory flags the Orin needs |

## Install

Prerequisites: MyAgent installed per-user (`./install.sh` as the user, code in
`~/myagent/bin`) and running, and `llama-server` as a `systemctl --user` unit
with exactly that name. The paths below are the ones the unit expects; if you
use others, edit `~/.config/systemd/user/sd-server.service` after the first
run of `install.sh`.

Building and downloading are left out of `install.sh` on purpose: both take a
long time, and the build must run with llama-server **stopped** (next to it the
board ran out of memory and reset).

### Build stable-diffusion.cpp

Tested on commit `f93d45b`; Klein needs that or later.

```bash
systemctl --user stop llama-server
git clone --recursive https://github.com/leejet/stable-diffusion.cpp ~/src/stable-diffusion.cpp-new
cd ~/src/stable-diffusion.cpp-new
git checkout f93d45b && git submodule update --init --recursive
cmake -B build -DCMAKE_BUILD_TYPE=Release -DSD_CUDA=ON -DSD_CUDA_CUTLASS_PATH= \
      -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc -DCMAKE_CUDA_ARCHITECTURES=87
cmake --build build -j4 --target sd-server
systemctl --user start llama-server
```

### Weights

About 5.2 GB, none of them gated on Hugging Face.

```bash
mkdir -p ~/models/sd/flux2-klein && cd ~/models/sd/flux2-klein
HF=https://huggingface.co
curl -LC - -O $HF/leejet/FLUX.2-klein-4B-GGUF/resolve/main/flux-2-klein-4b-Q4_0.gguf
curl -LC - -O $HF/unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf
curl -LC - -O $HF/black-forest-labs/FLUX.2-small-decoder/resolve/main/full_encoder_small_decoder.safetensors
```

### Install the tools, the unit and the model

```bash
cd ~/src/myagent && ./update.sh        # bundled image tools present
contrib/jetson-orin-8gb/install.sh
```

The script:

1. writes `~/myagent/tools/{generate_image,edit_image}` (wrapper, ctl and `tool.json`);
2. copies the unit if there is none (an existing one is kept), runs
   `daemon-reload` and disables `sd-server` if it was enabled: it must **not**
   start on its own;
3. checks the `sd-server` binary and the three weight files named in the
   unit's `ExecStart`, and the `llama-server` unit;
4. registers the image model `sd-local` (kind *Image*, provider `openai`, base
   URL `http://127.0.0.1:7860`, options `{"width": 768, "height": 768}`) and
   selects it in Settings → *Image generation* if no image model is selected.
   A model with that id, or another image model already selected, is left
   alone. Port and key come from the `myagent` unit (`MYAGENT_PORT`, default
   8888) and `~/myagent/config/api_key`; `MYAGENT_URL` and `MYAGENT_API_KEY`
   override them, `SD_MODEL_ID` changes the id.

It ends with the list of what is still missing and exit status 1, and can be
re-run once that is fixed. Re-run it after a MyAgent update too, if the bundled
`tool.json` changed.

To go back to the plain tools: `rm -r ~/myagent/tools/{generate_image,edit_image}`.
The model stays registered: remove it from the Models page if you want.

### Another user's MyAgent on the same board

A second per-user install (another Linux user, its own port) can use the same
image server. The units stay with their owner; the other user only gets to run
the `ctl` as that owner, through sudo.

```bash
# as the owner of llama-server and sd-server (needs sudo once)
contrib/jetson-orin-8gb/install.sh --share-with sylvia
# as sylvia, from her own checkout
contrib/jetson-orin-8gb/install.sh --units-of user
```

`--share-with` does the usual install, then copies the ctl to
`/usr/local/bin/sd-arbitrage-ctl` (root-owned, so the other user cannot change
what runs as the owner) and writes `/etc/sudoers.d/sd-arbitrage-<user>`, which
lets that user run exactly that file as the owner, without a password. The ctl
takes three fixed verbs and no arguments, so that is all the rule allows. Re-run
it when `sd-arbitrage-ctl` changes, or the root copy stays old.

`--units-of` installs the two tools in the other user's layer with a `ctl` stub
that calls the shared one through `sudo -n -u <owner>`, checks that the sudo
rule is in place, and registers the image model in that user's MyAgent (port
and key from that user's unit and key file). The unit, binary and weight checks
are skipped: they belong to the owner, and their files are not readable from
there.

Keep in mind what the share means: the other user's agents can stop the
owner's chat model for the time of an image, and that user's image calls queue
behind the owner's on the same lock.

## Tuning

Constants at the top of `sd-arbitrage-ctl`: unit names, llama-server URL,
readiness URLs (`/sdapi/v1/options` for sd-server, whose `/health` is 404),
start timeout and how long a running request may take to finish (`BUSY_GRACE`)
before the tool gives up. At the top of `sd-arbitrage-run`: clamps, the tool
timeout and the lock path. Keep `TOOL_TIMEOUT` below the tool.json `timeout`
(600) so a stuck backend ends with a sentence, not a kill.
