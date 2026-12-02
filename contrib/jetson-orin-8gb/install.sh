#!/bin/bash
# Install the SD arbitrage wrappers into the USER tool layer of a per-user
# MyAgent install (~/myagent/tools). Run as the user that runs MyAgent, from
# anywhere; re-run after a MyAgent update to refresh the tool.json copies.
#
# For each image tool it writes ~/myagent/tools/<tool>/run (the wrapper) and
# tool.json = the bundled one with a sentence about this board's backend
# (FLUX.2 Klein) appended to the description: the sizes it can deliver, and for
# edit_image that it follows INSTRUCTIONS, unlike the img2img the bundled
# description is written for. The bundled tools are left untouched; removing
# the two folders restores them.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd -P)"
MYAGENT_HOME="${MYAGENT_HOME:-$HOME/myagent}"
BUNDLED="$MYAGENT_HOME/bin/server/tools"
USER_TOOLS="${MYAGENT_TOOLS:-$MYAGENT_HOME/tools}"
SHARED=" ON THIS MACHINE the backend is FLUX.2 Klein and shares the memory with the chat model: the call takes about a minute, only ONE image per turn is possible and the chat is unavailable meanwhile."
GENERATE_NOTE="$SHARED Leave width/height/steps unset (768x768, 4 steps); larger sizes are clamped to 768 px."
EDIT_NOTE="$SHARED This model edits by INSTRUCTION: write the prompt as the change to make plus what must stay (e.g. 'make the cap a red climbing helmet, keep everything else the same'). strength, steps, seed and negative_prompt are ignored; the source is reduced to 768 px on the long side."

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
    echo "installed $dst (over $(dirname "$src"))"
done

echo
echo "Units expected: systemctl --user {llama-server,sd-server}; see systemd/sd-server.service."
echo "Check: curl -s http://127.0.0.1:8888/api/tools/generate_image | grep -o '\"modified\": *true'"
