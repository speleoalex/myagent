"""Skills: step-by-step instructions the agent reads when a job calls for them.

A skill is a folder holding a ``SKILL.md`` (the Agent Skills layout, so one
written for Claude Code drops in unchanged). The file opens with a front matter
block between two ``---`` lines, parsed here as plain ``key: value`` lines, no
YAML library:

    ---
    description: Publish a web page or a small web app people open from a URL.
    tools: file_write, make_dir
    ---
    (the instructions)

``description`` is required: it is the one line the model sees in its prompt.
``enabled: false`` switches a skill off. In the user layer it also hides the
bundled skill with the same id, which is how an install turns off one it does
not want (the same rule as ``enabled: false`` on a tool). Such a copy needs no
description.
``tools`` is optional: the ids of the tools the instructions rely on. A skill
is offered only to agents that hold EVERY one of them (``skills_for``), so an
agent that cannot write files never hears about publishing. No ``tools`` means
every agent.

Only the catalogue (id, description, path) goes into the prompt: a turn's cost
is quadratic in the prompt and a skill can be long. The model reads the body
with the file-reading tool it already holds, only when it starts that job.

Two layers, like the tools: ``config.DEFAULT_SKILLS_DIR`` is bundled with the
app, ``config.SKILLS_DIR`` belongs to the user and wins by folder id. Nothing is
copied or seeded. The folders are scanned on every call: two ``iterdir`` and the
head of a few tiny files once per turn, which a cache would not measurably
improve.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from app import config

log = logging.getLogger(__name__)

SKILL_FILE = "SKILL.md"
# Front matter is at the top of the file; this is as much as is read for it.
_HEAD_BYTES = 4096
# Same rule as tool ids: a folder name that is not one is not a skill.
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

# Folders already reported as skipped. Module-level because the scan runs on
# every turn and a broken folder left on disk would otherwise warn each time
# while saying nothing new (the registry does the same for duplicate tool ids).
_SKIP_WARNED: set[str] = set()


@dataclass(frozen=True)
class Skill:
    id: str
    description: str
    tools: tuple[str, ...]
    dir: Path

    @property
    def file(self) -> Path:
        return self.dir / SKILL_FILE


def parse_front_matter(text: str) -> dict[str, str]:
    """The ``key: value`` pairs between the opening ``---`` lines, keys
    lower-cased. Anything else (no block, a line without a colon, the body)
    is ignored; an unterminated block yields what was read before the end."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep and key.strip():
            out[key.strip().lower()] = value.strip()
    return out


def _skip(folder: Path, why: str) -> None:
    key = str(folder)
    if key not in _SKIP_WARNED:
        _SKIP_WARNED.add(key)
        log.warning("Skill folder %s ignored: %s (reported once)", folder, why)


_OFF = {"false", "no", "off", "0"}


def _load_layer(root: Path, into: dict[str, Skill | None]) -> None:
    """Add the skills of one layer to ``into``, never replacing an id already
    there: callers pass the user layer first, so it wins over the bundled one.
    A switched-off skill is recorded as None, so it still shadows the layer
    below."""
    if not root.is_dir():
        return
    for folder in sorted(e for e in root.iterdir() if e.is_dir()):
        if folder.name in into or not _ID_RE.match(folder.name):
            continue
        file = folder / SKILL_FILE
        if not file.is_file():
            _skip(folder, f"no {SKILL_FILE}")
            continue
        try:
            with file.open("r", encoding="utf-8", errors="replace") as fh:
                meta = parse_front_matter(fh.read(_HEAD_BYTES))
        except OSError as e:
            _skip(folder, str(e))
            continue
        if meta.get("enabled", "").lower() in _OFF:
            into[folder.name] = None
            continue
        description = meta.get("description", "")
        if not description:
            _skip(folder, "front matter has no description")
            continue
        tools = tuple(t for t in re.split(r"[,\s]+", meta.get("tools", "")) if t)
        into[folder.name] = Skill(folder.name, description, tools, folder)


def load_skills() -> dict[str, Skill]:
    """Every enabled skill by id, the user layer over the bundled one."""
    out: dict[str, Skill | None] = {}
    _load_layer(config.SKILLS_DIR, out)
    _load_layer(config.DEFAULT_SKILLS_DIR, out)
    return {sid: s for sid, s in out.items() if s is not None}


def skills_for(granted: set[str]) -> list[Skill]:
    """The skills an agent holding ``granted`` tool ids may be offered, by id."""
    return [s for _, s in sorted(load_skills().items())
            if set(s.tools) <= granted]
