#!/usr/bin/env bash
# Install the connectors plugin into a running myagent.
#
# The plugin is code only: it goes to ~/myagent/plugins/connectors/, while its
# state (bot tokens, grants, address book) stays in ~/myagent/connectors/ and is
# never touched by this script — installing, reinstalling and uninstalling all
# leave your bots configured.
#
# Run it from the git checkout (install.sh deliberately does not ship connectors/
# with the core: myagent standalone must not carry the code of an online
# service).
#
#   bash connectors/install.sh
#
# Run it AS THE USER THE SERVICE RUNS AS: the plugin goes under that user's
# ~/myagent. For a per-user install that is you; for an install made with sudo
# as the `myagent` service account:
#
#   sudo -u myagent bash connectors/install.sh
#
set -euo pipefail

SOURCE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
# Same precedence as server/app/config.py: specific override, then the common
# root, then the default under the user's home.
PLUGINS_DIR="${MYAGENT_PLUGINS:-${MYAGENT_HOME:-$HOME/myagent}/plugins}"
TARGET_DIR="$PLUGINS_DIR/connectors"

if [ "$(id -u)" = "0" ]; then
    echo "Do not run this as root: the plugin installs under the SERVICE user's home." >&2
    echo "For a service account:  sudo -u myagent bash $0" >&2
    echo "(Only the final service restart needs sudo, and it is asked for.)" >&2
    exit 1
fi

# The single most likely way to break this migration: the old standalone service
# still polling the same bot token. Telegram hands each update to exactly one
# getUpdates caller, so both halves look healthy while messages go missing.
if command -v systemctl >/dev/null 2>&1 && \
   systemctl is-active --quiet myagent-connectors 2>/dev/null; then
    cat >&2 <<'EOM'
The old standalone connectors service is still running.

Two pollers on the same bot token means Telegram delivers each message to only
one of them, at random, with no error on either side. Stop it first:

    sudo systemctl stop myagent-connectors
    sudo systemctl disable myagent-connectors

Then run this script again.
EOM
    exit 1
fi

# Which venv? The one the RUNNING service uses, not necessarily this checkout:
# on Linux the service runs from the install dir (this user's own unit, or the
# system-wide one), on macOS in place. The service manager knows; the path
# candidates are the fallback for an install with no service registered.
find_install_dir() {
    if [ -n "${MYAGENT_INSTALL_DIR:-}" ]; then
        echo "$MYAGENT_INSTALL_DIR"; return
    fi
    if command -v systemctl >/dev/null 2>&1; then
        local wd
        wd=$(systemctl --user show -p WorkingDirectory --value myagent 2>/dev/null || true)
        if [ -n "$wd" ] && [ -d "$wd" ]; then echo "$wd"; return; fi
        wd=$(systemctl show -p WorkingDirectory --value myagent 2>/dev/null || true)
        if [ -n "$wd" ] && [ -d "$wd" ]; then echo "$wd"; return; fi
    fi
    for candidate in "${MYAGENT_HOME:-$HOME/myagent}/bin" /opt/myagent "$(dirname -- "$SOURCE_DIR")"; do
        if [ -x "$candidate/server/.venv/bin/python" ]; then echo "$candidate"; return; fi
    done
    echo ""
}

INSTALL_DIR="$(find_install_dir)"
VENV_PY="$INSTALL_DIR/server/.venv/bin/python"
if [ -z "$INSTALL_DIR" ] || [ ! -x "$VENV_PY" ]; then
    echo "Could not find myagent's virtualenv." >&2
    echo "Install myagent first (./install.sh, or ./install.sh --dev for a dev checkout)," >&2
    echo "or set MYAGENT_INSTALL_DIR to its directory." >&2
    exit 1
fi
echo "myagent install: $INSTALL_DIR"

# The install itself is the core's (server/app/plugin_installer.py) — the same
# code Settings → Plugins runs, so there is one set of rules: staged copy and
# swap (the previous version is kept for a rollback), each requirements.txt
# into the server's virtualenv without --upgrade, and a check that the core
# still imports before the new code goes live.
if ! (cd "$INSTALL_DIR/server" && \
      "$VENV_PY" -m app.plugin_installer install --path "$SOURCE_DIR/plugin"); then
    echo "The plugin was NOT installed (see above). The service was not restarted." >&2
    exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "NOTE: ffmpeg is not on the PATH — voice notes need it."
    echo "      Debian/Ubuntu: sudo apt install ffmpeg | macOS: brew install ffmpeg"
fi

echo
RESTART="restart myagent yourself"
LOGS="the server log"
if [ -n "${MYAGENT_NO_RESTART:-}" ]; then
    # update.sh --code-only: the server restarts itself once the update is in.
    echo "Not restarting myagent: the caller does."
else
    echo "Restarting myagent so it picks the plugin up…"
    if command -v systemctl >/dev/null 2>&1 && \
       [ -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/myagent.service" ]; then
        systemctl --user restart myagent
        RESTART="systemctl --user restart myagent"; LOGS="journalctl --user -u myagent -f"
    elif command -v systemctl >/dev/null 2>&1 && [ -e /etc/systemd/system/myagent.service ]; then
        # Under `sudo -u myagent` the service account has no sudo of its own: say
        # what to run instead of failing on a password prompt that cannot be met.
        sudo -n systemctl restart myagent 2>/dev/null \
            || echo "Could not restart the system service from here — run: sudo systemctl restart myagent"
        RESTART="sudo systemctl restart myagent"; LOGS="journalctl -u myagent -f"
    elif command -v launchctl >/dev/null 2>&1 && \
         launchctl print "gui/$(id -u)/com.myagent.agent" >/dev/null 2>&1; then
        launchctl kickstart -k "gui/$(id -u)/com.myagent.agent"
        RESTART="launchctl kickstart -k gui/$(id -u)/com.myagent.agent"; LOGS="tail -f ~/Library/Logs/myagent.log"
    else
        echo "No managed service found — restart myagent yourself."
    fi
fi

cat <<EOM

Done. Configure your bots in the UI under #/connectors (the port is the one
install.sh printed; 8888 by default).
Logs:  $LOGS | grep connectors

The first voice note downloads a Whisper model (~464 MB) into
~/.cache/huggingface. To use a much smaller one, set in the service
environment: MYAGENT_WHISPER_MODEL=base

To uninstall (your bots and tokens stay in ~/myagent/connectors/):
    rm -rf $TARGET_DIR
    $RESTART
EOM
