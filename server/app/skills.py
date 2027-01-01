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

Three folders are named by a token in the instructions and filled in when
they are read, because every install mode puts them somewhere else:
``{docs_dir}`` the app's own manual (``config.DOCS_DIR``), ``{readers_dir}``
the user's readers (``config.READERS_DIR``), ``{app_readers_dir}`` the bundled
ones, the examples a new reader is written from.

The USER can invoke a skill too, writing ``/id arguments`` (the chat, a
channel, the prompt of a task): ``invocation`` recognizes it and ``invoke``
turns it into the text the model reads in place of the message, the body with
Claude Code's placeholders filled in (``$ARGUMENTS``, ``$0``..., ``$ARGUMENTS[N]``,
``${CLAUDE_SKILL_DIR}``). Recognized only by the callers whose text a person
wrote, never in the executor: a model that delegates or schedules ``/init``
must not get what only the user may start. Claude Code's keys, with its
defaults: ``user-invocable: false`` leaves a skill to the model alone,
``disable-model-invocation: true`` to the user alone. ``agent`` names the
agent a user's invocation runs on: a skill that is an agent's trade (managing
MyAgent) needs its prompt, budget and model, not only its tools. An id that
names no agent here is ignored, so a skill written for Claude Code still
installs. Claude Code's ``!`command``` preprocessing is
not supported: it would run a shell in the server, outside every grant and
sandbox, from a file any agent with file tools can write.

Only the catalogue (id, description) reaches the model, as entries of the
``activate_tools`` gate beside the tool categories: a turn's cost is quadratic
in the prompt and a skill can be long. Asked for a skill, the gate returns its
body and switches on the tools it declares (executor.load_skill).

An agent can also PIN skills (``Agent.skills``): their whole body then goes
into its system prompt and never leaves it, so a small model does not have to
decide to read it, and the within-turn demotion of tool results cannot take it
away halfway through a long job. It is paid at every iteration, which is why
it is per agent and capped at ``MAX_PINNED_BYTES``. A pinned skill is not
listed in the catalogue as well.

Managed like the tools (routers/skills.py, the Skills page under Tools):
editing a shipped skill first copies its folder into the user layer
(copy-on-write) and writes there, reset deletes that copy, shipped skills
cannot be deleted, only switched off. The helpers at the end of this module
are the only code that writes skill folders.

Two layers, like the tools: ``config.DEFAULT_SKILLS_DIR`` is bundled with the
app, ``config.SKILLS_DIR`` belongs to the user and wins by folder id. Nothing is
copied or seeded. The folders are scanned on every call: two ``iterdir`` and the
head of a few tiny files once per turn, which a cache would not measurably
improve.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

from app import config

log = logging.getLogger(__name__)

SKILL_FILE = "SKILL.md"
# Largest SKILL.md that may be pinned. Past it the skill is refused rather than
# cut: half a set of instructions is worse than none, and the agent list says so.
MAX_PINNED_BYTES = 8 * 1024
# Front matter is at the top of the file; this is as much as is read for it.
_HEAD_BYTES = 4096
# Same rule as tool ids: a folder name that is not one is not a skill.
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


# Filled in by body(), not left to the model: these folders are in a different
# place in every install mode, and a model copies a path, it does not work
# one out.
def _folder_tokens() -> dict[str, Path]:
    return {"{docs_dir}": config.DOCS_DIR,
            "{readers_dir}": config.READERS_DIR,
            "{app_readers_dir}": config.DEFAULT_READERS_DIR}


# `/id` at the start of a message, then a space or the end: "/home/x.txt" and
# "/tmp," are not commands. Upper case is accepted for a phone's autocapital.
_COMMAND_RE = re.compile(r"/([A-Za-z0-9][A-Za-z0-9_-]*)(?:\s+|$)")
# Claude Code's placeholders, an escaped one (\$0) included so it can be kept.
_PLACEHOLDER_RE = re.compile(
    r"\\?\$(?:ARGUMENTS\[(\d+)\]|(\d+)|ARGUMENTS|\{CLAUDE_SKILL_DIR\})")

# Folders already reported as skipped. Module-level because the scan runs on
# every turn and a broken folder left on disk would otherwise warn each time
# while saying nothing new (the registry does the same for duplicate tool ids).
_SKIP_WARNED: set[str] = set()


def is_skill_id(name: str) -> bool:
    return bool(_ID_RE.match(name))


# Ours, so it goes under `metadata:`, where the Agent Skills format puts what
# one client adds. The front matter reader ignores the indentation.
ARGUMENT_PATH_KEY = "myagent/argument-path"
ARGUMENT_PATHS = ("folder", "file", "any")


@dataclass(frozen=True)
class Skill:
    id: str
    description: str
    tools: tuple[str, ...]
    dir: Path
    user_invocable: bool = True
    model_invocable: bool = True
    agent: str = ""
    # Shown after the id in the chat's "+" menu, e.g. "[subnet]".
    argument_hint: str = ""
    # The first argument is a path on this server, one of ARGUMENT_PATHS: the
    # web UI opens its picker when the skill is chosen. "" = it is not.
    argument_path: str = ""

    @property
    def file(self) -> Path:
        return self.dir / SKILL_FILE


@dataclass(frozen=True)
class Invocation:
    """Skills the user invoked for one message."""
    skills: tuple[Skill, ...]
    # What the model reads in place of the message.
    text: str
    # The skills' share of ``text``, held to MAX_PINNED_BYTES: it stays in the
    # conversation, so it is paid at every later turn like a pinned skill.
    body_bytes: int


def split_front_matter(text: str) -> tuple[dict[str, str], str]:
    """(the ``key: value`` pairs of the opening ``---`` block, the body after
    it). Keys are lower-cased; a line without a colon is ignored, and one pair
    of quotes around a value is dropped (Claude Code skills quote YAML-style).
    No block = no keys and the whole text as body; an unterminated block
    yields what was read before the end and no body."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    out: dict[str, str] = {}
    for n, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return out, "\n".join(lines[n + 1:]).strip()
        key, sep, value = line.partition(":")
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if sep and key.strip():
            out[key.strip().lower()] = value
    return out, ""


def parse_front_matter(text: str) -> dict[str, str]:
    return split_front_matter(text)[0]


def _skip(folder: Path, why: str) -> None:
    key = str(folder)
    if key not in _SKIP_WARNED:
        _SKIP_WARNED.add(key)
        log.warning("Skill folder %s ignored: %s (reported once)", folder, why)


_OFF = {"false", "no", "off", "0"}
_ON = {"true", "yes", "on", "1"}


def _flag(meta: dict[str, str], key: str, default: bool) -> bool:
    """A front matter boolean, spelled as Claude Code accepts it."""
    value = meta.get(key, "").lower()
    return True if value in _ON else False if value in _OFF else default


def _load_layer(root: Path, into: dict[str, Skill | None]) -> None:
    """Add the skills of one layer to ``into``, never replacing an id already
    there: callers pass the user layer first, so it wins over the bundled one.
    A switched-off skill is recorded as None, so it still shadows the layer
    below."""
    if not root.is_dir():
        return
    for folder in sorted(e for e in root.iterdir() if e.is_dir()):
        if folder.name in into or not is_skill_id(folder.name):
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
        if not _flag(meta, "enabled", True):
            into[folder.name] = None
            continue
        description = meta.get("description", "")
        if not description:
            _skip(folder, "front matter has no description")
            continue
        tools = tuple(t for t in re.split(r"[,\s]+", meta.get("tools", "")) if t)
        path_kind = meta.get(ARGUMENT_PATH_KEY, "").lower()
        into[folder.name] = Skill(
            folder.name, description, tools, folder,
            user_invocable=_flag(meta, "user-invocable", True),
            model_invocable=not _flag(meta, "disable-model-invocation", False),
            agent=meta.get("agent", ""), argument_hint=meta.get("argument-hint", ""),
            argument_path=path_kind if path_kind in ARGUMENT_PATHS else "")


def load_skills() -> dict[str, Skill]:
    """Every enabled skill by id, the user layer over the bundled one."""
    out: dict[str, Skill | None] = {}
    _load_layer(config.SKILLS_DIR, out)
    _load_layer(config.DEFAULT_SKILLS_DIR, out)
    return {sid: s for sid, s in out.items() if s is not None}


def skills_for(granted: set[str], found: dict[str, Skill] | None = None) -> list[Skill]:
    """The skills an agent holding ``granted`` tool ids may be offered, by id.
    ``found`` saves a second scan when the caller already has ``load_skills()``."""
    found = load_skills() if found is None else found
    return [s for _, s in sorted(found.items()) if set(s.tools) <= granted]


def body(skill: Skill) -> str | None:
    """The instructions of a skill, front matter removed and the folder
    tokens filled in, or None when the file cannot be read."""
    try:
        text = skill.file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    text = split_front_matter(text)[1]
    for token, folder in _folder_tokens().items():
        text = text.replace(token, str(folder))
    return text


def pinned_body(skill: Skill) -> str | None:
    """body(), or None when the file is over MAX_PINNED_BYTES."""
    try:
        if skill.file.stat().st_size > MAX_PINNED_BYTES:
            return None
    except OSError:
        return None
    return body(skill)


def invocation(text: str, from_user: bool = True) -> Invocation | None:
    """The skill a message invokes, when it opens with ``/id`` naming one the
    user may start; otherwise None, and the text stays an ordinary message.

    ``_`` stands for ``-``: Telegram allows no hyphen in a command. With
    ``from_user`` False (a task an agent scheduled) a skill only the user may
    start is not recognized."""
    text = text.lstrip()
    match = _COMMAND_RE.match(text)
    if not match:
        return None
    name = match.group(1).lower()
    found = load_skills()
    skill = found.get(name) or found.get(name.replace("_", "-"))
    if skill is None or not skill.user_invocable or not (from_user or skill.model_invocable):
        return None
    return invoke([skill], text[match.end():].strip())


def invoke(chosen: list[Skill], arguments: str) -> Invocation | None:
    """``chosen`` invoked with ``arguments``: the bodies in order, with the
    placeholders filled in as Claude Code does. ``$ARGUMENTS`` is all of them,
    ``$N`` and ``$ARGUMENTS[N]`` one, from 0, split like a shell (an index
    with no argument stays as written), ``${CLAUDE_SKILL_DIR}`` the skill's
    folder. Arguments no placeholder took are appended as ``ARGUMENTS:``.
    None when a body cannot be read."""
    try:
        words = shlex.split(arguments)
    except ValueError:      # an unbalanced quote
        words = arguments.split()
    received = False

    def fill(skill: Skill):
        def placeholder(match: re.Match) -> str:
            nonlocal received
            whole = match.group(0)
            if whole.startswith("\\"):
                return whole[1:]
            if whole.endswith("}"):
                return str(skill.dir)
            index = match.group(1) or match.group(2)
            if index is None:
                received = True
                return arguments
            if int(index) < len(words):
                received = True
                return words[int(index)]
            return whole
        return placeholder

    parts, size = [], 0
    for skill in chosen:
        text = body(skill)
        if text is None:
            return None
        size += len(text.encode("utf-8"))
        parts.append(_PLACEHOLDER_RE.sub(fill(skill), text))
    out = "\n\n".join(parts)
    if arguments and not received:
        out += f"\n\nARGUMENTS: {arguments}"
    return Invocation(tuple(chosen), out, size)


def extra_files(skill: Skill) -> list[str]:
    """What the skill's folder holds besides SKILL.md (a template, a script)."""
    return [name for name in _files(skill.dir) if name != SKILL_FILE]


def pin_warnings(pinned: list[str], granted: set[str]) -> list[dict]:
    """What is wrong with an agent's pinned skills, for the agent list:
    ``missing`` (no such skill, or switched off), ``user_only``
    (``disable-model-invocation``: not injected), ``too_large`` (refused, see
    MAX_PINNED_BYTES) or ``tools`` (it relies on tools the agent lacks: still
    injected, but the agent cannot follow it). Empty when all is well."""
    found = load_skills()
    out = []
    for sid in pinned:
        skill = found.get(sid)
        if skill is None:
            out.append({"id": sid, "reason": "missing"})
        elif not skill.model_invocable:
            out.append({"id": sid, "reason": "user_only"})
        elif pinned_body(skill) is None:
            out.append({"id": sid, "reason": "too_large"})
        elif not set(skill.tools) <= granted:
            out.append({"id": sid, "reason": "tools",
                        "tools": sorted(set(skill.tools) - granted)})
    return out


# --------------------------------------------------------------- management
# Largest SKILL.md the editor accepts. Not the pinning cap: a skill read on
# demand may be longer than one worth paying for at every turn.
MAX_SKILL_BYTES = 64 * 1024


def ensure_skills_dir() -> Path:
    """Create the user layer. Nothing is seeded into it: shipped skills are
    read in place, exactly like the tools."""
    config.SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    return config.SKILLS_DIR


def native_dir(sid: str) -> Path | None:
    d = config.DEFAULT_SKILLS_DIR / sid
    return d if is_skill_id(sid) and d.is_dir() else None


def user_dir(sid: str) -> Path | None:
    d = config.SKILLS_DIR / sid
    return d if is_skill_id(sid) and d.is_dir() else None


def _files(folder: Path) -> dict[str, Path]:
    return {p.relative_to(folder).as_posix(): p
            for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()}


def _same_tree(a: Path, b: Path) -> bool:
    fa, fb = _files(a), _files(b)
    return fa.keys() == fb.keys() and all(
        fa[k].read_bytes() == fb[k].read_bytes() for k in fa)


def inventory() -> list[dict]:
    """Every skill folder of both layers, the user one winning, with the state
    the Skills page and the agent form need. Unlike load_skills() it keeps
    switched-off and broken skills: they are what the page is for."""
    ids = set()
    for root in (config.SKILLS_DIR, config.DEFAULT_SKILLS_DIR):
        if root.is_dir():
            ids |= {e.name for e in root.iterdir() if e.is_dir() and is_skill_id(e.name)}
    out = []
    for sid in sorted(ids):
        native, user = native_dir(sid), user_dir(sid)
        folder = user or native
        file = folder / SKILL_FILE
        try:
            text = file.read_text(encoding="utf-8", errors="replace")
            size = file.stat().st_size
        except OSError:
            text, size = "", 0
        meta = parse_front_matter(text)
        enabled = _flag(meta, "enabled", True)
        model_invocable = not _flag(meta, "disable-model-invocation", False)
        out.append({
            "id": sid,
            "description": meta.get("description", ""),
            "tools": [t for t in re.split(r"[,\s]+", meta.get("tools", "")) if t],
            "origin": "native" if native else "custom",
            "has_override": bool(native and user),
            "modified": bool(native and user) and not _same_tree(native, user),
            "enabled": enabled,
            # A switched-off copy needs no description; anything else does.
            "valid": bool(text) and (not enabled or bool(meta.get("description"))),
            "size": size,
            "user_invocable": _flag(meta, "user-invocable", True),
            # A skill only the user starts is never in a prompt by itself.
            "model_invocable": model_invocable,
            "pinnable": 0 < size <= MAX_PINNED_BYTES and model_invocable,
            "files": sorted(_files(folder)),
        })
    return out


def content_error(text: str) -> str | None:
    """Why ``text`` cannot be saved as a SKILL.md, or None."""
    if len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        return f"SKILL.md is larger than {MAX_SKILL_BYTES // 1024} KB"
    meta = parse_front_matter(text)
    if not _flag(meta, "enabled", True):
        return None
    if not meta.get("description"):
        return "the front matter needs a description: line"
    return None


def set_front_matter_key(text: str, key: str, value: str | None) -> str:
    """``text`` with ``key: value`` set in its front matter (a block is added
    when there is none), or the key removed when ``value`` is None."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text if value is None else f"---\n{key}: {value}\n---\n{text}"
    end = next((n for n, line in enumerate(lines[1:], start=1)
                if line.strip() == "---"), len(lines))
    head = [line for line in lines[1:end]
            if line.partition(":")[0].strip().lower() != key]
    if value is not None:
        head.append(f"{key}: {value}")
    rest = lines[end:]
    return "\n".join(["---", *head, *rest]) + "\n"


def _write(folder: Path, text: str) -> None:
    """Atomic: a reader scanning at the wrong moment sees the old file or the
    new one, never half of it."""
    tmp = folder / f".{SKILL_FILE}.tmp"
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, folder / SKILL_FILE)


def create_skill(sid: str, text: str) -> Path:
    """A new user skill. FileExistsError when the id is taken in either layer:
    ids are what agents pin, and shadowing a shipped skill with an unrelated
    one is done by editing it, not by creating a namesake."""
    if native_dir(sid) or user_dir(sid) or (config.SKILLS_DIR / sid).exists():
        raise FileExistsError(sid)
    folder = ensure_skills_dir() / sid
    folder.mkdir()
    _write(folder, text)
    return folder


def save_skill(sid: str, text: str) -> Path:
    """Write SKILL.md of an existing skill. A shipped one gets a user copy of
    its whole folder first (copy-on-write: the template comes along), and the
    edit lands there; the shipped original is never touched."""
    folder = user_dir(sid)
    if folder is None:
        native = native_dir(sid)
        if native is None:
            raise FileNotFoundError(sid)
        folder = ensure_skills_dir() / sid
        shutil.copytree(native, folder)
    _write(folder, text)
    return folder


def read_skill(sid: str) -> str:
    folder = user_dir(sid) or native_dir(sid)
    if folder is None:
        raise FileNotFoundError(sid)
    try:
        return (folder / SKILL_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def set_enabled(sid: str, enabled: bool) -> Path:
    """Switch a skill on or off by its front matter. Off writes
    ``enabled: false``; on removes the key, so a shipped skill switched back
    on is byte-identical to the original again (and reset has nothing left
    to discard)."""
    text = set_front_matter_key(read_skill(sid), "enabled", None if enabled else "false")
    folder = save_skill(sid, text)
    native = native_dir(sid)
    # Back on, a copy that no longer differs from the shipped skill, or that
    # was only ever the "enabled: false" stub docs/SKILLS.md suggests, would
    # shadow the original for nothing (the stub with an empty skill): drop it.
    if enabled and native is not None and (
            _same_tree(native, folder) or not parse_front_matter(text).get("description")):
        shutil.rmtree(folder)
        return native
    return folder


def remove_user_copy(sid: str) -> None:
    folder = user_dir(sid)
    if folder is None:
        raise FileNotFoundError(sid)
    shutil.rmtree(folder)
