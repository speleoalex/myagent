#!/bin/bash
# Install MyAgent — the single installer for every setup.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/speleoalex/myagent/main/install.sh | bash
#                                 # from nothing: fetches the repo into ./myagent first
#   ./install.sh                  # install + register the service (mode below)
#   ./install.sh --dev            # venv + deps in this checkout only, no service
#   ./install.sh --port N         # bind port (default: 8888, or the first free one)
#   ./install.sh --yes            # answer yes to every optional install
#   ./install.sh --no-optional    # never install optional system packages
#   sudo ./install.sh --service-user [NAME]   # root: create/use a service account
#   sudo ./install.sh --as-root               # root: run the service as root
#   ./install.sh --code-only [--check]
#                 # as the user a SYSTEM unit runs as (Settings -> Updates): the
#                 # code and its deps only, the unit left as it is; --check only
#                 # says whether this version can go in that way
#
# The mode follows who runs it, and where — no sudo is ever taken on its own:
#
#   plain user (Linux)   code in ~/myagent/bin, a systemd USER unit, the service
#                        runs as you on a free port. Without a systemd user
#                        session (su, ssh without lingering) it installs a SYSTEM
#                        unit myagent-<you> instead, User=you, via sudo.
#                        Several users on one machine
#                        get several independent instances, kept apart by plain
#                        POSIX permissions: nobody else can read your ~/myagent.
#   root (Linux)         asks: [1] create the service account `myagent` (default;
#                        code in /home/myagent/myagent/bin, state in
#                        /home/myagent/myagent, unit User=myagent) or [2] run as
#                        root (code in /opt/myagent, state in /root/myagent).
#   macOS                in place from this checkout, a per-user LaunchAgent.
#   --dev                in place, no service: run server/main.py by hand.
#
# Runtime state (config, tools, sessions, library, ...) always lives under the
# service user's ~/myagent (MYAGENT_HOME), outside the code, so re-running this
# script is safe. Optional dependencies are handled differently ON PURPOSE, and
# the rule is what the install COSTS the user, not where it lands: things that
# merely complete our own installation (libzim, numpy, onnxruntime) are just installed;
# things that change the machine (poppler, tesseract, ffmpeg, Node — root) or pull
# hundreds of MB over the network (fastembed and its model) are OFFERED with the
# exact command printed; library CONTENT (the .zim archives) is never downloaded
# here at all.
set -e

has() { command -v "$1" >/dev/null 2>&1; }

SERVICE_NAME="myagent"
LABEL="com.myagent.agent"                       # launchd label (macOS)
SOURCE_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="${PYTHON:-python3}"

REPO_URL="${MYAGENT_REPO_URL:-https://github.com/speleoalex/myagent.git}"
REPO_TARBALL="${MYAGENT_REPO_TARBALL:-https://codeload.github.com/speleoalex/myagent/tar.gz/refs/heads/main}"

# ======================================================== -1. bootstrap the code
# `curl -fsSL .../install.sh | bash` lands here with no repo around it: $0 is
# "bash", so SOURCE_DIR is merely the current directory and the copy step would
# cheerfully install THAT. When the sources are not next to this script, fetch
# them first and hand over to the real install.sh. The clone is left in ./myagent
# — exactly the tree the documented `git clone` produces, and the one update.sh
# needs later — rather than in a temp dir that would strand every future update.
if [ ! -f "$SOURCE_DIR/server/main.py" ]; then
    case " $* " in
        *" -h "*|*" --help "*)
            echo "MyAgent installer, bootstrapping from GitHub."
            echo "It fetches $REPO_URL into ./myagent and runs its install.sh."
            echo "For every option: clone the repo and run ./install.sh --help"
            exit 0 ;;
    esac
    CLONE_DIR="${MYAGENT_SRC_DIR:-$PWD/myagent}"
    echo "=== MyAgent install ==="
    echo "No sources next to this script — fetching MyAgent into $CLONE_DIR"
    if [ -e "$CLONE_DIR" ]; then
        if [ -f "$CLONE_DIR/install.sh" ] && [ -f "$CLONE_DIR/server/main.py" ]; then
            echo "  A checkout is already there — using it as is (update it with $CLONE_DIR/update.sh)."
        else
            echo "  $CLONE_DIR exists and is not a MyAgent checkout." >&2
            echo "  Move it aside, or clone where you want it and run its install.sh." >&2
            exit 1
        fi
    elif has git; then
        git clone --depth 1 "$REPO_URL" "$CLONE_DIR"
    elif has curl || has wget; then
        # No git: a snapshot installs and runs exactly the same, but update.sh
        # needs a clone — say so now rather than let it fail months from now.
        echo "  git not found — downloading a snapshot instead. It installs and runs"
        echo "  the same, but update.sh will not work: install git and re-clone for that."
        TMP_TGZ="$(mktemp)"
        if has curl; then curl -fsSL -o "$TMP_TGZ" "$REPO_TARBALL"
        else wget -qO "$TMP_TGZ" "$REPO_TARBALL"; fi
        mkdir -p "$CLONE_DIR"
        tar xzf "$TMP_TGZ" -C "$CLONE_DIR" --strip-components=1
        rm -f "$TMP_TGZ"
        chmod +x "$CLONE_DIR"/*.sh
    else
        echo "  Need git, curl or wget to fetch the sources." >&2
        exit 1
    fi
    # Piped into bash, stdin IS this script and is already spent: every prompt
    # would silently take its default (ask() returns no without a TTY). Give the
    # real run the terminal back when there is one — and only when opening it
    # actually works, so a cron-driven install keeps answering no to everything.
    if [ ! -t 0 ] && { : < /dev/tty; } 2>/dev/null; then
        exec "$CLONE_DIR/install.sh" "$@" < /dev/tty
    fi
    exec "$CLONE_DIR/install.sh" "$@"
fi

MODE=""                    # user | service | root | macos | dev
SERVICE_USER="myagent"
ASSUME_YES="${MYAGENT_ASSUME_YES:-}"
SKIP_OPTIONAL=""
PORT="${MYAGENT_PORT:-}"
WANT_SERVICE_USER=""
WANT_ROOT=""
CODE_ONLY=""
CHECK=""
while [ $# -gt 0 ]; do
    case "$1" in
        --dev)            MODE=dev ;;
        --as-root)        WANT_ROOT=1 ;;
        --code-only)      CODE_ONLY=1 ;;
        --check)          CHECK=1 ;;
        --service-user)   WANT_SERVICE_USER=1
                          if [ -n "$2" ] && [ "${2#-}" = "$2" ]; then SERVICE_USER="$2"; shift; fi ;;
        --port)           PORT="$2"; shift ;;
        --port=*)         PORT="${1#--port=}" ;;
        -y|--yes)         ASSUME_YES=1 ;;
        --no-optional)    SKIP_OPTIONAL=1 ;;
        -h|--help)        sed -n '2,33p' "$0" | sed 's/^# \?//'; exit 0 ;;
        *)                echo "Unknown option: $1 (see $0 --help)" >&2; exit 2 ;;
    esac
    shift
done
if [ -n "$PORT" ] && ! [ "$PORT" -ge 1 ] 2>/dev/null; then
    echo "--port needs a number, got '$PORT'" >&2; exit 2
fi
if [ -n "$CHECK" ] && [ -z "$CODE_ONLY" ]; then
    echo "--check goes with --code-only" >&2; exit 2
fi


# Ask only when there is someone to answer: no TTY (a container build, a pipe,
# a cron-driven install) behaves exactly like answering no, so automation never
# hangs on a prompt. Same wording as library/fetch.py, Italian yes included.
ask() {
    [ -n "$ASSUME_YES" ] && return 0
    [ -t 0 ] || return 1
    printf '  %s [y/N] ' "$1"
    read -r reply || return 1
    case "$reply" in [yY]|[yY][eE][sS]|[sS]|[sS][iI]) return 0 ;; *) return 1 ;; esac
}

# ============================================================ 0. pick the mode
IS_ROOT=""; [ "$(id -u)" -eq 0 ] && IS_ROOT=1
# User mode without a user session: system unit myagent-<user>. Known here for
# --code-only, found in step 4 otherwise.
USER_FALLBACK=""

if [ -n "$CODE_ONLY" ]; then
    # Settings runs this as the user a SYSTEM unit runs as (a service account,
    # or a user without a systemd session), who can neither rewrite nor restart
    # that unit, but owns the code: the server restarts itself afterwards. The
    # unit is read, never written, and it says which mode this is and where.
    if [ -n "$IS_ROOT" ] || [ "$(uname)" = "Darwin" ]; then
        echo "--code-only is for the user a systemd system unit runs as." >&2; exit 2
    fi
    SERVICE_USER="$(id -un)"
    SERVICE_NAME="myagent-$SERVICE_USER"; MODE=user; USER_FALLBACK=1
    if [ ! -e "/etc/systemd/system/$SERVICE_NAME.service" ]; then
        SERVICE_NAME=myagent; MODE=service; USER_FALLBACK=""
    fi
    if [ "$(systemctl show -p User --value "$SERVICE_NAME" 2>/dev/null)" != "$SERVICE_USER" ]; then
        echo "No systemd system unit runs MyAgent as $SERVICE_USER: nothing for --code-only." >&2
        exit 2
    fi
    MYAGENT_INSTALL_DIR="$(systemctl show -p WorkingDirectory --value "$SERVICE_NAME")"
elif [ "$(uname)" = "Darwin" ]; then
    if [ -n "$IS_ROOT" ]; then
        echo "On macOS run this as your own user: it installs a per-user LaunchAgent." >&2
        exit 1
    fi
    [ "$MODE" = dev ] || MODE=macos
elif [ "$MODE" = dev ]; then
    :
elif [ -n "$IS_ROOT" ]; then
    if [ -n "$WANT_ROOT" ]; then
        MODE=root
    elif [ -n "$WANT_SERVICE_USER" ] || [ -n "$ASSUME_YES" ] || ! [ -t 0 ]; then
        # No terminal to ask on: the service account is the safe default.
        MODE=service
    else
        echo "You are root. How should MyAgent run?"
        echo "  [1] as a dedicated service account '$SERVICE_USER' (recommended)"
        echo "      code in /home/$SERVICE_USER/myagent/bin, state in /home/$SERVICE_USER/myagent;"
        echo "      the agents' shell and file tools cannot touch other users' files."
        echo "  [2] as root"
        echo "      code in /opt/myagent, state in /root/myagent; the agents can do"
        echo "      ANYTHING on this machine. Only for a box that is MyAgent's alone."
        printf '  Choice [1/2] (default 1): '
        read -r reply || reply=""
        case "$reply" in 2) MODE=root ;; *) MODE=service ;; esac
    fi
else
    MODE=user
fi

# Per mode: where the code goes, who runs it, where its ~/myagent is, which
# systemctl talks to its unit. IN_PLACE = no copy, the checkout IS the install.
IN_PLACE=""
SYSTEMCTL=""
UNIT_FILE=""
IS_USER_UNIT=""            # set for a `systemctl --user` unit (plain user mode)
case "$MODE" in
    user)
        RUN_USER="$(id -un)"; RUN_HOME="$HOME"
        INSTALL_DIR="${MYAGENT_INSTALL_DIR:-${MYAGENT_HOME:-$HOME/myagent}/bin}"
        SYSTEMCTL="systemctl --user"
        UNIT_FILE="$HOME/.config/systemd/user/${SERVICE_NAME}.service"
        IS_USER_UNIT=1
        ;;
    service)
        RUN_USER="$SERVICE_USER"
        if ! id "$SERVICE_USER" >/dev/null 2>&1; then
            echo "Creating service account '$SERVICE_USER'..."
            NOLOGIN="$(command -v nologin || echo /usr/sbin/nologin)"
            useradd --system --create-home --home-dir "/home/$SERVICE_USER" \
                    --shell "$NOLOGIN" "$SERVICE_USER"
        fi
        RUN_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6)"
        INSTALL_DIR="${MYAGENT_INSTALL_DIR:-${MYAGENT_HOME:-$RUN_HOME/myagent}/bin}"
        SYSTEMCTL="systemctl"
        UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
        ;;
    root)
        RUN_USER="root"; RUN_HOME="/root"
        INSTALL_DIR="${MYAGENT_INSTALL_DIR:-/opt/myagent}"
        SYSTEMCTL="systemctl"
        UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
        ;;
    macos)
        RUN_USER="$(id -un)"; RUN_HOME="$HOME"; INSTALL_DIR="$SOURCE_DIR"; IN_PLACE=1
        UNIT_FILE="$HOME/Library/LaunchAgents/${LABEL}.plist"
        ;;
    dev)
        RUN_USER="$(id -un)"; RUN_HOME="$HOME"; INSTALL_DIR="$SOURCE_DIR"; IN_PLACE=1
        ;;
esac
if [ -n "$USER_FALLBACK" ]; then   # --code-only: the system unit of a user
    IS_USER_UNIT=""; SYSTEMCTL="systemctl"
    UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
fi
# Same precedence as server/app/config.py: MYAGENT_HOME wins over the default
# under the service user's home. When set explicitly it is also written into
# the unit, so the service and this report agree on where the state is.
STATE_HOME="${MYAGENT_HOME:-$RUN_HOME/myagent}"
VENV="$INSTALL_DIR/server/.venv"

echo "=== MyAgent install ==="
echo "Mode:    $MODE${CODE_ONLY:+ (code only: the service unit is left as it is)}"
echo "Source:  $SOURCE_DIR"
echo "Install: $INSTALL_DIR"
echo "State:   $STATE_HOME"
echo "User:    $RUN_USER"
echo ""

if [ "$MODE" = user ] && [ -z "$CODE_ONLY" ] && [ -e "/etc/systemd/system/${SERVICE_NAME}.service" ]; then
    echo "NOTE: a system-wide '$SERVICE_NAME' service exists on this machine (installed with"
    echo "      sudo). This install is separate: your own instance, under your own user."
    echo "      To update THAT one instead: sudo $0"
    echo ""
fi

# ================================================================ 0.5 preflight
# What a bare machine lacks INVISIBLY. Each of these kills the script several
# steps later with a message about something else entirely (`python3 -m venv`
# exits 1 telling you to apt-get something, rsync dies as "command not found"
# mid-install), so they are checked here and collected into ONE command.
# Detected once, here, because the optional-package step below needs the same.
PKG_MGR=""; PKG_CMD=""
if has apt-get;  then PKG_MGR=apt;    PKG_CMD="apt-get install -y"
elif has dnf;    then PKG_MGR=dnf;    PKG_CMD="dnf install -y"
elif has yum;    then PKG_MGR=dnf;    PKG_CMD="yum install -y"
elif has pacman; then PKG_MGR=pacman; PKG_CMD="pacman -S --needed --noconfirm"
elif has zypper; then PKG_MGR=zypper; PKG_CMD="zypper install -y"
elif has brew;   then PKG_MGR=brew;   PKG_CMD="brew install"
fi

# Fail on an old Python here rather than three steps later: the models use
# PEP-604 annotations (`bool | None`), so 3.9 creates the venv and installs the
# deps happily and then dies with a pydantic traceback at first import. Not part
# of the scan below: no package manager installs "a newer default python3".
if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    FOUND=$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo "none")
    echo "MyAgent needs Python 3.10+ (found: $FOUND)." >&2
    echo "Install it, or point this script at another interpreter:" >&2
    echo "  PYTHON=/usr/bin/python3.12 $0" >&2
    exit 1
fi

PRE_PKGS=""; PRE_WHY=""
need_pre() {   # need_pre <package name, or "" when we cannot name one> <what it is>
    PRE_WHY="${PRE_WHY:+$PRE_WHY, }$2"
    # An `if`, not `[ -n "$1" ] && ...`: with no package name that AND-list
    # returns 1, which under `set -e` ends the install right here, silently.
    if [ -n "$1" ]; then PRE_PKGS="${PRE_PKGS:+$PRE_PKGS }$1"; fi
}
preflight_scan() {
    PRE_PKGS=""; PRE_WHY=""
    # Debian and openSUSE ship a python3 whose venv cannot bootstrap pip. The
    # module imports; ensurepip is the half that is split out into a package.
    if ! "$PYTHON" -c 'import ensurepip' >/dev/null 2>&1; then
        case "$PKG_MGR" in
            apt|zypper) need_pre python3-venv "python3-venv (pip inside the virtualenv)" ;;
            *)          need_pre "" "the Python venv module (ensurepip)" ;;
        esac
    fi
    # Only the modes that copy need it; --dev and macOS install in place.
    if [ -z "$IN_PLACE" ] && ! has rsync; then
        need_pre rsync "rsync (copies the code into $INSTALL_DIR)"
    fi
}
preflight_scan
if [ -n "$PRE_WHY" ]; then
    echo "Missing prerequisites: $PRE_WHY"
    if [ -n "$PRE_PKGS" ] && [ -n "$PKG_CMD" ]; then
        # brew refuses to run as root, and apt & co. need it: same rule as the
        # optional packages below.
        PRE_SUDO=""
        if [ "$PKG_MGR" != brew ] && [ -z "$IS_ROOT" ] && has sudo; then PRE_SUDO="sudo "; fi
        echo "  Command: ${PRE_SUDO}${PKG_CMD} ${PRE_PKGS}"
        if [ -z "$SKIP_OPTIONAL" ] && ask "Install them now?"; then
            # Unquoted on purpose: the package list is passed by word splitting.
            ${PRE_SUDO}${PKG_CMD} ${PRE_PKGS} || true
            hash -r
            preflight_scan
        fi
    fi
    if [ -n "$PRE_WHY" ]; then
        echo "" >&2
        echo "Cannot continue without: $PRE_WHY" >&2
        echo "Install the above, then run this script again." >&2
        exit 1
    fi
    echo ""
fi

# ================================================== 0.6 the unit, --code-only
# The unit text lives here, before the copy, because --code-only compares it
# with the installed unit before copying anything; step 4 writes it.

unit_port() {   # port recorded in the existing unit/plist, if any
    case "$MODE" in
        macos) [ -f "$UNIT_FILE" ] && grep -A1 '<key>MYAGENT_PORT</key>' "$UNIT_FILE" \
                   | sed -n 's:.*<string>\([0-9]*\)</string>.*:\1:p' ;;
        *)     $SYSTEMCTL show -p Environment --value "$SERVICE_NAME" 2>/dev/null \
                   | tr ' ' '\n' | sed -n 's/^MYAGENT_PORT=//p' ;;
    esac
}

# Written into the unit only when the admin set it: the default is derived by
# the server from $HOME, which systemd sets from User=.
STATE_ENV=""
[ -n "$MYAGENT_HOME" ] && STATE_ENV="Environment=MYAGENT_HOME=$MYAGENT_HOME"
# --code-only asks whether THIS version's template would change the unit, so
# the settings are the installed unit's: MYAGENT_HOME may reach the service
# from a drop-in, and the unit must not look changed for it.
if [ -n "$CODE_ONLY" ]; then
    STATE_ENV="$(grep -m1 '^Environment=MYAGENT_HOME=' "$UNIT_FILE" || true)"
fi

systemd_unit() {   # the unit file, on stdout
    local edit_cmd wanted extra="" state_env="$STATE_ENV"
    if [ -n "$IS_USER_UNIT" ]; then
        edit_cmd="systemctl --user edit $SERVICE_NAME"; wanted="default.target"
    else
        # A user unit runs as its owner by definition; a system unit must say.
        edit_cmd="sudo systemctl edit $SERVICE_NAME"; wanted="multi-user.target"
        extra="User=$RUN_USER"
    fi
    # Group-writable files, so the admin in the service group can edit them.
    if [ "$MODE" = service ]; then extra="$extra
UMask=0002"; fi
    # The system unit of a user: HOME is derived from User= by systemd, but
    # say it anyway: explicit beats a surprise when the home is moved later.
    if [ -n "$USER_FALLBACK" ] && [ -z "$state_env" ]; then
        state_env="Environment=MYAGENT_HOME=$RUN_HOME/myagent"
    fi
    if [ -n "$state_env" ]; then extra="$extra
$state_env"; fi
    cat <<EOF
# GENERATED BY install.sh — REWRITTEN ON EVERY INSTALL (update.sh reinstalls
# too), so edits made here are silently lost. Customize with a drop-in instead,
# which every install leaves untouched:
#     $edit_cmd
# then add what you need, for example:
#     [Service]
#     Environment=MYAGENT_HOST=0.0.0.0            # expose on the LAN — set an API key FIRST
#     Environment=MYAGENT_API_KEY=change-me       # pin the key (Settings turns read-only);
#                                                 # normally set it in the UI instead: no restart
#     Environment=MYAGENT_SSL_CERTFILE=/etc/myagent/fullchain.pem
#     Environment=MYAGENT_SSL_KEYFILE=/etc/myagent/privkey.pem   # omit for a combined PEM
# and restart the service.
[Unit]
Description=MyAgent - AI Agent Platform
# network-online.target waits for actual connectivity (network.target does
# not), so the messaging connectors don't start before DNS is resolvable.
# They retry on their own anyway; this just avoids the noise at boot.
Wants=network-online.target
After=network.target network-online.target

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
ExecStart=$INSTALL_DIR/server/.venv/bin/python $INSTALL_DIR/server/main.py
Restart=on-failure
RestartSec=5
# SIGTERM to the server only: it stops its own tool processes. With the default
# (the whole cgroup) a background tool call died at the same instant and was
# reported as FAILED (exit -15) instead of interrupted by the restart.
KillMode=mixed
Environment=PYTHONUNBUFFERED=1
# The git checkout this copy came from: Settings -> Server checks for and
# installs updates by running its update.sh (the copy has no .git).
Environment="MYAGENT_SOURCE_DIR=$SOURCE_DIR"
$extra
# The API has no authentication by default and ships shell-executing tools: keep
# it on localhost unless you know what you are doing (or front it with an
# authenticating reverse proxy). Override in a drop-in (see header), not here.
Environment=MYAGENT_HOST=127.0.0.1
Environment=MYAGENT_PORT=$PORT

[Install]
WantedBy=$wanted
EOF
}

# What the unit does, without its comments: a version whose unit differs
# only in what it explains still installs with --code-only.
unit_settings() { grep -v -e '^[[:space:]]*#' -e '^[[:space:]]*$' || true; }

if [ -n "$CODE_ONLY" ]; then
    PORT="$(unit_port | head -1)"
    if [ "$(systemd_unit | unit_settings)" != "$(unit_settings < "$UNIT_FILE")" ]; then
        # A user's system unit is rewritten by install.sh run as that user (it
        # takes sudo itself); the service account's only by root.
        AS_ROOT=""; [ "$MODE" = service ] && AS_ROOT="sudo "
        echo ""
        echo "NOT INSTALLED: this version changes the service unit, which only root can rewrite."
        echo "Run on the server: cd $SOURCE_DIR && ${AS_ROOT}./update.sh"
        exit 3
    fi
    if [ -n "$CHECK" ]; then
        echo "The service unit stays as it is: this version installs with --code-only."
        exit 0
    fi
fi

# ============================================================ 1. copy the code
if [ -z "$IN_PLACE" ]; then
    echo "[1/5] Copying files..."
    # Refuse to install onto itself. This script is checkout tooling and is NOT
    # shipped into the install dir (see the exclude list), but MYAGENT_INSTALL_DIR
    # pointing at the checkout would make this a no-op that still rewrites the
    # unit and restarts the service: it LOOKS like an install while shipping
    # nothing. pwd -P so symlinks are seen through.
    src_real="$(cd "$SOURCE_DIR" && pwd -P)"
    dst_real="$(cd "$INSTALL_DIR" 2>/dev/null && pwd -P || echo "$INSTALL_DIR")"
    if [ "$src_real" = "$dst_real" ]; then
        echo "Source and install directory are the same: $src_real" >&2
        echo "Run install.sh from the git checkout — it copies FROM there INTO the" >&2
        echo "install dir (use --dev to set the checkout itself up)." >&2
        exit 1
    fi
    mkdir -p "$INSTALL_DIR"

    # Exclude list: everything git ignores, derived from the checkout itself, on
    # top of a static baseline that also covers a non-git source (tarball). The
    # static entries double as protection for build artifacts on the DESTINATION
    # (server/.venv and node_modules are created there below, and rsync --delete
    # never removes excluded paths).
    EXCLUDES="$(mktemp)"
    trap 'rm -f "$EXCLUDES"' EXIT
    {
        echo '.git'
        # Anchored like the tooling below: unanchored, 'connectors' also dropped
        # ui/pages/connectors/ (the channels pages) from the install.
        echo '/connectors'  # has its own installer (connectors/install.sh)
        echo '/satellite'   # installs on ANOTHER device (see satellite/README.md)
        echo '/browser-extension'  # loaded into a browser (see browser-extension/README.md)
        echo '/vscode-extension'   # installed in VS Code (see vscode-extension/README.md)
        echo '/contrib'     # add-ons and per-machine extras, installed on request (docs/ADDONS.md)
        # Checkout-side tooling: it operates ON a git clone, so in the install
        # dir it can only mislead (install.sh would install the install onto
        # itself — the guard above —, update.sh needs a .git that is not there,
        # tests/ is for developing this repo, the Docker files build an image
        # from the clone, jsconfig.json and types/ are what the editor checks
        # the UI's JSDoc types with, bench/ measures the harness against other
        # projects and needs their checkouts). Anchored: top level only.
        printf '%s\n' '/install.sh' '/uninstall.sh' '/update.sh' '/.gitignore' '/tests' \
            '/Dockerfile' '/docker-compose.yml' '/.dockerignore' '/jsconfig.json' '/types' \
            '/bench'
        # What DOES stay: library/ (fetch.py is what the report below tells the
        # user to run), docs/, README*.md and LICENSE.
        printf '%s\n' '.venv' '__pycache__' '*.pyc' 'node_modules' '.env' \
            '.claude' 'CLAUDE.md' '.playwright-mcp' '.ruff_cache' 'docs_local' \
            'TODO-internal.md'
        # safe.directory: as root inside a checkout owned by someone else git
        # refuses to run; -c writes nothing to any gitconfig. A non-git source
        # yields nothing and leaves the baseline in charge.
        git -C "$SOURCE_DIR" -c safe.directory="$SOURCE_DIR" -c core.quotePath=false \
            ls-files --others --ignored --exclude-standard --directory 2>/dev/null || true
    } > "$EXCLUDES"
    rsync -a --delete --exclude-from="$EXCLUDES" "$SOURCE_DIR/" "$INSTALL_DIR/"

    # Sweep what older installs left behind: --delete skips excluded paths, so
    # anything copied before its exclude existed would sit there forever. Only
    # names that are junk BY DEFINITION in the install dir — never server/.venv.
    # Safe: the guard above guarantees INSTALL_DIR is not the checkout.
    rm -rf "$INSTALL_DIR/.venv" "$INSTALL_DIR/.playwright-mcp" "$INSTALL_DIR/.ruff_cache" \
           "$INSTALL_DIR/docs_local" "$INSTALL_DIR/.claude" "$INSTALL_DIR/tests" \
           "$INSTALL_DIR/bench" \
           "$INSTALL_DIR/install.sh" "$INSTALL_DIR/uninstall.sh" "$INSTALL_DIR/update.sh" "$INSTALL_DIR/.gitignore" \
           "$INSTALL_DIR/setup.sh" "$INSTALL_DIR/deploy.sh" "$INSTALL_DIR/deploy-macos.sh"

    # Which install this copy is, and from which commit. A restore point of the
    # code is valid only for the install it was taken in, and a patch of the
    # code says which commit it applies to (server/app/restore_points.py).
    COMMIT="$(git -C "$SOURCE_DIR" -c safe.directory="$SOURCE_DIR" rev-parse HEAD 2>/dev/null || true)"
    printf '{"installed_at": "%s", "commit": "%s"}\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$COMMIT" > "$INSTALL_DIR/.install.json"
else
    echo "[1/5] In place: $INSTALL_DIR"
fi

# ============================================================ 2. python venv
echo "[2/5] Python venv..."
if [ ! -d "$VENV" ]; then
    "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/pip" install -q -r "$INSTALL_DIR/server/requirements.txt"

# libzim stays OUT of requirements.txt (the core list is deliberately four
# lines, and a platform with no wheel must not break the whole install) but it
# IS installed here: without it every library/* tool is dark, and that is the
# one feature which needs no internet at all. Best-effort, never fatal.
if ! "$VENV/bin/python" -c "import libzim" >/dev/null 2>&1; then
    echo "  Installing libzim (reads the offline .zim archives)..."
    if ! "$VENV/bin/pip" install -q libzim; then
        echo "  libzim could not be installed — the offline library stays disabled."
        echo "  Retry by hand: $VENV/bin/pip install libzim"
    fi
fi

# numpy, same rule and same reason: it is what the optional semantic index
# scores with. It usually arrives anyway as a dependency of faster-whisper, and
# that is exactly why it is asked for explicitly — an install without voice
# support would otherwise silently have no semantic search either.
if ! "$VENV/bin/python" -c "import numpy" >/dev/null 2>&1; then
    echo "  Installing numpy (semantic search over your documents)..."
    if ! "$VENV/bin/pip" install -q numpy; then
        echo "  numpy could not be installed — semantic search stays disabled"
        echo "  (keyword search is unaffected). Retry: $VENV/bin/pip install numpy"
    fi
fi

# onnxruntime + pillow: what remove_background (images/) runs its segmentation
# network and compositing with, and what paints the boxes over the names read in
# a picture before a masked call sends it (server/app/engine/picture_privacy.py).
# Same rule as numpy — a few tens of MB of wheels that only complete OUR
# install, so they are installed, not offered; the model they load is the
# 178 MB fetch and THAT is offered below. Non-fatal: without them the tool
# alone says what is missing, the rest of the app is unaffected, and a masked
# chat sends no picture at all rather than an uncovered one.
if ! "$VENV/bin/python" -c "import onnxruntime, PIL" >/dev/null 2>&1; then
    echo "  Installing onnxruntime + pillow (background removal in images, and the"
    echo "  boxes over the pictures of a masked chat)..."
    if ! "$VENV/bin/pip" install -q onnxruntime pillow; then
        echo "  onnxruntime/pillow could not be installed — remove_background stays"
        echo "  disabled, and a masked chat sends no pictures."
        echo "  Retry: $VENV/bin/pip install onnxruntime pillow"
    fi
fi

# pillow-heif: the HEIC photos of an iPhone. Pillow alone does not open them,
# and a masked chat would refuse the picture; the plugin is a wheel with
# libheif inside. Below 1.9 on purpose: 1.9 demands Pillow 13, and fastembed
# (the optional in-process embedder) holds Pillow below 13 — 1.8 works with
# both, and raises no conflict in the same venv. Installed on its own and
# best-effort: a platform without a wheel keeps remove_background and the boxes
# over every other picture, and only HEIC stays refused.
if ! "$VENV/bin/python" -c "import pillow_heif" >/dev/null 2>&1; then
    echo "  Installing pillow-heif (HEIC photos, covered like any other picture)..."
    if ! "$VENV/bin/pip" install -q 'pillow-heif<1.9'; then
        echo "  pillow-heif could not be installed — a HEIC photo is refused by a"
        echo "  masked chat and by the Try box of the settings."
        echo "  Retry: $VENV/bin/pip install 'pillow-heif<1.9'"
    fi
fi

# OpenCV: the faces in a picture, covered like the names when the switch is on
# (engine/face_detect.py drives YuNet, whose model ships with the app). ~50 MB,
# and the switch is OFF by default, so this is best-effort as well: a platform
# without a wheel keeps every other picture covered, leaves the faces off, and
# Settings -> Diagnostics installs it later with a button.
if ! "$VENV/bin/python" -c "import cv2" >/dev/null 2>&1; then
    echo "  Installing OpenCV (faces in a picture, covered when the switch is on)..."
    if ! "$VENV/bin/pip" install -q opencv-python-headless; then
        echo "  OpenCV could not be installed — faces stay off in the settings, and"
        echo "  every other picture is covered as before."
        echo "  Retry: $VENV/bin/pip install opencv-python-headless"
    fi
fi

# tokenizers: with onnxruntime and numpy, what rizzo-pii runs on (the privacy
# masking's in-process detector, server/app/engine/pii_ner.py). Same rule: a
# few MB that complete OUR install; the model is the download, offered below.
# Below 1: tokenizers 1.0 gives no character offsets, which pii_ner cuts the
# spans with. The check fails on a 1.x already installed, so it is replaced.
if ! "$VENV/bin/python" -c "import tokenizers; tokenizers.Tokenizer.encode" >/dev/null 2>&1; then
    echo "  Installing tokenizers (privacy masking: names found in this process)..."
    if ! "$VENV/bin/pip" install -q 'tokenizers<1'; then
        echo "  tokenizers could not be installed — the privacy masking keeps its rules"
        echo "  and dictionary. Retry: $VENV/bin/pip install 'tokenizers<1'"
    fi
fi

# piper-tts: the chat reads replies aloud with it (POST /api/chat/speak). Same
# rule as onnxruntime, which it runs on: wheels that only complete OUR install,
# so installed; the voice is the download, and that is offered below. Without
# either, the chat reads with the browser's own voice.
if ! "$VENV/bin/python" -c "import piper" >/dev/null 2>&1; then
    echo "  Installing piper-tts (spoken replies in the chat)..."
    if ! "$VENV/bin/pip" install -q piper-tts; then
        echo "  piper-tts could not be installed — the chat reads replies with the"
        echo "  browser's voice. Retry: $VENV/bin/pip install piper-tts"
    fi
fi

# fastembed: embeddings computed IN THIS PROCESS, so semantic search needs no
# endpoint, no pulled model and no registered config — one dropdown entry in
# Settings and it works. OFFERED rather than installed, unlike libzim and numpy
# above, for one reason: the model is a 241 MB download from Hugging Face on
# first use. Deciding to spend that (and the disk, and the CPU that indexing
# costs) is the user's, not ours — and an install that reaches out to a model
# host unasked would be a strange thing on an app that sells itself on working
# offline.
#
# 8 packages, no torch and no CUDA. The obvious alternative,
# sentence-transformers (what the doc_indexer project uses), resolves to 82
# packages including 15 nvidia wheels: measured, not assumed.
FASTEMBED_MODEL="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
if "$VENV/bin/python" -c "import fastembed" >/dev/null 2>&1; then
    echo "  fastembed already present (in-process embeddings)."
else
    echo "  Semantic search can embed in-process, with nothing to configure."
    echo "  It needs the optional 'fastembed' package (8 packages, no torch)."
    if ask "Install fastembed?"; then
        if "$VENV/bin/pip" install -q fastembed; then
            echo "  Installed. Choose 'In this process' under Settings -> Embedding model."
        else
            echo "  fastembed could not be installed — semantic search can still use"
            echo "  a local embedding endpoint. Retry: $VENV/bin/pip install fastembed"
        fi
    else
        echo "  Skipped. Later: $VENV/bin/pip install fastembed"
    fi
fi

# The model download, asked SEPARATELY from the package: someone may well want
# the code without 241 MB right now, and getting it out of the way here is only
# a convenience — the first index run downloads it anyway, in the background,
# under a service that throttles, nices and can be stopped. Runs as the service
# user so the cache lands in the right home, and never as a hard failure.
if "$VENV/bin/python" -c "import fastembed" >/dev/null 2>&1; then
    SEMINDEX="$INSTALL_DIR/server/tools/library/local_search/semindex.py"
    if ask "Download the embedding model now (241 MB)?"; then
        echo "  Fetching $FASTEMBED_MODEL ..."
        # As the SERVICE user and with its MYAGENT_HOME: under `sudo ./install.sh`
        # $HOME is /root, and a cache written there is one the service cannot
        # read — the same trap the library report already works around. --root
        # is required by the CLI but unused by --prefetch.
        PREFETCH_OK=1
        if [ "$RUN_USER" != "$(id -un)" ]; then
            sudo -u "$RUN_USER" MYAGENT_HOME="$STATE_HOME" \
                "$VENV/bin/python" "$SEMINDEX" --root "$INSTALL_DIR" \
                --prefetch --embed-local "$FASTEMBED_MODEL" || PREFETCH_OK=""
        else
            MYAGENT_HOME="$STATE_HOME" \
                "$VENV/bin/python" "$SEMINDEX" --root "$INSTALL_DIR" \
                --prefetch --embed-local "$FASTEMBED_MODEL" || PREFETCH_OK=""
        fi
        [ -n "$PREFETCH_OK" ] || \
            echo "  Could not fetch it now — the first index run will try again."
    else
        echo "  Skipped: the first semantic search downloads it in the background."
    fi
fi

# The background-removal model, offered on the same terms: 178 MB the first
# call would otherwise fetch inline, inside the tool's timeout, while the user
# waits in the chat — worth getting out of the way now. Same service-user and
# MYAGENT_HOME dance as above so it lands in the cache the service reads.
if "$VENV/bin/python" -c "import onnxruntime, PIL, numpy" >/dev/null 2>&1; then
    BGREMOVE="$INSTALL_DIR/server/tools/images/remove_background/remove_background.py"
    if ask "Download the background-removal model now (178 MB)?"; then
        BG_OK=1
        if [ "$RUN_USER" != "$(id -un)" ]; then
            sudo -u "$RUN_USER" MYAGENT_HOME="$STATE_HOME" \
                "$VENV/bin/python" "$BGREMOVE" --prefetch || BG_OK=""
        else
            MYAGENT_HOME="$STATE_HOME" "$VENV/bin/python" "$BGREMOVE" --prefetch || BG_OK=""
        fi
        [ -n "$BG_OK" ] || echo "  Could not fetch it now — the first remove_background call will try again."
    else
        echo "  Skipped: the first remove_background call downloads it (about a minute)."
    fi
fi

# The privacy masking's in-process detectors (Settings -> Privacy, catalog
# in server/app/engine/pii_ner.py), offered like the models above: about
# 400 MB each, pinned and checked by sha256. Ticking one in Settings
# downloads it anyway; offering it here only spares the wait. Downloaded once
# already (the folder before the catalog included): the ticked models whose
# pin changed are fetched without asking (nothing happens when the files
# match it), or masking would run degraded until its first call fetched
# them. Run from server/ so `app` imports, as the service user.
pii_download() {
    PII_OK=1
    if [ "$RUN_USER" != "$(id -un)" ]; then
        (cd "$INSTALL_DIR/server" && sudo -u "$RUN_USER" MYAGENT_HOME="$STATE_HOME" \
            "$VENV/bin/python" -m app.engine.pii_ner "$1") || PII_OK=""
    else
        (cd "$INSTALL_DIR/server" && MYAGENT_HOME="$STATE_HOME" \
            "$VENV/bin/python" -m app.engine.pii_ner "$1") || PII_OK=""
    fi
    [ -n "$PII_OK" ] || echo "  Could not fetch it now — ticking it in Settings retries."
}
if "$VENV/bin/python" -c "import onnxruntime, tokenizers, numpy" >/dev/null 2>&1; then
    PII_CACHE="${MYAGENT_CACHE:-$STATE_HOME/cache}/models"
    if [ -d "$PII_CACHE/pii" ] || [ -d "$PII_CACHE/rizzo-pii" ]; then
        pii_download --refresh
    elif ask "Download rizzo-pii for the privacy masking now (about 400 MB)?"; then
        pii_download --download
    else
        echo "  Skipped: choosing it in Settings -> Privacy downloads it."
    fi
fi

# A Piper voice in this machine's language ($LANG), offered like the models
# above: 20-140 MB from Hugging Face. Other voices, and which one reads each
# language, are chosen in Settings -> General -> Voice. The download is
# server/app/voices.py's, the same one the page uses: run from server/ so `app`
# imports, as the service user so the files land in its MYAGENT_HOME.
if "$VENV/bin/python" -c "import piper" >/dev/null 2>&1; then
    case "${LANG%%_*}" in
        it) VOICE="it_IT-paola-medium" ;;
        de) VOICE="de_DE-thorsten-medium" ;;
        fr) VOICE="fr_FR-siwis-medium" ;;
        es) VOICE="es_ES-davefx-medium" ;;
        *)  VOICE="en_US-lessac-medium" ;;
    esac
    voices_cli() {
        if [ "$RUN_USER" != "$(id -un)" ]; then
            (cd "$INSTALL_DIR/server" && sudo -u "$RUN_USER" MYAGENT_HOME="$STATE_HOME" \
                "$VENV/bin/python" -m app.voices "$@")
        else
            (cd "$INSTALL_DIR/server" && MYAGENT_HOME="$STATE_HOME" \
                "$VENV/bin/python" -m app.voices "$@")
        fi
    }
    if voices_cli check "$VOICE" 2>/dev/null; then
        echo "  Voice $VOICE already present (spoken replies)."
    elif ask "Download the voice $VOICE for spoken replies (60-110 MB)?"; then
        voices_cli download "$VOICE" \
            || echo "  Could not fetch it — Settings -> General -> Voice retries; until then the browser's voice reads."
    else
        echo "  Skipped: Settings -> General -> Voice downloads voices; until then the browser's voice reads."
    fi
fi

# ============================================================ 3. tools + deps
echo "[3/5] Tools..."
find "$INSTALL_DIR/server/tools" -name "run" -exec chmod +x {} \;

# Upgrading from before the web/ and self_management/ groups: these tools moved
# into group folders, but rsync --delete never removes an EXCLUDED path, so the
# old flat folders survive. Two shapes, both touching only the install dir:
#  - holding nothing but their node_modules: in the bundled catalog a folder
#    without a tool.json is a GROUP, so the leftover reads as an empty category
#    (plus a duplicate puppeteer tree on disk). No tool.json = not a tool.
#  - COMPLETE, old tool.json and run included: when the CHECKOUT itself still
#    has the ignored server/tools/browse_web/node_modules, `git ls-files
#    --ignored --directory` above lists the whole server/tools/browse_web/ as
#    an exclude, so rsync neither copies nor deletes anything under it. The
#    registry then serves the OLD flat copy (flat wins a duplicate id) and
#    warns at every scan. The grouped tool.json rsync just wrote is the proof
#    that the flat one is the leftover, so that is the second condition.
for pair in web/browse_web web/web_search web/web_research \
            self_management/manage_agents self_management/manage_tools; do
    stale="${pair#*/}"
    d="$INSTALL_DIR/server/tools/$stale"
    [ -d "$d" ] || continue
    if [ ! -e "$d/tool.json" ] || [ -e "$INSTALL_DIR/server/tools/$pair/tool.json" ]; then
        rm -rf "$d"
        echo "  Removed the pre-group leftover server/tools/$stale/"
    fi
done

# browse_web / web_search / web_screenshot / browser are Node scripts that need
# puppeteer-core. The others share browse_web's node_modules through a
# relative symlink (git does not preserve it: node_modules/ is ignored). Every
# Node tool of the group needs its link here: web_screenshot was added without
# one and failed with "Cannot find module 'puppeteer-core'" on every install
# but the checkout where the link had been made by hand (Orin, 2026-12-03).
# A function because the optional package step may install npm and has to come
# back here.
install_web_deps() {
    echo "  Installing web-tool dependencies (puppeteer-core)..."
    (cd "$INSTALL_DIR/server/tools/web/browse_web" && npm install --omit=dev --no-fund --no-audit --loglevel=error)
    for tool in web_search web_screenshot browser; do
        ln -sfn ../browse_web/node_modules "$INSTALL_DIR/server/tools/web/$tool/node_modules"
    done
}
if has npm; then
    install_web_deps
else
    echo "  npm not found — web tools (browse_web, web_search, web_research, web_screenshot, browser) disabled."
fi

# Everything here is a system binary that a TOOL shells out to, so installing it
# needs root and touches the machine outside MyAgent: we ask, and we print the
# command either way. Chromium is deliberately NOT offered — on Ubuntu the apt
# package is a snap shim that fails inside containers, and a headless server
# often does not want a browser at all; the report below keeps it visible.
echo "  Optional system dependencies:"
MISSING=""; PKGS=""      # PKG_MGR / PKG_CMD: detected in the preflight above
pkg_name() {   # one package name per (binary, manager); unknown manager → nothing
    case "$1:$PKG_MGR" in
        pdftotext:apt|pdftotext:dnf)     echo poppler-utils ;;
        pdftotext:pacman|pdftotext:brew) echo poppler ;;
        pdftotext:zypper)                echo poppler-tools ;;
        tesseract:apt|tesseract:zypper)  echo tesseract-ocr ;;
        tesseract:dnf|tesseract:pacman|tesseract:brew) echo tesseract ;;
        pandoc:*)                        echo pandoc ;;
        ffmpeg:*)                        echo ffmpeg ;;
        bwrap:*)                         echo bubblewrap ;;
        npm:apt|npm:pacman)              echo "nodejs npm" ;;
        npm:brew)                        echo node ;;
        npm:dnf|npm:zypper)              echo nodejs ;;
    esac
}
want() {  # want <binary> <feature name>
    has "$1" && return 0
    MISSING="${MISSING:+$MISSING, }$2"
    [ -n "$PKG_MGR" ] && PKGS="${PKGS:+$PKGS }$(pkg_name "$1")"
}
want pdftotext "PDF text extraction and search"
want tesseract "OCR"
want pandoc    "document conversion"
want ffmpeg    "audio transcription"
want npm       "web tools"
# macOS has its own (sandbox-exec, built in); bubblewrap is Linux only.
[ "$(uname)" = "Darwin" ] || want bwrap "sandbox for the agents' tools"

# brew must never run as root (it refuses, loudly and correctly); apt & co. need
# root, so borrow sudo when we are not root and it exists.
SUDO=""; INSTALLABLE=yes
if [ -z "$PKGS" ]; then INSTALLABLE=no
elif [ "$PKG_MGR" = brew ]; then [ -n "$IS_ROOT" ] && INSTALLABLE=no
elif [ -z "$IS_ROOT" ]; then
    if has sudo; then SUDO="sudo "; else INSTALLABLE=no; fi
fi
if [ -z "$MISSING" ]; then
    echo "    Nothing missing."
elif [ "$INSTALLABLE" = no ]; then
    echo "    Missing: $MISSING"
    echo "    Install them with your package manager to enable those tools."
else
    echo "    Missing: $MISSING"
    echo "    Command: ${SUDO}${PKG_CMD} ${PKGS}"
    if [ -n "$SKIP_OPTIONAL" ]; then
        echo "    Skipped (--no-optional)."
    elif ask "Install them now?"; then
        # Unquoted on purpose: the package list is passed by word splitting.
        if ${SUDO}${PKG_CMD} ${PKGS}; then
            hash -r          # bash caches command lookups; refresh has()
            if has npm && [ ! -e "$INSTALL_DIR/server/tools/web/browse_web/node_modules" ]; then
                install_web_deps
            fi
        else
            echo "    Installation failed — run the command above by hand."
        fi
    fi
fi

# --code-only stops here: what follows changes ownership, the unit and the
# service, and the service restarts itself (routers/system.py).
if [ -n "$CODE_ONLY" ]; then
    echo ""
    echo "=== Code refreshed in $INSTALL_DIR ==="
    echo "The service runs it once it restarts; the unit was left as it is."
    exit 0
fi

# Ownership: the venv and npm deps were just created by root. "$RUN_USER:" is
# that user's login group — a hardcoded group of the same name exists on Debian
# but not everywhere, and with set -e a missing group would kill the install.
if [ -n "$IS_ROOT" ] && [ -z "$IN_PLACE" ]; then
    chown -R "$RUN_USER:" "$INSTALL_DIR"
fi
if [ "$MODE" = service ]; then
    # The admin who ran this keeps a way in without sudo: member of the service
    # group, group-writable state tree with setgid so new directories inherit
    # the group, and UMask=0002 in the unit so new files are group-writable too.
    # Other users get nothing (o-rwx). Secrets stay 0600 by the server's own
    # doing, so they still take sudo — that is the point of them.
    mkdir -p "$STATE_HOME"
    chown -R "$RUN_USER:" "$STATE_HOME"
    chmod -R g+rwX,o-rwx "$STATE_HOME"
    find "$STATE_HOME" -type d -exec chmod g+s {} +
    # A login shell needs to traverse /home/myagent to reach ~/myagent inside.
    chmod g+x "$RUN_HOME" 2>/dev/null || true
    if [ -n "$SUDO_USER" ] && [ "$SUDO_USER" != root ]; then
        usermod -aG "$RUN_USER" "$SUDO_USER"
        ADMIN_IN_GROUP="$SUDO_USER"
    fi
fi

# ============================================================ 4. the service
# Port: explicit > what the existing unit already uses (unit_port, above) >
# first free from 8888. The probe binds for real, as uvicorn will (SO_REUSEADDR,
# on all interfaces so a listener on any address counts): an explicit port in
# TIME_WAIT reads free, and a real listener still fails it. That is why our own
# unit is stopped FIRST — otherwise the instance we are about to restart would
# make every install hop a port.
port_free() {
    "$VENV/bin/python" - "$1" <<'PYEOF'
import socket, sys
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    s.bind(("0.0.0.0", int(sys.argv[1])))
except OSError:
    sys.exit(1)
PYEOF
}
stop_service() {
    case "$MODE" in
        macos) launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || launchctl unload "$UNIT_FILE" 2>/dev/null || true ;;
        *)     $SYSTEMCTL stop "$SERVICE_NAME" 2>/dev/null || true ;;
    esac
}
pick_port() {
    stop_service
    if [ -z "$PORT" ]; then PORT="$(unit_port | head -1)"; fi
    if [ -n "$PORT" ]; then
        port_free "$PORT" || echo "  WARNING: port $PORT is in use by another process; the service will fail to bind until it is free."
        return
    fi
    PORT=8888
    while ! port_free "$PORT"; do PORT=$((PORT + 1)); done
    if [ "$PORT" -ne 8888 ]; then echo "  Port 8888 is taken — using $PORT."; fi
}

HAVE_SYSTEMD=""
case "$MODE" in
    user)  systemctl --user show-environment >/dev/null 2>&1 && HAVE_SYSTEMD=1 ;;
    service|root) has systemctl && HAVE_SYSTEMD=1 ;;
esac

# User mode without a user session (typical of `su - user` or a plain ssh login
# without lingering: no XDG_RUNTIME_DIR, `systemctl --user` cannot talk to a
# manager). First retry with the standard runtime dir; if there is still no
# session, fall back to a SYSTEM unit named myagent-<user> that runs as this
# user (User=). It needs sudo once to write the unit, survives logout and
# starts at boot — which a user unit without lingering would not anyway.
if [ "$MODE" = user ] && [ -z "$HAVE_SYSTEMD" ]; then
    if [ -z "${XDG_RUNTIME_DIR:-}" ] && [ -d "/run/user/$(id -u)" ]; then
        export XDG_RUNTIME_DIR="/run/user/$(id -u)"
        export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
        systemctl --user show-environment >/dev/null 2>&1 && HAVE_SYSTEMD=1
    fi
fi
if [ "$MODE" = user ] && [ -z "$HAVE_SYSTEMD" ] && has systemctl && [ -d /etc/systemd/system ]; then
    if sudo -n true 2>/dev/null || { [ -t 0 ] && echo "  No systemd user session: a system unit needs sudo." && sudo -v; }; then
        USER_FALLBACK=1; HAVE_SYSTEMD=1; IS_USER_UNIT=""
        SERVICE_NAME="myagent-$RUN_USER"
        SYSTEMCTL="sudo systemctl"
        UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
        echo "  No systemd user session — installing system unit '$SERVICE_NAME' (runs as $RUN_USER)."
    fi
fi

unit_write() {   # stdin -> $UNIT_FILE; /etc needs sudo
    if [ -n "$USER_FALLBACK" ]; then sudo tee "$UNIT_FILE" >/dev/null; else cat > "$UNIT_FILE"; fi
}

write_systemd_unit() {
    [ -n "$USER_FALLBACK" ] || mkdir -p "$(dirname "$UNIT_FILE")"
    systemd_unit | unit_write
}

write_plist() {
    local state_block=""
    [ -n "$MYAGENT_HOME" ] && state_block="        <key>MYAGENT_HOME</key>
        <string>$MYAGENT_HOME</string>"
    mkdir -p "$(dirname "$UNIT_FILE")" "$HOME/Library/Logs"
    cat > "$UNIT_FILE" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>${INSTALL_DIR}/server/.venv/bin/python</string>
        <string>${INSTALL_DIR}/server/main.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${INSTALL_DIR}</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PYTHONUNBUFFERED</key>
        <string>1</string>
        <key>MYAGENT_SOURCE_DIR</key>
        <string>${SOURCE_DIR}</string>
$state_block
        <!-- The API has no authentication and ships shell-executing tools:
             keep it on localhost unless you know what you are doing. -->
        <key>MYAGENT_HOST</key>
        <string>127.0.0.1</string>
        <key>MYAGENT_PORT</key>
        <string>${PORT}</string>
        <!-- Serve HTTPS directly, without a reverse proxy (needed to install
             the UI as an app from another device; the certificate must be
             TRUSTED; omit MYAGENT_SSL_KEYFILE for a combined PEM):
        <key>MYAGENT_SSL_CERTFILE</key>
        <string>/usr/local/etc/myagent/fullchain.pem</string>
        <key>MYAGENT_SSL_KEYFILE</key>
        <string>/usr/local/etc/myagent/privkey.pem</string>
        -->
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
    </dict>
    <key>StandardOutPath</key>
    <string>$HOME/Library/Logs/myagent.log</string>
    <key>StandardErrorPath</key>
    <string>$HOME/Library/Logs/myagent.err.log</string>
</dict>
</plist>
EOF
}

# Stop a dev instance started by hand, from either the install dir or the
# checkout: the pattern matches the script path whether launched relative
# ("server/main.py") or absolute (what ExecStart uses) — matching only one form
# leaves a process holding the port, and the restart then fails for a reason
# nobody can see from here.
kill_dev_instances() {
    pkill -f "$INSTALL_DIR/server/.venv/bin/python .*main\.py" 2>/dev/null || true
    pkill -f "$SOURCE_DIR/server/.venv/bin/python .*main\.py" 2>/dev/null || true
    sleep 1
}

# A unit that crash-loops (a venv missing a dep, a port stolen between the probe
# and the start, a drop-in with a typo) leaves systemd content and this script
# printing "Install complete" — the user then meets the failure in the browser,
# with no idea where to look. So: ask the server itself. An HTTP error still
# means a server that is up and answering (401, with an API key pinned), which
# is why only a connection failure counts as "not there yet".
http_alive() {
    "$VENV/bin/python" - "$1" <<'PYEOF' 2>/dev/null
import sys, urllib.error, urllib.request
try:
    urllib.request.urlopen(sys.argv[1], timeout=2)
except urllib.error.HTTPError:
    pass
except Exception:
    sys.exit(1)
PYEOF
}
wait_for_service() {
    # Bounded by the CLOCK, not by a number of attempts: a server that accepts the
    # connection and then never answers costs a full 2s timeout per probe, so
    # thirty tries would be over a minute of apparent hang at the end of install.
    local deadline=$((SECONDS + 20))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if http_alive "http://127.0.0.1:$PORT/"; then return 0; fi
        sleep 0.5
    done
    return 1
}

SERVICE_INSTALLED=""
case "$MODE" in
    dev)
        echo "[4/5] No service (--dev)."
        ;;
    macos)
        echo "[4/5] Installing LaunchAgent..."
        pick_port
        write_plist
        kill_dev_instances
        UID_NUM="$(id -u)"
        if launchctl bootstrap "gui/${UID_NUM}" "$UNIT_FILE" 2>/dev/null; then
            launchctl kickstart -k "gui/${UID_NUM}/${LABEL}" 2>/dev/null || true
        else
            launchctl unload "$UNIT_FILE" 2>/dev/null || true
            launchctl load "$UNIT_FILE"
        fi
        SERVICE_INSTALLED=1
        ;;
    *)
        if [ -z "$HAVE_SYSTEMD" ]; then
            echo "[4/5] No systemd$([ "$MODE" = user ] && echo ' user session') available — no service installed."
            [ -n "$PORT" ] || PORT=8888
        else
            echo "[4/5] Installing systemd service..."
            pick_port
            write_systemd_unit
            kill_dev_instances
            $SYSTEMCTL daemon-reload
            $SYSTEMCTL enable "$SERVICE_NAME"
            $SYSTEMCTL restart "$SERVICE_NAME"
            SERVICE_INSTALLED=1
        fi
        ;;
esac

HEALTH_OK=""
if [ -n "$SERVICE_INSTALLED" ]; then
    printf '  Waiting for the service to answer on port %s... ' "$PORT"
    if wait_for_service; then HEALTH_OK=1; echo "ok"; else echo "no answer"; fi
fi

# ============================================================ 5. report
echo "[5/5] LLM backend and optional features:"

# A backend is the one NON-optional dependency, so it is reported first. Probed
# with the venv's Python and urllib (no curl, which can be absent; no httpx, to
# stay independent of the deps just installed). Read-only, localhost, ~3s worst
# case — not a download, so "install.sh never fetches content" holds. The
# `|| true` matters: `set -e` would abort on a failed substitution.
LLM_INFO=$("$VENV/bin/python" - <<'PYEOF' 2>/dev/null || true
import json, urllib.request

def get(url, timeout=1.5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())

try:
    n = len(get("http://localhost:11434/api/tags").get("models") or [])
    print(f"ok|Ollama, {n} model(s)" if n else "empty|Ollama is running but has no models")
except Exception:
    try:
        urllib.request.urlopen("http://localhost:8080/health", timeout=1.5).read()
        print("ok|llama.cpp at localhost:8080")
    except Exception:
        print("")
PYEOF
)
LLM_STATE="${LLM_INFO%%|*}"
LLM_TEXT="${LLM_INFO#*|}"
if [ "$LLM_STATE" = "ok" ]; then
    echo "  [ok] LLM backend          ($LLM_TEXT)"
elif [ "$LLM_STATE" = "empty" ]; then
    echo "  [--] LLM backend          ($LLM_TEXT — run 'ollama pull qwen3:4b')"
elif has ollama || [ -d "/Applications/Ollama.app" ]; then
    echo "  [--] LLM backend          (Ollama installed but not running — run 'ollama serve')"
else
    echo "  [--] LLM backend          (install Ollama, or start a llama.cpp server)"
fi

if has chromium || has chromium-browser || has google-chrome || has google-chrome-stable \
   || [ -n "$PUPPETEER_EXECUTABLE_PATH" ] \
   || [ -d "/Applications/Google Chrome.app" ] || [ -d "/Applications/Chromium.app" ]; then
    CHROME=yes; else CHROME=no; fi
if has npm && [ "$CHROME" = yes ]; then
    echo "  [ok] web browsing/search  (Node + Chrome/Chromium)"
else
    # Name only what is actually missing: a flat "needs Node.js + Chrome" reads
    # as two gaps when there is one, and Node is the half we can install.
    NEED=""
    has npm || NEED="Node.js"
    [ "$CHROME" = yes ] || NEED="${NEED:+$NEED + }Chrome/Chromium"
    echo "  [--] web browsing/search  (needs $NEED)"
fi
if has pdftotext; then echo "  [ok] PDF text + search    (poppler-utils)"
else echo "  [--] PDF text + search    (install poppler-utils)"; fi
if has tesseract; then echo "  [ok] OCR                  (tesseract)"
else echo "  [--] OCR                  (install tesseract)"; fi
# A masked chat covers the names it reads in a picture: tesseract reads them,
# Pillow paints over them. Without either, the picture is not sent (the chat
# says so under the reply), never sent uncovered.
if has tesseract && "$VENV/bin/python" -c "import PIL" >/dev/null 2>&1; then
    echo "  [ok] picture masking      (tesseract + Pillow)"
else
    echo "  [--] picture masking      (needs tesseract and Pillow: a masked chat"
    echo "                             sends no pictures without them)"
fi
# The faces in a picture (engine/face_detect.py, covered like the names when
# the switch is on). OpenCV is installed above, best-effort; the model ships
# with the app. Without it the switch's default stands and nothing is lost.
if "$VENV/bin/python" -c "import cv2" >/dev/null 2>&1; then
    echo "  [ok] face masking         (OpenCV + YuNet)"
else
    echo "  [--] face masking         (off in the settings; Settings -> Diagnostics"
    echo "                             installs OpenCV to switch it on)"
fi
if has pandoc; then echo "  [ok] document conversion  (pandoc)"
else echo "  [--] document conversion  (install pandoc)"; fi
if has ffmpeg; then echo "  [ok] audio transcription  (ffmpeg)"
else echo "  [--] audio transcription  (install ffmpeg)"; fi
# Presence only: whether it really confines is proved by the server at first
# use (user namespaces can be switched off with bubblewrap installed).
if [ "$(uname)" = "Darwin" ]; then
    if [ -x /usr/bin/sandbox-exec ]; then echo "  [ok] tool sandbox         (sandbox-exec)"
    else echo "  [--] tool sandbox         (sandbox-exec not found)"; fi
elif has bwrap; then echo "  [ok] tool sandbox         (bubblewrap)"
else echo "  [--] tool sandbox         (install bubblewrap)"; fi

# The offline library is content, not code: never downloaded here (gigabytes,
# onto a disk only the user can pick). Report the state and name the command,
# resolved against the SERVICE user's home — as root, $HOME is /root while the
# library belongs to whoever the service runs as. -L: an assembled library
# links its big archives in from another disk, as the library tools' walk does.
LIB_DIR="${MYAGENT_LIBRARY:-$STATE_HOME/library}"
CMD_AS=""
[ "$RUN_USER" != "$(id -un)" ] && CMD_AS="sudo -u $RUN_USER "
ZIM_COUNT=$(find -L "$LIB_DIR" -maxdepth 2 -name '*.zim' 2>/dev/null | wc -l)
if ! "$VENV/bin/python" -c "import libzim" >/dev/null 2>&1; then
    echo "  [--] offline library      (libzim missing: $VENV/bin/pip install libzim)"
elif [ "$ZIM_COUNT" -gt 0 ]; then
    echo "  [ok] offline library      ($ZIM_COUNT archive(s) in $LIB_DIR)"
else
    echo "  [--] offline library      (libzim ready, no archives yet)"
fi

# Semantic search needs numpy AND an embedding model the user has to choose;
# naming only what is actually missing keeps the line actionable — the flat
# "needs numpy + a model" version sent people to install numpy they already had.
# The CHOICE is read from settings.json, not assumed: reporting "ready, go pick
# it" to someone who picked it three days ago reads as "your setting was lost"
# and sends them to redo a step (observed on this machine, 2026-08-27).
CONF_JSON="${MYAGENT_CONFIG:-$STATE_HOME/config}/settings.json"
EMBED_ID=""
if [ -f "$CONF_JSON" ]; then
    EMBED_ID=$("$VENV/bin/python" -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get("embedding_model_id") or "")
except Exception: pass' "$CONF_JSON" 2>/dev/null || true)
fi
HAS_FASTEMBED=0
"$VENV/bin/python" -c "import fastembed" >/dev/null 2>&1 && HAS_FASTEMBED=1

if ! "$VENV/bin/python" -c "import numpy" >/dev/null 2>&1; then
    echo "  [--] semantic search      (numpy missing: $VENV/bin/pip install numpy)"
elif [ "$EMBED_ID" = "local" ] && [ "$HAS_FASTEMBED" = 0 ]; then
    # Set to in-process but the package is gone (a rebuilt venv): name THAT,
    # or the user goes looking in Settings, where it already says the right thing.
    echo "  [--] semantic search      (set to in-process, but fastembed is missing:"
    echo "                             $VENV/bin/pip install fastembed)"
elif [ "$EMBED_ID" = "local" ]; then
    echo "  [ok] semantic search      (in this process, no endpoint)"
elif [ -n "$EMBED_ID" ]; then
    echo "  [ok] semantic search      (embedding model '$EMBED_ID')"
elif [ "$HAS_FASTEMBED" = 1 ]; then
    echo "  [--] semantic search      (ready: pick 'In this process' under"
    echo "                             Settings -> Embedding model)"
else
    echo "  [--] semantic search      (optional: $VENV/bin/pip install fastembed,"
    echo "                             or pull a local embedding model such as"
    echo "                             ollama pull embeddinggemma:300m, then"
    echo "                             pick it in Settings)"
fi

# Background removal: the packages are ours to install, the model is a download
# the tool repeats on its own — so only the packages make the line "off".
BG_MODEL="${MYAGENT_CACHE:-$STATE_HOME/cache}/models/isnet-general-use.onnx"
if ! "$VENV/bin/python" -c "import onnxruntime, PIL, numpy" >/dev/null 2>&1; then
    echo "  [--] background removal   (onnxruntime/pillow missing: $VENV/bin/pip install onnxruntime pillow numpy)"
elif [ -s "$BG_MODEL" ]; then
    echo "  [ok] background removal   (model cached)"
else
    echo "  [ok] background removal   (model fetched on first use, 178 MB)"
fi

echo ""
if [ -n "$SERVICE_INSTALLED" ] && [ -z "$HEALTH_OK" ]; then
    echo "=== Installed, but the service is NOT answering ==="
    echo "Nothing replied on http://127.0.0.1:$PORT within 20 seconds. Last log lines:"
    case "$MODE" in
        macos) tail -n 20 "$HOME/Library/Logs/myagent.err.log" 2>/dev/null | sed 's/^/  /' ;;
        *)     JC="journalctl"
               [ -n "$IS_USER_UNIT" ] && JC="journalctl --user"
               [ -n "$USER_FALLBACK" ] && JC="sudo journalctl"
               $JC -u "$SERVICE_NAME" -n 20 --no-pager 2>/dev/null | sed 's/^/  /' ;;
    esac
    echo ""
else
    echo "=== Install complete ==="
fi
case "$MODE" in
    dev)
        echo "Run:  $VENV/bin/python $INSTALL_DIR/server/main.py"
        echo "Then open http://127.0.0.1:8888  (MYAGENT_PORT=N to change the port)"
        ;;
    macos)
        echo "URL:     http://127.0.0.1:$PORT"
        echo "Status:  launchctl print gui/$(id -u)/${LABEL} | grep state"
        echo "Logs:    tail -f \"$HOME/Library/Logs/myagent.log\""
        echo "Stop:    launchctl bootout gui/$(id -u)/${LABEL}"
        ;;
    *)
        if [ -z "$SERVICE_INSTALLED" ]; then
            echo "Run:  $VENV/bin/python $INSTALL_DIR/server/main.py"
            echo "Then open http://127.0.0.1:$PORT"
        else
            SC="$SYSTEMCTL"; JC="journalctl"; [ -n "$IS_USER_UNIT" ] && JC="journalctl --user"
            echo "URL:     http://127.0.0.1:$PORT"
            echo "Service: $SC status $SERVICE_NAME"
            echo "Logs:    $JC -u $SERVICE_NAME -f"
            # The unit was just rewritten: reassure that drop-ins (the supported
            # way to configure the service) are still there.
            DROPIN_DIR="${UNIT_FILE}.d"
            if ls "$DROPIN_DIR"/*.conf >/dev/null 2>&1; then
                echo "Drop-ins: $(cd "$DROPIN_DIR" && echo *.conf) (kept — your settings live there)"
            elif [ -n "$IS_USER_UNIT" ]; then
                echo "To customize (LAN, API key, TLS, debug): systemctl --user edit $SERVICE_NAME"
            else
                echo "To customize (LAN, API key, TLS, debug): sudo systemctl edit $SERVICE_NAME"
            fi
            if [ -n "$USER_FALLBACK" ]; then
                echo ""
                echo "Installed as a system unit running as $RUN_USER (no systemd user session was"
                echo "available): it keeps running after logout and starts at boot."
            fi
            if [ -n "$IS_USER_UNIT" ]; then
                # A user unit dies with the login session unless the user lingers.
                LINGER="$(loginctl show-user "$RUN_USER" -p Linger --value 2>/dev/null || echo unknown)"
                if [ "$LINGER" != yes ]; then
                    echo ""
                    echo "The service stops when you log out. To keep it running (boot included):"
                    echo "  loginctl enable-linger $RUN_USER      (may need sudo)"
                fi
            fi
            if [ "$MODE" = root ]; then
                echo ""
                echo "WARNING: the service runs as root. Every agent with shell_exec or a file"
                echo "         tool can do anything on this machine. Keep MYAGENT_HOST=127.0.0.1."
            fi
            if [ -n "$ADMIN_IN_GROUP" ]; then
                echo ""
                echo "'$ADMIN_IN_GROUP' was added to group '$RUN_USER' and can read/edit $STATE_HOME"
                echo "without sudo after the next login (secrets stay 0600, as they should)."
            fi
        fi
        ;;
esac

# Without a model MyAgent starts and looks healthy, and the first message is
# the thing that fails. Say so here, while the user is still in the terminal.
if [ "$LLM_STATE" != "ok" ]; then
    echo ""
    echo "No LLM backend yet — MyAgent needs one to answer. Either:"
    echo "  Ollama:    install from https://ollama.com, then 'ollama pull qwen3:4b'"
    echo "  llama.cpp: llama-server -m <model.gguf> --port 8080 --jinja"
    echo "Or add a remote API key under Models once the UI is open."
fi
if [ "$ZIM_COUNT" -eq 0 ]; then
    echo ""
    echo "No offline knowledge yet. To give the agents a starting library"
    echo "(~1.4 GB: emergency medicine, water, food, repair):"
    echo "  ${CMD_AS}$INSTALL_DIR/library/fetch.py --list"
    echo "  ${CMD_AS}$INSTALL_DIR/library/fetch.py --preset base [--dest /path/on/another/disk]"
fi
