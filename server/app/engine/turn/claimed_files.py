"""The files a final answer names that nothing in the turn backs: not on disk,
and no tool call of the turn names them. The "saved to the file" a small
model writes with no file_write before it is one of these (Qwen3.5-4B, 2 of 4
"search and save" turns, 2026-12-18), and plain code can see it.

Names, not words: matching "saved" would need a list of verbs per language.

TRACED ONLY, never sent back to the model. Measured on the 4B (2026-12-19):
sending the answer back caught 0 of 5 "search and save" turns (it saved on
its own) and fired on 5 of 5 answers that only explained a file
(requirements.txt, README.md), each one 13-25 s slower and opening with an
apology for an error it had not made. All five came from turns that ran no
tool, hence the condition below. Count how often it fires on real use
(`unbacked_files` in the stored turn trace) before acting on it.
"""
from __future__ import annotations

import json
import os
import re

from app import config
from app.engine import trace
from app.engine.turn.state import TurnState

# The kinds of file an agent writes for the user. A closed list, because an
# open one reads "Node.js" and "example.com" as files: the extensions of
# frameworks and domains (js, ts, com, it, io, ...) are left out on purpose.
_FILE_EXTS = frozenset((
    "md markdown txt rst log csv tsv json xml yaml yml toml ini conf cfg "
    "html htm css py sh sql tex pdf rtf doc docx odt xls xlsx ods ppt pptx odp "
    "epub png jpg jpeg gif webp svg mp3 wav ogg mp4 webm zip tar gz ics vcf eml"
).split())

_FENCED = re.compile(r"```.*?```", re.S)
_URL = re.compile(r"\b(?:[a-z][a-z0-9+.-]*://|www\.)\S+", re.I)
_NAME = re.compile(r"(?<![\w.-])[~\w./-]*\w\.([A-Za-z][A-Za-z0-9]{0,4})(?![\w/-])")


def unbacked_files(answer: str, steps: list[dict], attachments: list[dict] | None,
                   workspace: str) -> list[str]:
    """The file names in ``answer`` that are not on disk (relative to the
    workspace, where the tools run) and that no step and no attachment of the
    turn names. Code blocks and links are skipped: a script that opens
    data.csv claims nothing."""
    record = "\n".join(
        [f"{json.dumps(step.get('arguments'), ensure_ascii=False)}\n{step.get('result') or ''}"
         for step in steps]
        + [f"{a.get('name') or ''}\n{a.get('path') or ''}" for a in attachments or []])
    found: list[str] = []
    for match in _NAME.finditer(_URL.sub(" ", _FENCED.sub(" ", answer))):
        name = match.group(0)
        if (match.group(1).lower() not in _FILE_EXTS or name in found
                or os.path.basename(name) in record
                or os.path.exists(os.path.join(workspace, os.path.expanduser(name)))):
            continue
        found.append(name)
    return found


def traced_unbacked_files(turn: TurnState, answer: str) -> list[str]:
    """The unbacked files of the turn's answer, written to the trace. Only
    after a turn in which a tool ran: an answer that only explains a file
    names it without claiming anything."""
    if not turn.trace_steps:
        return []
    files = unbacked_files(answer, turn.trace_steps, turn.attachments,
                           str(config.workspace_dir()))
    if files:
        trace.log(f"  UNBACKED FILES {files} (traced only)")
    return files
