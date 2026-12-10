#!/bin/bash
# Set up image generation on a Jetson Orin Nano 8 GB running a per-user MyAgent.
# Run as the user that runs MyAgent, from anywhere. Safe to re-run: after a
# MyAgent update it refreshes the tool.json copies and changes nothing else.
#
#   1. tools   ~/myagent/tools/{generate_image,edit_image}: run = the wrapper
#              that swaps llama-server and sd-server, tool.json = the bundled
#              one plus a sentence about this board's limits. The bundled tools
#              stay untouched; removing the two folders restores them.
#   2. unit    systemd/sd-server.service copied to ~/.config/systemd/user if
#              there is none (an existing one is kept: its paths are yours),
#              daemon-reload, and left DISABLED: it must never start on its own.
#   3. checks  the sd-server binary and the weights the unit points at, and the
#              llama-server unit the wrapper stops and starts. Building
#              stable-diffusion.cpp and downloading the weights stay manual
#              (README.md has the commands): both take long, and the build
#              must run with llama-server stopped or the board runs out of
#              memory.
#   4. model   registers the image model in MyAgent (POST /api/models) unless
#              one with that id exists, and selects it in Settings if no image
#              model is selected yet. Needs MyAgent running.
#
# Exit status 1 when something is missing: the parts that could be installed
# are installed anyway, and the list at the end says what is left to do.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd -P)"
MYAGENT_HOME="${MYAGENT_HOME:-$HOME/myagent}"
BUNDLED="$MYAGENT_HOME/bin/server/tools"
USER_TOOLS="${MYAGENT_TOOLS:-$MYAGENT_HOME/tools}"
UNIT_DIR="$HOME/.config/systemd/user"
SD_UNIT="$UNIT_DIR/sd-server.service"
MODEL_ID="${SD_MODEL_ID:-sd-local}"
SHARED=" ON THIS MACHINE the backend is FLUX.2 Klein and shares the memory with the chat model: the call takes about a minute, only ONE image per turn is possible and the chat is unavailable meanwhile."
GENERATE_NOTE="$SHARED Leave width/height/steps unset (768x768, 4 steps); larger sizes are clamped to 768 px."
EDIT_NOTE="$SHARED This model edits by INSTRUCTION: write the prompt as the change to make plus what must stay (e.g. 'make the cap a red climbing helmet, keep everything else the same'). strength, steps, seed and negative_prompt are ignored; the source is reduced to 768 px on the long side."

MISSING=()

# ------------------------------------------------------------------ 1. tools
[ -d "$BUNDLED" ] || { echo "bundled tools not found at $BUNDLED (is MyAgent installed per-user?)" >&2; exit 1; }

for tool in generate_image edit_image; do
    src="$(find "$BUNDLED" -maxdepth 3 -type f -path "*/$tool/tool.json" | head -n1)"
    [ -n "$src" ] || { echo "bundled $tool not found under $BUNDLED — update MyAgent first" >&2; exit 1; }
    dst="$USER_TOOLS/$tool"
    mkdir -p "$dst"
    if [ "$tool" = edit_image ]; then NOTE="$EDIT_NOTE"; else NOTE="$GENERATE_NOTE"; fi
    NOTE="$NOTE" python3 - "$src" "$dst/tool.json" <<'PY'
import json, os, sys
src, dst = sys.argv[1:3]
d = json.load(open(src))
note = os.environ["NOTE"]
if note.strip() not in d["description"]:
    d["description"] = d["description"].rstrip() + note
d["timeout"] = max(int(d.get("timeout", 30)), 600)
json.dump(d, open(dst, "w"), indent=2, ensure_ascii=False)
PY
    install -m 755 "$HERE/sd-arbitrage-run" "$dst/run"
    echo "[tools] installed $dst (over $(dirname "$src"))"
done

# ------------------------------------------------------------------- 2. unit
mkdir -p "$UNIT_DIR"
if [ -f "$SD_UNIT" ]; then
    if cmp -s "$SD_UNIT" "$HERE/systemd/sd-server.service"; then
        echo "[unit] $SD_UNIT already up to date"
    else
        echo "[unit] $SD_UNIT kept (differs from the example: your paths win)"
    fi
else
    install -m 644 "$HERE/systemd/sd-server.service" "$SD_UNIT"
    echo "[unit] installed $SD_UNIT — check its paths if your layout differs"
fi
systemctl --user daemon-reload
if systemctl --user is-enabled --quiet sd-server 2>/dev/null; then
    systemctl --user disable sd-server
    echo "[unit] sd-server disabled: the wrapper starts it around each image"
fi
if systemctl --user is-active --quiet sd-server; then
    echo "[unit] note: sd-server is running now (an image in progress, or started by hand)"
fi
systemctl --user cat llama-server >/dev/null 2>&1 \
    || MISSING+=("user unit llama-server (the wrapper stops and restarts it by this name)")

# ----------------------------------------------------------------- 3. checks
# Every absolute path in the unit's ExecStart: the binary and the three weight
# files. Read from the INSTALLED unit, so a hand-edited layout is checked as is.
while IFS= read -r path; do
    if [ -e "$path" ]; then
        echo "[check] ok      $path"
    else
        echo "[check] MISSING $path"
        MISSING+=("$path (see README: Build / Weights)")
    fi
done < <(python3 - "$SD_UNIT" "$HOME" <<'PY'
import shlex, sys
unit, home = sys.argv[1:3]
text = open(unit).read().replace("\\\n", " ")
for line in text.splitlines():
    if line.startswith("ExecStart="):
        for arg in shlex.split(line[len("ExecStart="):]):
            arg = arg.replace("%h", home)
            if arg.startswith("/"):
                print(arg)
PY
)

# ------------------------------------------------------------------ 4. model
# Port and key are the ones this MyAgent install uses: MYAGENT_PORT from its
# unit (8888 if unset) and the runtime key file. MYAGENT_URL / MYAGENT_API_KEY
# in the environment override both.
PORT="$(sed -n 's/^Environment=MYAGENT_PORT=\([0-9]*\).*/\1/p' "$UNIT_DIR/myagent.service" 2>/dev/null | head -n1)"
export MYAGENT_URL="${MYAGENT_URL:-http://127.0.0.1:${PORT:-8888}}"
if [ -z "${MYAGENT_API_KEY:-}" ] && [ -r "$MYAGENT_HOME/config/api_key" ]; then
    MYAGENT_API_KEY="$(cat "$MYAGENT_HOME/config/api_key")"
fi
export MYAGENT_API_KEY="${MYAGENT_API_KEY:-}" MODEL_ID
if ! python3 - <<'PY'
import json, os, sys, urllib.error, urllib.request

base, key, mid = os.environ["MYAGENT_URL"], os.environ["MYAGENT_API_KEY"], os.environ["MODEL_ID"]

def call(method, path, body=None):
    req = urllib.request.Request(base + "/api" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)

try:
    try:
        call("GET", "/models/" + mid)
        print(f"[model] '{mid}' already registered, left as is")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        call("POST", "/models", {
            "id": mid, "kind": "image", "provider": "openai", "model": "",
            "name": "FLUX.2 Klein 4B (sd-server, swapped with llama-server)",
            "base_url": "http://127.0.0.1:7860",
            "supports_vision": True,
            "options": {"width": 768, "height": 768},
        })
        print(f"[model] registered '{mid}'")
    settings = call("GET", "/system/settings")
    current = settings.get("image_model_id")
    if not current:
        settings["image_model_id"] = mid
        call("PUT", "/system/settings", settings)
        print(f"[model] '{mid}' selected for image generation")
    elif current == mid:
        print(f"[model] '{mid}' is the selected image model")
    else:
        print(f"[model] image model in Settings is '{current}', left as is "
              f"(choose '{mid}' in Settings to use this board's sd-server)")
except urllib.error.HTTPError as e:
    hint = " (wrong or missing API key: set MYAGENT_API_KEY)" if e.code == 401 else ""
    print(f"[model] MyAgent answered HTTP {e.code}{hint}: {e.read().decode()[:200]}", file=sys.stderr)
    sys.exit(1)
except OSError as e:
    print(f"[model] MyAgent not reachable at {base}: {e}", file=sys.stderr)
    sys.exit(1)
PY
then
    MISSING+=("image model registration in MyAgent (start MyAgent, then re-run)")
fi

# ---------------------------------------------------------------- summary
echo
if [ ${#MISSING[@]} -eq 0 ]; then
    echo "Done. Try it: ask an agent with the images tools for a picture."
    exit 0
fi
echo "Installed, but still missing:"
printf '  - %s\n' "${MISSING[@]}"
exit 1
