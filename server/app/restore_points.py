"""Restore points: the way back from what an agent, or a hand, changed.

A point is ``<id>.tar.gz`` plus its ``<id>.json`` manifest in
``config.RESTORE_DIR``. It holds up to five parts, listed once in ``_parts``:

    code    server/, ui/ and docs/ of the installed copy
    tools   the user's tool layer
    skills  the user's skill layer
    readers the user's reader layer (readers/readerkit.py)
    config  agents, models, tasks, settings and the credentials

``boot_guard.EXCLUDED_DIRS`` are never archived and never touched by a
restore: they are rebuilt by install.sh, not written by anybody. Putting a
part back is boot_guard's, which must do it for the code before ``app`` can
even be imported.

Taking a point costs a scan when nothing changed: the fingerprint (name, size
and modification time of every file) is compared with the newest point, and
an equal one is returned instead of a copy.

A restore first takes a point of the state it replaces, so it can be undone,
then makes each chosen part what the archive holds: files the point does not
have are deleted, the others are written over.

The code part exists only for a copy that install.sh made in a folder of its
own (``code_blocker``). A checkout run in place is restored with git, and
there a restore would delete the files being worked on. A point taken before
the last install no longer offers its code: putting it back would be a
downgrade under a configuration the newer code may already have migrated.

From a terminal, with the server stopped and the service's environment:

    cd <install dir>/server && .venv/bin/python -m app.restore_points list
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
import threading
import time
from datetime import datetime
from pathlib import Path

import boot_guard
from app import config
from boot_guard import CODE_FOLDERS, archive_name, entries, put_back
from app.ids import is_valid_id
from app.storage.sessions import now_iso, write_json

PART_NAMES = ("code", "tools", "skills", "readers", "config")
# How many points are kept. The oldest go first.
KEEP = 20
# Written by install.sh in the folder it installs into, and only there.
INSTALL_STAMP = ".install.json"

# One operation at a time: a point taken while another is being put back would
# archive half of each.
_lock = threading.Lock()


def install_info() -> dict:
    """What install.sh recorded about this copy of the code: ``installed_at``
    and the ``commit`` it was copied from. {} for a copy it did not make: a
    checkout run in place, a container image."""
    try:
        info = json.loads((config.PROJECT_ROOT / INSTALL_STAMP).read_text())
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def install_stamp() -> str:
    """When this copy of the code was installed, "" when install.sh did not
    make it."""
    return str(install_info().get("installed_at") or "")


def code_blocker() -> str:
    """Why the code can be neither archived nor put back here, "" when it can."""
    root = config.PROJECT_ROOT
    if (root / ".git").exists() or not install_stamp():
        return "in_place"
    if not os.access(root / "server", os.W_OK):
        return "read_only"
    return ""


def _parts() -> dict[str, dict[str, Path]]:
    """Part -> {folder inside the archive: folder on disk}."""
    root = config.PROJECT_ROOT
    parts = {}
    if not code_blocker():
        parts["code"] = {name: root / name for name in CODE_FOLDERS}
    parts["tools"] = {"": config.TOOLS_DIR}
    parts["skills"] = {"": config.SKILLS_DIR}
    parts["readers"] = {"": config.READERS_DIR}
    parts["config"] = {"": config.CONFIG_DIR}
    return parts


def _snapshot() -> tuple[list[tuple[str, Path]], str, dict, dict]:
    """What a point taken now would hold: (name in the archive, file) pairs,
    their fingerprint, the count and size of each part, and the [size,
    mtime] of each name (changed_since)."""
    files, summary, stats = [], {}, {}
    digest = hashlib.sha256()
    for part, folders in _parts().items():
        count = size = 0
        for sub, folder in folders.items():
            for rel, path in entries(folder):
                try:
                    stat = path.lstat()
                except OSError:
                    continue
                name = archive_name(part, sub, rel)
                files.append((name, path))
                # Nanoseconds: in whole seconds a file rewritten with the same
                # size within the second of the last point looked unchanged,
                # and no point was taken. A restore writes back whole seconds,
                # so after one the next point is taken even if nothing changed:
                # a point too many, never one too few.
                digest.update(f"{name}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode())
                stats[name] = [stat.st_size, stat.st_mtime_ns]
                count += 1
                size += stat.st_size
        summary[part] = {"files": count, "bytes": size}
    return files, digest.hexdigest(), summary, stats


def _files_of(point_id: str) -> tuple[Path, Path]:
    """(archive, manifest) of a point. ValueError for an id that is not one:
    it comes from a URL and becomes a file name."""
    if not is_valid_id(point_id):
        raise ValueError(f"invalid restore point id: {point_id!r}")
    return (config.RESTORE_DIR / f"{point_id}.tar.gz",
            config.RESTORE_DIR / f"{point_id}.json")


def list_points() -> list[dict]:
    """The manifests, newest first by their sequence number: not by time,
    which the timezone in Settings can move. A manifest whose archive is gone
    is not a point."""
    points = []
    for file in config.RESTORE_DIR.glob("*.json"):
        try:
            manifest = json.loads(file.read_text())
            archive, _ = _files_of(manifest["id"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if archive.is_file():
            points.append(manifest)
    return sorted(points, key=lambda manifest: manifest.get("seq", 0), reverse=True)


def restorable(manifest: dict) -> list[str]:
    """The parts of a point that can be put back now."""
    stale = code_blocker() or manifest.get("install") != install_stamp()
    return [part for part in PART_NAMES
            if part in manifest.get("parts", {}) and not (part == "code" and stale)]


def _create(reason: str, label: str = "", keep: str = "") -> tuple[dict, bool]:
    files, fingerprint, summary, stats = _snapshot()
    points = list_points()
    if points and points[0].get("fingerprint") == fingerprint:
        return points[0], False
    config.RESTORE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(config.RESTORE_DIR, 0o700)
    # Above every point there is, so never the id of one deleted by the
    # rotation below: reused, it was the oldest again and went at once.
    seq = (points[0].get("seq", 0) if points else 0) + 1
    point_id = f"{config.now_local().strftime('%Y-%m-%d_%H-%M-%S')}-{seq}"
    archive, manifest_file = _files_of(point_id)
    tmp = archive.with_name(f".{point_id}.tmp")
    try:
        # 0600 from the first byte: the archive holds the credentials.
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as raw, \
                tarfile.open(fileobj=raw, mode="w:gz") as tar:
            for name, path in files:
                try:
                    tar.add(path, arcname=name, recursive=False)
                except OSError:
                    continue  # gone, or unreadable, since the scan
        os.replace(tmp, archive)
    finally:
        tmp.unlink(missing_ok=True)
    manifest = {
        "id": point_id,
        "seq": seq,
        "created_at": now_iso(),
        "reason": reason,
        "label": label.strip(),
        "parts": summary,
        "size": archive.stat().st_size,
        "fingerprint": fingerprint,
        "install": install_stamp(),
        "files": stats,
    }
    write_json(manifest_file, manifest, mode=0o600)
    # Never the way back of a trial in progress: it is the one point that
    # must still be there in ten minutes.
    spare = {keep, (boot_guard.read_trial() or {}).get("point")}
    for old in list_points()[KEEP:]:
        if old["id"] not in spare:
            _delete(old["id"])
    return manifest, True


def create(reason: str, label: str = "") -> tuple[dict, bool]:
    """Take a point of the state now: (its manifest, whether it is new).
    Nothing is written when the newest point already holds this state."""
    with _lock:
        return _create(reason, label)


def _delete(point_id: str) -> bool:
    archive, manifest_file = _files_of(point_id)
    found = manifest_file.exists()
    archive.unlink(missing_ok=True)
    manifest_file.unlink(missing_ok=True)
    return found


def delete(point_id: str) -> bool:
    with _lock:
        return _delete(point_id)


def changed_since(point: dict) -> list[str]:
    """Names, as in the archive (``config/agents/x.json``), of what was
    added, changed or deleted since ``point`` was taken. [] for a point that
    did not record its files."""
    before = point.get("files")
    if not isinstance(before, dict):
        return []
    now = _snapshot()[3]
    return sorted(name for name in before.keys() | now.keys() if before.get(name) != now.get(name))


def restore(point_id: str, parts: list[str]) -> dict:
    """Put ``parts`` of a point back: ``{"restored", "safety_point"}``.
    KeyError when there is no such point, ValueError when a part cannot be
    restored. The message is for the person who asked."""
    with _lock:
        manifest = next((point for point in list_points() if point["id"] == point_id), None)
        if manifest is None:
            raise KeyError(point_id)
        wanted = [part for part in PART_NAMES if part in parts]
        refused = [part for part in parts if part not in restorable(manifest)]
        if refused or not wanted:
            raise ValueError("cannot restore: " + (", ".join(refused) or "no part chosen"))
        safety, _ = _create(f"before-restore:{point_id}", keep=point_id)
        folders = _parts()
        with tarfile.open(_files_of(point_id)[0]) as tar:
            for part in wanted:
                put_back(tar, part, folders[part])
        return {"restored": wanted, "safety_point": safety["id"]}


# --- the trial after a change to the code (boot_guard.py) --------------------- #

def start_trial(point_id: str, minutes: int, reason: str, patch: str = "") -> None:
    """Put the code on trial with this point's code as the way back: see
    boot_guard.start_trial. Call it before the code changes on disk."""
    with _lock:
        boot_guard.start_trial(point_id, _files_of(point_id)[0], minutes, reason, patch)


def roll_back_trial(cause: str) -> bool:
    """Put back the code the trial in progress replaced (``cause``: a key of
    boot_guard.CAUSES). False when there is no trial. The caller restarts the
    server."""
    with _lock:
        trial = boot_guard.read_trial()
        if trial is None:
            return False
        boot_guard.roll_back(trial, cause)
        return True


def keep_trial() -> str:
    """End the trial in progress, keeping the code: "" when kept, otherwise
    why not, "none" or "not_ready". Before the server runs with the change,
    ending the trial would take the guard at boot off code nobody has tried."""
    with _lock:
        trial = boot_guard.read_trial()
        if trial is None:
            return "none"
        if not trial.get("ready"):
            return "not_ready"
        boot_guard.end_trial()
        return ""


def _local(epoch: float) -> str:
    """An epoch time of boot_guard on the clock of everything else."""
    zone = config.now_in_timezone().tzinfo
    return datetime.fromtimestamp(epoch, zone).replace(tzinfo=None).isoformat(timespec="seconds")


def last_rollback() -> dict | None:
    """boot_guard's record of the last time the code went back, ``at`` in
    epoch seconds. None when it never did."""
    try:
        last = json.loads((config.RESTORE_DIR / boot_guard.LAST_ROLLBACK).read_text())
        return last if isinstance(last.get("at"), (int, float)) else None
    except (OSError, ValueError, AttributeError):
        return None


def trial_status() -> dict:
    """``trial``: the one in progress, None when there is none; ``remaining_s``
    is None until the server with the changed code is ready, and for a trial
    with no deadline. ``last_rollback``: the last time the code went back on
    its own, and why."""
    out: dict = {"trial": None, "last_rollback": None}
    trial = boot_guard.read_trial()
    if trial is not None:
        out["trial"] = {
            "point": trial.get("point", ""), "reason": trial.get("reason", ""),
            "minutes": trial.get("minutes", 0), "ready": bool(trial.get("ready")),
            "remaining_s": (max(0, int(trial["deadline"] - time.time()))
                            if trial.get("deadline") else None),
        }
    last = last_rollback()
    if last is not None:
        out["last_rollback"] = {**last, "at": _local(last["at"])}
    return out


def main(argv: list[str]) -> int:
    usage = "usage: python -m app.restore_points list | create [label] | restore <id> <part> [part ...]"
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    if command == "list" and not args:
        for point in list_points():
            parts = ", ".join(f"{name} {info['files']}" for name, info in point["parts"].items())
            print(f"{point['id']}  {point['reason']}  {point['label']}  [{parts}]  "
                  f"restorable: {', '.join(restorable(point)) or 'nothing'}")
        return 0
    if command == "create" and len(args) <= 1:
        point, new = create("manual", args[0] if args else "")
        print(f"{point['id']}  {'created' if new else 'nothing changed since this point'}")
        return 0
    if command == "restore" and len(args) >= 2:
        try:
            done = restore(args[0], args[1:])
        except KeyError:
            print(f"no restore point {args[0]!r}", file=sys.stderr)
            return 1
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"restored: {', '.join(done['restored'])}. The state before is point "
              f"{done['safety_point']}. Start the server again.")
        return 0
    print(usage, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
