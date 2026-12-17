# Jetson Orin Nano Super 8 GB: chat model and image tools

Kept apart from `server/` on purpose: nothing in here is part of the app.
`install.sh` at the repo root skips `contrib/`, so a deployment never ships it
and `update.sh` never touches what this folder installs.

Two parts. [The chat model](#the-chat-model-llamacpp) is how the reference
board runs llama.cpp: build, model, unit and the settings that make it fit in
8 GB. [Image tools](#image-tools) lets the chat model and an image model take
turns in that memory, and needs the first part in place.

## The chat model: llama.cpp

What runs on the reference board: JetPack 7.2.1 (L4T R39.2.1, Ubuntu 24.04),
CUDA 13.2, llama.cpp commit `51b2562c` in router mode, Qwen3.5-4B Q4_K_M at
32k context. The figures in [docs/INSTALL.md](../../docs/INSTALL.md#hardware)
come from this setup.

### Power mode

The board must be flashed with the Super profile
(`jetson-orin-nano-devkit-super`), then:

```bash
sudo nvpmodel -m 2      # MAXN_SUPER; check with: nvpmodel -q
```

At 15 W a 4B model wrote about 11 tokens/s instead of 17.

### Compiler and CUDA toolkit

JetPack brings the drivers and the CUDA runtime, not a compiler.

```bash
sudo apt install build-essential cmake ccache git libssl-dev cuda-toolkit-13-2
```

Install the toolkit alone, not the `nvidia-jetpack` meta package: that one
replaces Ubuntu's OpenCV dev packages with NVIDIA's and adds TensorRT and VPI,
which neither llama.cpp nor stable-diffusion.cpp use.

### Build

On a rebuild stop `llama-server` first: building next to a loaded model ran
the board out of memory and reset it. `-j4` is what worked: a single
ggml-cuda compile unit reaches 4.8 GB, and two at once left about 100 MB free.

```bash
git clone https://github.com/ggml-org/llama.cpp ~/src/llama.cpp
cd ~/src/llama.cpp
git checkout 51b2562c
cmake -B build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON \
      -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc -DCMAKE_CUDA_ARCHITECTURES=87
cmake --build build -j4 --target llama-server
GGML_CUDA_ENABLE_UNIFIED_MEMORY=1 LD_LIBRARY_PATH=/usr/local/cuda/lib64 \
      build/bin/llama-server --list-devices     # CUDA0: Orin (7546 MiB, ...)
```

### Model

About 3.4 GB. `mmproj-F16.gguf` is the vision part (pictures in the chat):
skip it, and its line below, if you never send pictures.

```bash
mkdir -p ~/models/Qwen3.5-4B && cd ~/models/Qwen3.5-4B
HF=https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main
curl -LC - -O $HF/Qwen3.5-4B-Q4_K_M.gguf
curl -LC - -O $HF/mmproj-F16.gguf
```

### Presets

The server runs as a router: models and their settings live in one file, one
model is in memory at a time and the router swaps on request. Paths in the
file must be absolute, hence the unquoted heredoc.

```bash
cat > ~/models/models.ini <<EOF
version = 1

[*]
parallel = 1
cache-ram = 0
ctx-checkpoints = 8
flash-attn = on
cache-type-k = q8_0
cache-type-v = q8_0
n-gpu-layers = 99

[qwen3.5-4b]
alias = default
load-on-startup = true
model = $HOME/models/Qwen3.5-4B/Qwen3.5-4B-Q4_K_M.gguf
mmproj = $HOME/models/Qwen3.5-4B/mmproj-F16.gguf
ctx-size = 32768
EOF
```

| Setting | Why |
|---|---|
| `parallel = 1` | the default keeps a full context of cache for each of 4 parallel slots |
| `cache-type-k/v = q8_0` | halves the KV cache at negligible quality cost; needs `flash-attn = on` |
| `cache-ram = 0` | the default prompt cache in RAM is 8 GiB, more than the board. Each switch between conversations (Telegram, a voice satellite) saved the old one there until the OOM killer stopped llama-server. Coming back to a conversation now reprocesses its prompt |
| `ctx-checkpoints = 8` | the default 32 grows the same memory inside the slot (Qwen3.5 stores its recurrent state at each checkpoint) |
| `alias = default` | `default` is the name MyAgent asks for when it finds a llama.cpp server on its own |
| `ctx-size = 32768` | fits because only 8 of Qwen3.5's 32 layers keep a KV cache. Loaded, the model takes about 5.5 GB and leaves about 1.2 GB with MyAgent running |

Another model is one more section; a request naming it makes the router
unload the current one first.

### The unit

The image tools below look for a user unit with exactly this name.

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/llama-server.service <<'EOF'
[Unit]
Description=llama.cpp router (presets in ~/models/models.ini)
After=network-online.target

[Service]
Type=exec
Environment=GGML_CUDA_ENABLE_UNIFIED_MEMORY=1
Environment=LD_LIBRARY_PATH=/usr/local/cuda/lib64
ExecStart=%h/src/llama.cpp/build/bin/llama-server \
  --models-preset %h/models/models.ini --models-max 1 \
  --host 127.0.0.1 --port 8080
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now llama-server
sudo loginctl enable-linger "$USER"        # start at boot, survive logout
curl -s http://127.0.0.1:8080/v1/models    # qwen3.5-4b, status "loaded"
```

`GGML_CUDA_ENABLE_UNIFIED_MEMORY=1` is read at run time, not only at build
time: without it the allocator fails on the Orin's unified memory.
`LD_LIBRARY_PATH` is there because systemd does not read `.bashrc`.

On a stock JetPack the journal lives in memory only, and
`journalctl --user -u llama-server` answers *No journal files were found*.
Once:

```bash
sudo mkdir -p /var/log/journal
sudo systemd-tmpfiles --create --prefix /var/log/journal
sudo systemctl restart systemd-journald
```

### Reaching it from another machine

The reference board serves it over a VPN with a key:

```bash
mkdir -p ~/secrets && (umask 077; openssl rand -hex 24 > ~/secrets/llama-api-keys.txt)
```

and in the unit `--host 0.0.0.0 --api-key-file %h/secrets/llama-api-keys.txt`.
Use `--api-key-file`, not `--api-key`, which puts the key on the command line
where `ps` shows it to everyone. Bind `0.0.0.0` rather than the VPN address:
MyAgent on the board still reaches `127.0.0.1`, and a bind to the VPN address
fails when the unit starts before the VPN is up. The image tools read the key
from that same command line.

### In MyAgent

Without a key MyAgent finds the server by itself. With a key it never does (it
never falls back to a model that has one), so add it under *Models → Add
Model*: provider *llama.cpp*, base URL `http://127.0.0.1:8080`, model name
`default`, the key from the file. Then pick it as *Default Model* in Settings.

Registering it is worth doing without a key too: Qwen3.5 reasons before
answering, and *Reason by default: No* on the model's page makes replies
several times faster. The lightbulb in the chat still turns reasoning on for a
single message.

## Image tools

Also for any box too small to hold the chat model and the image model at once.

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

### Files

| File | Goes to | Purpose |
|---|---|---|
| `sd-arbitrage-run` | `~/myagent/tools/{generate_image,edit_image}/run` | the wrapper; finds the tool id from its folder and the bundled script under `$MYAGENT_APP_DIR/tools` |
| `sd-arbitrage-ctl` | `~/myagent/tools/{generate_image,edit_image}/ctl` | the only part that touches the units: `busy`, `images` (llama-server out, sd-server in), `chat` (the reverse); the wrapper calls the `ctl` next to it |
| `install.sh` | — | installs the two tool overrides and the unit, checks the binary and the weights, registers the image model in MyAgent; re-runnable |
| `systemd/sd-server.service` | `~/.config/systemd/user/` | the unit, localhost only, `Conflicts=llama-server.service`, **not enabled**; its comment explains the memory flags the Orin needs |

### Install

Prerequisites: MyAgent installed per-user (`./install.sh` as the user, code in
`~/myagent/bin`) and running, and `llama-server` as a `systemctl --user` unit
with exactly that name ([above](#the-unit)). The paths below are the ones the unit expects; if you
use others, edit `~/.config/systemd/user/sd-server.service` after the first
run of `install.sh`.

Building and downloading are left out of `install.sh` on purpose: both take a
long time, and the build must run with llama-server **stopped** (next to it the
board ran out of memory and reset).

#### Build stable-diffusion.cpp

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

#### Weights

About 5.2 GB, none of them gated on Hugging Face.

```bash
mkdir -p ~/models/sd/flux2-klein && cd ~/models/sd/flux2-klein
HF=https://huggingface.co
curl -LC - -O $HF/leejet/FLUX.2-klein-4B-GGUF/resolve/main/flux-2-klein-4b-Q4_0.gguf
curl -LC - -O $HF/unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf
curl -LC - -O $HF/black-forest-labs/FLUX.2-small-decoder/resolve/main/full_encoder_small_decoder.safetensors
```

#### Install the tools, the unit and the model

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

#### Another user's MyAgent on the same board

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

### Tuning

Constants at the top of `sd-arbitrage-ctl`: unit names, llama-server URL,
readiness URLs (`/sdapi/v1/options` for sd-server, whose `/health` is 404),
start timeout and how long a running request may take to finish (`BUSY_GRACE`)
before the tool gives up. At the top of `sd-arbitrage-run`: clamps, the tool
timeout and the lock path. Keep `TOOL_TIMEOUT` below the tool.json `timeout`
(600) so a stuck backend ends with a sentence, not a kill.
