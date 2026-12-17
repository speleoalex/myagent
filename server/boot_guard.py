"""The way back from code that does not run: a trial, and the guard at boot.

After a change to the code (manage_code apply, or a restore of the code part)
the server runs on trial. ``.trial.json`` beside ``server/`` says which archive
holds the code from before, whether a start with the new code got as far as
being ready, and, for a timed trial, by when the user must keep it.

``guard()`` runs in the first lines of main.py, before ``app`` is imported:
``app.config`` may be the very file that is broken, so this module uses the
standard library only and finds everything from ``__file__`` and the trial
file. It puts the old code back when the previous start never became ready
(the service manager then starts us again a few seconds after the crash) or
when a timed trial has run out with the server down. The running server
watches the deadline itself (routers/restore.py).

This module also owns putting a part of an archive back on disk, the one
writer of it: restore_points.py imports it.

Times here are epoch seconds: the zone set in Settings is app.config's, which
this module may not read. The server converts them to its clock when it
shows them.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIAL_FILE = ROOT / ".trial.json"
# What the code part of a restore point is (restore_points._parts).
CODE_FOLDERS = ("server", "ui", "docs")
# Never archived, never touched by a restore: install.sh rebuilds them.
EXCLUDED_DIRS = frozenset({".venv", "node_modules", "__pycache__"})
# Beside the archives, in the restore folder: the last time the code was put
# back on its own, and why. The agent that made the change reads it, and so
# does Settings.
LAST_ROLLBACK = "last_rollback.json"
# Why the code went back, as LAST_ROLLBACK records it: the key for a page, the
# sentence for an agent that reads it.
CAUSES = {
    "no_start": "the server did not start with the changed code",
    "expired": "the change was not kept within its trial time",
    "undone": "the user undid the change",
    "not_copied": "copying the change into the code failed",
}


# --- archives ---------------------------------------------------------------- #

def entries(folder: Path, prefix: str = ""):
    """(path relative to ``folder``, path) of every file and link under it.
    Links are listed, never followed."""
    try:
        found = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return
    for entry in found:
        if entry.is_dir(follow_symlinks=False):
            if entry.name not in EXCLUDED_DIRS:
                yield from entries(Path(entry.path), f"{prefix}{entry.name}/")
        elif entry.is_symlink() or entry.is_file(follow_symlinks=False):
            yield prefix + entry.name, Path(entry.path)


def archive_name(part: str, sub: str, rel: str = "") -> str:
    return "/".join(piece for piece in (part, sub, rel) if piece)


def _clear_way(target: Path, folder: Path) -> None:
    """Remove what stands where ``target`` must be written: a file or a link
    where one of its folders must be (a link would carry the write outside
    ``folder``), or a folder with its name."""
    for parent in reversed(target.relative_to(folder).parents[:-1]):
        path = folder / parent
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            path.unlink()
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)


def put_back(tar: tarfile.TarFile, part: str, folders: dict[str, Path]) -> None:
    """Make the folders of one part what the archive holds: files it does not
    have are deleted, the others written over with their mode and time."""
    for sub, folder in folders.items():
        prefix = archive_name(part, sub) + "/"
        wanted = {member.name[len(prefix):]: member for member in tar.getmembers()
                  if member.name.startswith(prefix) and (member.isfile() or member.issym())}
        for rel, path in list(entries(folder)):
            if rel in wanted:
                continue
            path.unlink(missing_ok=True)
            # Only the folders this emptied: one that was empty before stays.
            parent = path.parent
            while parent != folder:
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
        for rel, member in wanted.items():
            # The archive is ours, but a name is still never trusted to stay
            # inside the folder it is written into.
            if rel.startswith("/") or ".." in rel.split("/"):
                continue
            target = folder / rel
            _clear_way(target, folder)
            target.parent.mkdir(parents=True, exist_ok=True)
            if member.issym():
                target.unlink(missing_ok=True)
                os.symlink(member.linkname, target)
                continue
            tmp = target.with_name(f".{target.name}.restore")
            with tar.extractfile(member) as source, open(tmp, "wb") as out:
                shutil.copyfileobj(source, out)
            os.chmod(tmp, member.mode & 0o777)
            os.utime(tmp, (member.mtime, member.mtime))
            os.replace(tmp, target)


def code_folders() -> dict[str, Path]:
    return {name: ROOT / name for name in CODE_FOLDERS}


# --- the trial ----------------------------------------------------------------- #

def read_trial() -> dict | None:
    try:
        trial = json.loads(TRIAL_FILE.read_text())
    except (OSError, ValueError):
        return None
    return trial if isinstance(trial, dict) and trial.get("archive") else None


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


def start_trial(point_id: str, archive: Path, minutes: int, reason: str,
                patch: str = "") -> dict:
    """Put the code on trial, with the code of ``archive`` as the way back.
    ``minutes`` 0: only the guard at boot, no deadline to keep it by. The
    minutes of a timed one start when the server is ready (mark_ready), not
    now: the restart may wait for the turns in flight. ``patch``: the file
    that records the change (manage_code), renamed if the change goes back."""
    trial = {"point": point_id, "archive": str(archive), "reason": reason,
             "patch": patch, "minutes": max(0, int(minutes)), "started": time.time(),
             "deadline": 0, "boots": 0, "ready": False}
    _write(TRIAL_FILE, trial)
    return trial


def end_trial() -> None:
    TRIAL_FILE.unlink(missing_ok=True)


def mark_ready() -> dict | None:
    """The server started: what the guard needed to know. A trial with no
    minutes ends here; a timed one starts counting at its first ready."""
    trial = read_trial()
    if trial is None:
        return None
    if not trial["minutes"]:
        end_trial()
        return None
    trial["ready"] = True
    trial["deadline"] = trial["deadline"] or time.time() + trial["minutes"] * 60
    _write(TRIAL_FILE, trial)
    return trial


def roll_back(trial: dict, cause: str) -> None:
    """Put the code of the trial's archive back, say why in LAST_ROLLBACK
    (``cause`` is a key of CAUSES), and end the trial. The caller starts the
    server again."""
    archive = Path(trial["archive"])
    with tarfile.open(archive) as tar:
        put_back(tar, "code", code_folders())
    _write(archive.parent / LAST_ROLLBACK,
           {"at": time.time(), "point": trial.get("point", ""), "cause": cause,
            "reason": CAUSES[cause], "change": trial.get("reason", "")})
    # The patch of a change that went back must not pass for one that stayed:
    # patches are what gets carried into the git checkout.
    patch = Path(trial.get("patch") or "")
    if patch.name.endswith(".patch"):
        try:
            patch.rename(patch.with_name(patch.name[:-len(".patch")] + ".undone.patch"))
        except OSError:
            pass
    end_trial()


def guard() -> None:
    """At boot, before the app is imported: go back when the last start with
    the changed code never got ready, or when its time ran out while the
    server was down; otherwise count this start."""
    trial = read_trial()
    if trial is None:
        return
    cause = ""
    if trial.get("boots") and not trial.get("ready"):
        cause = "no_start"
    elif trial.get("deadline") and time.time() > trial["deadline"]:
        cause = "expired"
    if cause:
        try:
            roll_back(trial, cause)
            print(f"boot guard: code put back ({CAUSES[cause]})", file=sys.stderr)
        except Exception as error:
            # Starting with the code as it is beats not starting at all: the
            # trial stays, and Settings shows it.
            print(f"boot guard: could not put the code back: {error}", file=sys.stderr)
        return
    trial["boots"] = trial.get("boots", 0) + 1
    trial["ready"] = False
    _write(TRIAL_FILE, trial)
