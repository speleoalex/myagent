#!/bin/bash
# Update MyAgent from GitHub — without ever overwriting local work.
#
# Fetches this checkout's upstream (origin/<branch>) and compares by git
# ANCESTRY, never by date:
#   * GitHub strictly ahead                  -> fast-forward, then redeploy
#   * local commits GitHub doesn't have, or
#     uncommitted edits to tracked files     -> NOTHING is touched (exit 2)
#   * histories diverged                     -> nothing is touched (exit 2)
#   * up to date, but the installed copy is
#     behind this checkout                   -> redeploy
#
# Usage:
#   ./update.sh              # update this checkout (+ redeploy if installed,
#                            #   connectors plugin included)
#   ./update.sh --check      # report what would happen, change nothing
#   ./update.sh --no-deploy  # update the checkout but skip the deploy step
#   ./update.sh --code-only  # as the user a system unit runs as: redeploy the
#                            #   code only (install.sh --code-only), no restart
#
# Exit codes: 0 = updated or already up to date, 2 = skipped to protect
# local changes, 3 = this version changes the service unit, so --code-only
# cannot install it, 1 = error (no network, detached HEAD, not a git clone, ...).
set -e

CHECK=""
NO_DEPLOY=""
CODE_ONLY=""
while [ $# -gt 0 ]; do
    case "$1" in
        -n|--check)  CHECK=1 ;;
        --no-deploy) NO_DEPLOY=1 ;;
        --code-only) CODE_ONLY=1 ;;
        -h|--help)   sed -n '2,23p' "$0" | sed 's/^# \?//'; exit 0 ;;
        *)           echo "Unknown option: $1 (see $0 --help)" >&2; exit 1 ;;
    esac
    shift
done

cd "$(cd "$(dirname "$0")" && pwd)"

fail() { echo "ERROR: $*" >&2; exit 1; }
skip() { echo ""; echo "NOT UPDATED: $*"; exit 2; }

# git refuses a checkout owned by someone else ("dubious ownership"), and git
# run as root there would leave root-owned files in .git. So git always runs as
# the checkout's owner: under sudo (the service-account install, whose checkout
# belongs to `myagent` while the reinstall needs root) every git call below goes
# through `sudo -u <owner>`; any other user is told how to run it.
OWNER="$(stat -c %U . 2>/dev/null || stat -f %Su .)"
if [ "$(id -un)" != "$OWNER" ]; then
    [ "${EUID:-$(id -u)}" = "0" ] \
        || fail "$(pwd) belongs to '$OWNER': run it with sudo (git then runs as '$OWNER', the reinstall as root) or as '$OWNER'"
    git() { sudo -u "$OWNER" -H git "$@"; }
fi

# Where the installed copy is (INSTALL_DIR), and how to reinstall it (SUDO,
# REINSTALL_MODE; UNIT_USER for a system unit). Empty INSTALL_DIR: none found.
find_install() {
    INSTALL_DIR="${MYAGENT_INSTALL_DIR:-}"
    SUDO=""; REINSTALL_MODE=""; UNIT_USER=""
    if [ "$(uname)" = "Darwin" ]; then
        # In place: the checkout IS the install, never behind it.
        [ -f "$HOME/Library/LaunchAgents/com.myagent.agent.plist" ] && INSTALL_DIR="$(pwd)"
        return 0
    fi
    # WHERE the service runs is systemd's to answer, not ours to guess: an
    # install may have used MYAGENT_INSTALL_DIR, and there are two places to
    # look — a system unit (installed with sudo: service account or root) and
    # this user's own unit. Asking keeps an update from either skipping the
    # reinstall or silently relocating a working install. A system unit needs
    # sudo to rewrite; install.sh never takes it on its own.
    if [ -z "$INSTALL_DIR" ]; then
        INSTALL_DIR="$(systemctl --user show -p WorkingDirectory --value myagent 2>/dev/null || true)"
    fi
    # User-mode install that fell back to a system unit (no user session):
    # myagent-<user>. install.sh takes sudo itself for the unit, so run it as us.
    if [ -z "$INSTALL_DIR" ] && [ -e "/etc/systemd/system/myagent-$(id -un).service" ]; then
        INSTALL_DIR="$(systemctl show -p WorkingDirectory --value "myagent-$(id -un)" 2>/dev/null || true)"
    fi
    if [ -z "$INSTALL_DIR" ] && [ -e /etc/systemd/system/myagent.service ]; then
        INSTALL_DIR="$(systemctl show -p WorkingDirectory --value myagent 2>/dev/null || true)"
        SUDO="sudo"
        # install.sh as root asks "service account or root?": answer from the
        # unit that is already there instead of asking again.
        UNIT_USER="$(systemctl show -p User --value myagent 2>/dev/null || true)"
        if [ -z "$UNIT_USER" ] || [ "$UNIT_USER" = root ]; then
            REINSTALL_MODE="--as-root"
        else
            REINSTALL_MODE="--service-user $UNIT_USER"
        fi
    fi
    [ -d "$INSTALL_DIR" ] || INSTALL_DIR=""
}

# The commit the installed copy was made from (install.sh records it), when it
# is not this checkout's HEAD: an install step that stopped (--code-only and a
# changed unit, a failed pip) or --no-deploy left it behind.
installed_behind() {
    local installed
    [ -n "$INSTALL_DIR" ] && [ -f "$INSTALL_DIR/.install.json" ] || return 1
    installed="$(sed -n 's/.*"commit": *"\([0-9a-f]*\)".*/\1/p' "$INSTALL_DIR/.install.json")"
    [ -n "$installed" ] && [ "$installed" != "$(git rev-parse HEAD)" ] || return 1
    echo "$installed"
}

# Reinstall the installed copy from this checkout, if there is one.
deploy() {
    if [ -n "$NO_DEPLOY" ]; then
        echo "Deploy step skipped (--no-deploy)."
        exit 0
    fi
    if [ -z "$INSTALL_DIR" ]; then
        echo "No installed service found — checkout updated only. To install as a service: ./install.sh"
        exit 0
    fi
    echo ""
    if [ "$(uname)" = "Darwin" ]; then
        bash install.sh
    elif [ -n "$CODE_ONLY" ]; then
        # The unit's own user: install.sh finds the install dir in the unit and
        # refuses (exit 3) a version that changes it. Nothing is restarted.
        bash install.sh --code-only
    else
        echo "Reinstalling to $INSTALL_DIR..."
        # shellcheck disable=SC2086  # REINSTALL_MODE is two words on purpose
        $SUDO env MYAGENT_INSTALL_DIR="$INSTALL_DIR" bash install.sh ${REINSTALL_MODE:-}
    fi

    # The connectors plugin has its own installer (install.sh keeps it out of the
    # core copy), so the reinstall above leaves the INSTALLED plugin as it was:
    # the checkout would carry new plugin code that the server never runs. Refresh
    # it when it is installed under our own MyAgent home. A service account's
    # plugin lives in that account's home and is its to reinstall: say how.
    if [ -f connectors/install.sh ]; then
        PLUGIN_DIR="${MYAGENT_PLUGINS:-${MYAGENT_HOME:-$HOME/myagent}/plugins}/connectors"
        if [ -d "$PLUGIN_DIR" ]; then
            echo ""
            echo "Updating the connectors plugin in $PLUGIN_DIR..."
            # --code-only: the server restarts itself, the plugin need not ask.
            MYAGENT_NO_RESTART="$CODE_ONLY" bash connectors/install.sh
        elif [ -n "${UNIT_USER:-}" ] && [ "$UNIT_USER" != root ] && [ "$UNIT_USER" != "$(id -un)" ]; then
            UNIT_PLUGIN_DIR="$(getent passwd "$UNIT_USER" | cut -d: -f6)/myagent/plugins/connectors"
            if [ "${EUID:-$(id -u)}" = "0" ] && [ -d "$UNIT_PLUGIN_DIR" ]; then
                # The plugin installer refuses root; the account has no sudo to
                # restart the service with, so the restart is ours.
                echo ""
                echo "Updating the connectors plugin in $UNIT_PLUGIN_DIR..."
                sudo -u "$UNIT_USER" -H bash connectors/install.sh
                systemctl restart myagent
            else
                echo ""
                echo "If the connectors plugin is installed for '$UNIT_USER', refresh it too:"
                echo "    sudo -u $UNIT_USER bash $(pwd)/connectors/install.sh"
            fi
        fi
    fi
}

git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    || fail "$(pwd) is not a git checkout — updates need a clone of the repo (git clone https://github.com/speleoalex/myagent.git)"

BRANCH="$(git symbolic-ref --short -q HEAD)" \
    || fail "detached HEAD — check out a branch first (git checkout main)"
UPSTREAM="$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null || echo "origin/$BRANCH")"
REMOTE="${UPSTREAM%%/*}"

echo "=== MyAgent update ==="
echo "Checkout: $(pwd)"
echo "Branch:   $BRANCH (upstream: $UPSTREAM)"

git fetch --quiet "$REMOTE" \
    || fail "cannot fetch from '$REMOTE' — is the network up?"
git rev-parse -q --verify "$UPSTREAM^{commit}" >/dev/null \
    || fail "upstream '$UPSTREAM' does not exist on remote '$REMOTE'"

find_install
LOCAL="$(git rev-parse HEAD)"
REMOTE_SHA="$(git rev-parse "$UPSTREAM^{commit}")"
BASE="$(git merge-base HEAD "$UPSTREAM")" \
    || fail "no common history with $UPSTREAM"
DIRTY="$(git status --porcelain --untracked-files=no)"

if [ "$LOCAL" = "$REMOTE_SHA" ]; then
    echo "Already up to date: $(git log -1 --format='%h %s')."
    if [ -n "$DIRTY" ]; then
        echo "(There are uncommitted local edits; they are untouched.)"
        exit 0
    fi
    INSTALLED="$(installed_behind)" || exit 0
    echo "The installed copy is at ${INSTALLED:0:7}, behind this checkout."
    if [ -n "$CHECK" ]; then
        # The checkout holds the version to install, so --code-only can say now
        # whether it would refuse it (exit 3).
        if [ -n "$CODE_ONLY" ]; then bash install.sh --code-only --check; fi
        echo ""
        echo "(--check: would redeploy; nothing was changed)"
        exit 0
    fi
    deploy
    exit 0
fi

# Local ahead: every remote commit is already here -> local is NEWER.
if [ "$BASE" = "$REMOTE_SHA" ]; then
    echo ""
    echo "Local commits not on $UPSTREAM:"
    git log --oneline "$UPSTREAM..HEAD" | head -10
    skip "the local version is NEWER than GitHub — not overwriting. Push the commits, or discard them with: git reset --hard $UPSTREAM"
fi

# Diverged: both sides have commits the other lacks.
if [ "$BASE" != "$LOCAL" ]; then
    echo ""
    echo "Local-only commits:"
    git log --oneline "$UPSTREAM..HEAD" | head -5
    echo "GitHub-only commits:"
    git log --oneline "HEAD..$UPSTREAM" | head -5
    skip "local and GitHub histories have DIVERGED — not overwriting. Reconcile by hand (merge/rebase, or git reset --hard $UPSTREAM to take GitHub's version)."
fi

# From here on GitHub is strictly ahead.
if [ -n "$DIRTY" ]; then
    echo ""
    echo "Uncommitted local changes:"
    echo "$DIRTY" | head -10
    skip "there are local edits to tracked files — commit or stash them, then rerun."
fi

echo ""
echo "New on $UPSTREAM ($(git rev-list --count "HEAD..$UPSTREAM") commit(s)):"
git log --oneline "HEAD..$UPSTREAM" | head -15

if [ -n "$CHECK" ]; then
    echo ""
    echo "(--check: would fast-forward and redeploy; nothing was changed)"
    exit 0
fi

git merge --ff-only --quiet "$UPSTREAM"
echo "Checkout updated to $(git log -1 --format='%h %s')."
deploy
