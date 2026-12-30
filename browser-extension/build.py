#!/usr/bin/env python3
"""Build the extension for each browser: python3 build.py

dist/<browser>/ is the folder to load unpacked, and the zip next to it is what
its store takes. Each is shared/ with the browser's own folder on top, and the
keys of the two manifest.json together."""
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIST = HERE / "dist"


def manifest(folder: str) -> dict:
    return json.loads((HERE / folder / "manifest.json").read_text(encoding="utf-8"))


def build(browser: str) -> None:
    target = DIST / browser
    # Emptied first: a file taken away from the sources must not stay.
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(HERE / "shared", target)
    shutil.copytree(HERE / browser, target, dirs_exist_ok=True)
    whole = {**manifest("shared"), **manifest(browser)}
    (target / "manifest.json").write_text(
        json.dumps(whole, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    package = DIST / f"myagent-browser-extension-{browser}-{whole['version']}"
    print(target, shutil.make_archive(str(package), "zip", target), sep="\n")


if __name__ == "__main__":
    for name in ("chrome", "firefox"):
        build(name)
