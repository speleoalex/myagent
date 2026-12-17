#!/bin/bash
# Set up image generation on a Jetson Orin Nano 8 GB running a per-user MyAgent.
# Run as the user that runs MyAgent, from anywhere. Safe to re-run: after a
# MyAgent update it refreshes the tool.json copies and changes nothing else.
#
#   install.sh                  as the owner of llama-server and sd-server
#   install.sh --share-with U   the same, and lets user U swap the two units
#                               (needs sudo; re-run it after the ctl changes)
#   install.sh --units-of O     as U: the tools of U's own MyAgent, using the
#                               units of O; steps 2 and 3 are O's business
#
#   1. tools   ~/myagent/tools/{generate_image,edit_image}: run = the wrapper
#              that swaps llama-server and sd-server, ctl = the part that
#              touches the units (with --units-of, a stub that reaches O's
#              copy through sudo), tool.json = the bundled one plus a sentence
#              about this board's limits. The bundled tools stay untouched;
#              removing the two folders restores them.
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
#   5. share   --share-with only: /usr/local/bin/sd-arbitrage-ctl (a root-owned
#              copy, so U cannot change what runs as us) and a sudoers rule
#              that lets U run exactly that file as us, without a password.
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
SHARED_CTL=/usr/local/bin/sd-arbitrage-ctl
SHARE_WITH="" UNITS_OF=""
while [ $# -gt 0 ]; do
    case "$1" in
        --share-with) SHARE_WITH="${2:?--share-with needs a user name}"; shift 2 ;;
        --units-of)   UNITS_OF="${2:?--units-of needs a user name}"; shift 2 ;;
        *) echo "usage: $0 [--share-with USER | --units-of OWNER]" >&2; exit 2 ;;
    esac
done
for name in "$SHARE_WITH" "$UNITS_OF"; do
    # The name ends up in a sudoers rule and in its file name.
    case "$name" in *[!a-z0-9_-]*) echo "not a user name: $name" >&2; exit 2 ;; esac
done
if [ -n "$SHARE_WITH" ] && [ -n "$UNITS_OF" ]; then
    echo "--share-with and --units-of exclude each other" >&2; exit 2
fi
if [ -n "$SHARE_WITH$UNITS_OF" ] && ! id -u "$SHARE_WITH$UNITS_OF" >/dev/null 2>&1; then
    echo "no such user: $SHARE_WITH$UNITS_OF" >&2; exit 2
fi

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
    if [ -n "$UNITS_OF" ]; then
        printf '#!/bin/sh\nexec sudo -n -u %s %s "$@"\n' "$UNITS_OF" "$SHARED_CTL" > "$dst/ctl"
        chmod 755 "$dst/ctl"
    else
        install -m 755 "$HERE/sd-arbitrage-ctl" "$dst/ctl"
    fi
    echo "[tools] installed $dst (over $(dirname "$src"))"
done

# ---------------------------------------------------- 2-3. unit and checks
if [ -n "$UNITS_OF" ]; then
    # The units, the binary and the weights are $UNITS_OF's (and unreadable
    # from here): only the sudo rule that reaches them can be checked.
    if sudo -n -l -u "$UNITS_OF" "$SHARED_CTL" >/dev/null 2>&1; then
        echo "[share] may run $SHARED_CTL as $UNITS_OF"
    else
        MISSING+=("sudo rule: as $UNITS_OF run contrib/jetson-orin-8gb/install.sh --share-with $(id -un)")
    fi
else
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
fi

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

# ------------------------------------------------------------------ 5. share
if [ -n "$SHARE_WITH" ]; then
    rule="/etc/sudoers.d/sd-arbitrage-$SHARE_WITH"
    tmp="$(mktemp)"
    echo "$SHARE_WITH ALL=($(id -un)) NOPASSWD: $SHARED_CTL" > "$tmp"
    if sudo install -o root -g root -m 755 "$HERE/sd-arbitrage-ctl" "$SHARED_CTL" \
        && sudo visudo -cqf "$tmp" \
        && sudo install -o root -g root -m 440 "$tmp" "$rule"; then
        echo "[share] $SHARE_WITH may run $SHARED_CTL as $(id -un) ($rule)"
    else
        MISSING+=("sudo rule for $SHARE_WITH (needs sudo)")
    fi
    rm -f "$tmp"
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
