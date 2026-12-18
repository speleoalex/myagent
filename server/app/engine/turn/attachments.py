"""The attachments of a user turn: each one a file in the workspace, and the
user message's content built from them (text in the prompt up to a share of
the context, images as parts, audio as the model takes it).
"""
from __future__ import annotations

import asyncio
import base64
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from app import config
from app.engine.turn.history import cut_text
from app.storage.attachments import TEMPORARY_PREFIX, store_attachment

if TYPE_CHECKING:
    from app.models import ModelConfig

log = logging.getLogger(__name__)


# Percent of the room for messages (`_turn_fit`) the text attachments of one
# message may take together. A share and not a number of characters, so a
# large window reads whole documents. The rest of the turn needs room for tool
# results and the answer; a model that needs more of a long file reads it from
# the path the message names, which is what the 2026-12-17 chat on the Orin
# lacked: a 13k-character attachment had no file behind it.
_ATTACHED_TEXT_SHARE = 30


async def _to_wav(raw: bytes) -> bytes | None:
    """``raw`` audio in any container as 16 kHz mono wav, or None. The output
    goes to a file, not a pipe: on a pipe ffmpeg cannot seek back to write the
    sizes in the wav header, and decoders read the result differently."""
    if not shutil.which("ffmpeg"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in", Path(tmp) / "out.wav"
        src.write_bytes(raw)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(src),
            "-ar", "16000", "-ac", "1", str(dst),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(proc.wait(), timeout=60)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return None
        if proc.returncode != 0 or not dst.exists():
            return None
        return dst.read_bytes()


class Attachments:
    """Mixin of AgentExecutor; the state it reads is set in its __init__."""

    model_config: ModelConfig
    _turn_fit: int
    _turn_attachments: list[dict]

    async def _open_attachments(self, attachments: list[dict] | None,
                                transcribed: bool) -> list[dict] | None:
        """The turn's attachments as the model gets them, each written to a
        workspace file. Also kept in ``self._turn_attachments``."""
        if transcribed and not getattr(self.model_config, "supports_audio", False):
            # In a dictated message an audio attachment is its own recording,
            # already here as the transcript. A model that cannot hear it would
            # find it in the manifest as a "file only" item and spend a tool
            # round transcribing what it has already read.
            attachments = [a for a in attachments or []
                           if (a or {}).get("kind") != "audio"] or None
        elif getattr(self.model_config, "supports_audio", False):
            attachments = await self._audio_for_model(attachments)
        # Write attachments to workspace files (stamping a `path` on each) so the
        # model can reach any file via a tool, independently of what it can read
        # inline. Done once here; forwarded sub-agent attachments carry the path.
        attachments = self._materialize_attachments(attachments)
        # Expose this turn's attachments so call_agent can forward them by index.
        self._turn_attachments = attachments or []
        return attachments

    def _materialize_attachments(self, attachments: list[dict] | None):
        """Give every attachment a file under the workspace and stamp its
        workspace-relative ``path`` on the dict, so the model can hand that
        path to a tool (document_extract, a copy into a folder) regardless of
        whether it can read the content inline. One uploaded before the
        message already has it; one that came inline (pasted text, a channel's
        file) is written here. Files are content-addressed (md5) so the same
        attachment reused across turns keeps a stable path and isn't rewritten.
        An attachment left with neither a file nor data is dropped."""
        if not attachments:
            return attachments
        workdir = config.workspace_dir() / "_attachments"
        try:
            workdir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning("cannot create attachments dir: %s", e)
            return attachments
        self._prune_attachment_files(workdir)

        out: list[dict] = []
        for att in attachments:
            att = dict(att or {})
            kind = att.get("kind") or "file"
            data = att.get("data") or ""
            if att.get("path"):
                # Uploaded, or forwarded to a sub-agent. Gone (swept after
                # 24h, an old message resent) = a path to nothing.
                if (config.workspace_dir() / att["path"]).is_file():
                    out.append(att)
                    continue
                del att["path"]
            if not data:
                continue
            # Text too: "archive it in that folder" needs a file to copy.
            raw = (data.encode("utf-8") if kind == "text"
                   else self._decode_attachment_data(data))
            if raw is not None:
                path = store_attachment(raw, att.get("name") or kind, kind)
                if path:
                    att["path"] = path  # relative to the tool workspace cwd
            out.append(att)
        return out

    @staticmethod
    def _decode_attachment_data(data: str) -> bytes | None:
        """Decode an attachment's ``data`` (a ``data:...;base64,`` URI or bare
        base64) to raw bytes. Returns None if it can't be decoded as binary."""
        if not data:
            return None
        b64 = data
        if b64.startswith("data:") and "," in b64:
            b64 = b64.split(",", 1)[1]
        try:
            return base64.b64decode(b64, validate=False)
        except Exception:
            return None

    @staticmethod
    def _prune_attachment_files(workdir, max_age: int = 86400) -> None:
        """Best-effort cleanup: drop materialized files older than max_age (24h)
        so the workspace doesn't grow without bound. Inside the folders of
        temporary chats too: one kept with "Keep this chat" keeps its files
        there, and they expire like any other."""
        now = time.time()
        folders = [workdir]
        try:
            folders += [d for d in workdir.glob(TEMPORARY_PREFIX + "*") if d.is_dir()]
        except OSError:
            pass
        for folder in folders:
            try:
                for f in folder.iterdir():
                    try:
                        if f.is_file() and now - f.stat().st_mtime > max_age:
                            f.unlink()
                    except OSError:
                        pass
            except OSError:
                pass

    def _build_user_content(self, message: str, attachments: list[dict] | None):
        """Build the OpenAI 'content' for a user turn from message + attachments.

        Content is inlined only for modalities THIS model can read natively
        (images if supports_vision, audio if supports_audio); otherwise the file
        is left out of the content and reached via its workspace path (listed in
        the attachment manifest) using a tool. Text attachments are always folded
        in as labeled blocks (see _attached_text), and every stored file is
        named with its path.
        Returns a plain string when nothing is inlined, or
        a multimodal parts list otherwise."""
        if not attachments:
            return message

        vision = getattr(self.model_config, "supports_vision", True)
        audio_ok = getattr(self.model_config, "supports_audio", False)
        texts = sum(1 for att in attachments if att.get("kind") == "text")
        budget = self._turn_fit * _ATTACHED_TEXT_SHARE // 100 // max(texts, 1)

        text_blocks: list[str] = []
        media_parts: list[dict] = []
        for att in attachments:
            kind = att.get("kind")
            name = att.get("name") or "file"
            data = att.get("data") or ""
            path = att.get("path")
            if kind == "text":
                text_blocks.append(self._attached_text(name, data, path, budget))
                continue
            if kind == "image" and data and vision:
                media_parts.append({"type": "image_url", "image_url": {"url": data}})
            elif kind == "audio" and data and audio_ok:
                b64, fmt = self._audio_inline(data, att.get("mime"))
                if b64:
                    media_parts.append(
                        {"type": "input_audio", "input_audio": {"data": b64, "format": fmt}}
                    )
            # Not inlined (a binary file, a picture or a recording this model
            # cannot take): reached by its path. The path goes in the MESSAGE,
            # not only in the turn's manifest: the message is what the stored
            # conversation keeps, so a follow-up question about the file still
            # knows where it is.
            if path:
                text_blocks.append(f"[Attached file: {name}, saved at {path}]")

        combined = message or ""
        if text_blocks:
            combined = (combined + "\n\n" if combined else "") + "\n\n".join(text_blocks)

        if not media_parts:
            return combined

        parts: list[dict] = []
        if combined:
            parts.append({"type": "text", "text": combined})
        parts.extend(media_parts)
        return parts

    def _attached_text(self, name: str, text: str, path: str | None, budget: int) -> str:
        """One text attachment as the model reads it, cut past ``budget``
        tokens (0 = the room is not measured: whole). An uploaded one arrives
        as its path alone, and its content is read here."""
        if not text and path:
            try:
                text = (config.workspace_dir() / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
        head = f"[File: {name}" + (f", saved at {path}" if path else "")
        cost = self._estimate_text_tokens(text) if budget else 0
        if cost > budget:
            scale = budget / cost
            head += f". CUT to the first {int(len(text) * scale)} of {len(text)} characters"
            if path:
                head += ": the rest is in the file"
            text = cut_text(text, scale)
        return f"{head}]\n{text}"

    async def _audio_for_model(self, attachments: list[dict] | None):
        """input_audio takes wav or mp3 only (OpenAI, llama.cpp): a recording
        in another container, the browser's webm/opus or Telegram's ogg, is
        converted to 16 kHz mono wav before it is inlined. Without ffmpeg, or
        when it fails, the original goes and the backend's error says why."""
        out = []
        for att in attachments or []:
            att = att or {}
            if att.get("kind") == "audio" and att.get("data"):
                _, fmt = self._audio_inline(att["data"], att.get("mime"))
                raw = (self._decode_attachment_data(att["data"])
                       if fmt not in ("wav", "mp3") else None)
                wav = await _to_wav(raw) if raw else None
                if wav:
                    att = {**att, "mime": "audio/wav",
                           "name": Path(att.get("name") or "audio").stem + ".wav",
                           "data": "data:audio/wav;base64,"
                                   + base64.b64encode(wav).decode("ascii")}
            out.append(att)
        return out or None

    @staticmethod
    def _audio_inline(data: str, mime: str | None) -> tuple[str | None, str]:
        """Return (base64_without_prefix, format) for an OpenAI input_audio part.
        ``format`` is derived from the mime/data URI (wav, mp3, ogg, ...)."""
        b64 = data
        fmt = ""
        if b64.startswith("data:") and "," in b64:
            head, b64 = b64.split(",", 1)
            m = re.search(r"audio/([A-Za-z0-9.+-]+)", head)
            if m:
                fmt = m.group(1).lower()
        if not fmt and mime:
            m = re.search(r"audio/([A-Za-z0-9.+-]+)", mime)
            if m:
                fmt = m.group(1).lower()
        fmt = {"oga": "ogg", "x-wav": "wav", "vnd.wave": "wav", "mpeg": "mp3"}.get(fmt, fmt or "wav")
        return (b64 or None), fmt
