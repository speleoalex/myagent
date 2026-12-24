"""The optional pieces this install can do without, and what is missing of
them: Settings -> Diagnostics offers the fix instead of sending someone to a
shell.

One entry per capability the interface offers and this server may not be able
to deliver as it stands: the text in a picture (tesseract + Pillow, which is
also the picture masking), the PDF text and its scans (poppler-utils), a Word
or an OpenDocument file (LibreOffice), an HTML file (pandoc), a voice message
(ffmpeg, then faster-whisper), the sandbox of the tools (bubblewrap), the
offline library (libzim), the semantic search (numpy + fastembed), the web
pages (Node + a browser) and the background removal of the images tool.

Two halves, and only one of them is ours to install:

* a PYTHON package goes into this process's venv, by this process's python —
  ``sys.executable -m pip install``. The app already installs its own add-ons
  and plugins from the interface, and a package of its own venv is the same
  kind of thing. A capability whose package was missing when the module that
  needs it was imported stays off until the server restarts: the answer says
  ``restart``.
* a SYSTEM program is a package of the distribution: whoever installed the
  server runs the command with sudo. The page shows it, per platform, and
  installs nothing.

The same checks ``install.sh`` prints at the end of an install (its section 5),
and a superset of them: the installer reports what it installs or offers, this
one is every capability the interface has, the ones the installer takes for
granted included (LibreOffice, the offline library, the semantic search). Two
lists on purpose — the installer reports before the server runs, this one
afterwards — so keep the capabilities and their words aligned.
"""
from __future__ import annotations

import asyncio
import importlib.util
import os
import platform
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: The package manager and how it installs, per family. A family that is not
#: here is one this file has no line for: the page shows the names alone.
_PACKAGING = {
    "debian": "sudo apt update && sudo apt install -y",
    "fedora": "sudo dnf install -y",
    "arch": "sudo pacman -S --needed",
    "suse": "sudo zypper install -y",
    "darwin": "brew install",
}


@dataclass(frozen=True)
class Library:
    """One capability: what it is, what it needs, and how to get what is
    missing. ``modules`` are checked by import, ``binaries`` with ``which``."""
    id: str
    binaries: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    #: pip name per module, for the ones we can install ourselves.
    packages: dict[str, str] = field(default_factory=dict)
    #: The distribution's package that carries the binaries: a name, or one per
    #: family when the distributions disagree (``{"arch": "poppler"}``, the
    #: others falling back to ``debian``). A name is not portable — Fedora has
    #: no tesseract-ocr and Arch no poppler-utils — and the page's command is
    #: meant to be run as printed.
    system_package: str | dict[str, str] = ""
    #: Another binary that does the same job (libreoffice/soffice).
    either: tuple[str, ...] = ()


def _per_family(debian: str, **others: str) -> dict[str, str]:
    """The Debian package names, and the ones a family spells differently: the
    name is the distribution's, and four of them call poppler three things."""
    return {"debian": debian, **others}


#: The list, in the order the page shows it: what the app promises first.
LIBRARIES = (
    # The Italian OCR data, where each distribution keeps it: without it
    # tesseract reads an Italian card with the English model.
    Library("ocr", binaries=("tesseract",), system_package=_per_family(
        "tesseract-ocr tesseract-ocr-ita", fedora="tesseract tesseract-langpack-ita",
        arch="tesseract tesseract-data-ita", suse="tesseract-ocr",
        darwin="tesseract tesseract-lang")),
    Library("pictures", binaries=("tesseract",), modules=("PIL",),
            packages={"PIL": "pillow"}, system_package=_per_family(
                "tesseract-ocr tesseract-ocr-ita",
                fedora="tesseract tesseract-langpack-ita",
                arch="tesseract tesseract-data-ita", suse="tesseract-ocr",
                darwin="tesseract tesseract-lang")),
    # The faces in a picture (engine/face_detect.py). Its model ships with the
    # app, so OpenCV is all that is missing; switched on without it, a masked
    # chat sends no picture rather than one it cannot promise anything about.
    Library("faces", modules=("cv2",), packages={"cv2": "opencv-python-headless"}),
    Library("pdf", binaries=("pdftotext", "pdftoppm", "pdfimages"),
            system_package=_per_family("poppler-utils", fedora="poppler-utils",
                                       arch="poppler", suse="poppler-tools",
                                       darwin="poppler")),
    Library("office", either=("libreoffice", "soffice"),
            system_package=_per_family("libreoffice", arch="libreoffice-fresh")),
    Library("documents", binaries=("pandoc",), system_package="pandoc"),
    Library("audio", binaries=("ffmpeg", "ffprobe"), system_package="ffmpeg"),
    Library("speech", modules=("faster_whisper",), packages={"faster_whisper": "faster-whisper"}),
    Library("sandbox", either=("bwrap", "sandbox-exec"), system_package="bubblewrap"),
    Library("library", modules=("libzim",), packages={"libzim": "libzim"}),
    Library("semantic", modules=("numpy", "fastembed"),
            packages={"numpy": "numpy", "fastembed": "fastembed"}),
    Library("browser", binaries=("node", "npm"), system_package=_per_family(
        "nodejs npm", fedora="nodejs", arch="nodejs npm", suse="nodejs",
        darwin="node")),
    Library("background", modules=("onnxruntime", "PIL", "numpy"),
            packages={"onnxruntime": "onnxruntime", "PIL": "pillow", "numpy": "numpy"}),
)

#: The browsers `browse_web` can drive, which no package manager installs for
#: us on every platform.
_BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")


def _family() -> str:
    if platform.system() == "Darwin":
        return "darwin"
    for family, probe in (("debian", "apt-get"), ("fedora", "dnf"),
                          ("arch", "pacman"), ("suse", "zypper")):
        if shutil.which(probe):
            return family
    return ""


def _package(entry_: Library, family: str) -> str:
    """The package names for ``family``: a single name, or the family's spelling
    of it (Debian's where it has none)."""
    if isinstance(entry_.system_package, str):
        return entry_.system_package
    return (entry_.system_package.get(family)
            or entry_.system_package.get("debian", ""))


def _system_command(entry_: Library, family: str) -> str:
    """The package with the platform's own installer, or the names alone: a
    guess at a distribution we did not recognize is worse than none."""
    package = _package(entry_, family)
    if not package:
        return ""
    if family in _PACKAGING:
        return f"{_PACKAGING[family]} {package}"
    return package


def _has(binary: str) -> bool:
    return shutil.which(binary) is not None


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _browser() -> bool:
    """A browser ``browse_web`` can start: one of the names it looks for, or
    the one ``PUPPETEER_EXECUTABLE_PATH`` points at."""
    if os.environ.get("PUPPETEER_EXECUTABLE_PATH"):
        return True
    if any(_has(name) for name in _BROWSERS):
        return True
    return any(Path(path).exists() for path in
               ("/Applications/Google Chrome.app", "/Applications/Chromium.app"))


def state(entry: Library, family: str | None = None) -> dict:
    """One entry as the page reads it: ``ready``, what is missing of it, and
    the steps that would make it ready (an install we can run, a command
    someone else must)."""
    family = _family() if family is None else family
    missing: list[str] = []
    steps: list[dict] = []
    for module in entry.modules:
        if not _installed(module):
            missing.append(module)
            package = entry.packages.get(module)
            if package:
                steps.append({"kind": "python", "package": package, "label": module})
    if entry.binaries:
        absent = [name for name in entry.binaries if not _has(name)]
        missing += absent
        if absent and entry.system_package:
            steps.append({"kind": "system", "label": " ".join(absent),
                          "command": _system_command(entry, family)})
    if entry.either and not any(_has(name) for name in entry.either):
        missing += list(entry.either)
        if entry.system_package:
            steps.append({"kind": "system", "label": " / ".join(entry.either),
                          "command": _system_command(entry, family)})
    # A browser is a package like the others, but what matters is the one
    # browse_web can start, not a name sitting in a package manager. No command
    # for it, on purpose: on Ubuntu apt's chromium is a snap shim that fails in
    # containers, and a headless server often wants no browser at all.
    # install.sh makes the same call and only names it.
    if entry.id == "browser" and not _browser():
        missing.append("Chrome/Chromium")
    return {"id": entry.id, "ready": not missing, "missing": missing, "steps": steps}


def catalog(family: str | None = None) -> list[dict]:
    """Every capability with its state, for ``GET /api/system/libraries``."""
    family = _family() if family is None else family
    return [state(entry, family) for entry in LIBRARIES]


def entry(library_id: str) -> Library | None:
    return next((item for item in LIBRARIES if item.id == library_id), None)


def python_steps(library_id: str) -> list[str]:
    """The pip packages that would fix ``library_id``, only those we may
    install: a name from this module's own table, never from a request."""
    entry_ = entry(library_id)
    if entry_ is None:
        raise ValueError(f"unknown library '{library_id}'")
    found = state(entry_)
    return [step["package"] for step in found["steps"] if step["kind"] == "python"]


INSTALL_TIMEOUT_S = 300


async def install(library_id: str) -> dict:
    """Install the Python half of ``library_id`` in this process's venv.
    Raises ValueError when there is nothing to install that way, RuntimeError
    with what pip said when it fails."""
    packages = python_steps(library_id)
    if not packages:
        raise ValueError("nothing to install here: this one is a system package")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pip", "install", "--upgrade", *packages,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), INSTALL_TIMEOUT_S)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("pip took too long")
    text = out.decode("utf-8", "replace").strip()
    if proc.returncode != 0:
        raise RuntimeError(text[-800:] or f"pip exited {proc.returncode}")
    importlib.invalidate_caches()      # the next check finds what was installed
    return {"packages": packages, "output": text[-800:], "restart": True}
