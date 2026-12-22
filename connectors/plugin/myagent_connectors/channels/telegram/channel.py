"""Telegram connector — long polling via the Bot API (no external SDK).

Uses raw httpx calls to https://api.telegram.org/bot<token>/<method>. Runs a
getUpdates long-poll loop; each text message is fed to the shared inbound
pipeline in BaseConnector and the reply is sent back (chunked to Telegram's
4096-char limit). A reply written in Markdown goes out as the subset of HTML
Telegram renders (``telegram_messages``).
"""
from __future__ import annotations

import asyncio
import base64
import html
import logging
import os
import re
from html.parser import HTMLParser

import httpx

from app.storage.sessions import now_iso
from app import markdown_html
from myagent_connectors import config
from myagent_connectors.channels.base import (BaseConnector, Unreachable,
                                             redact)

log = logging.getLogger("connectors.telegram")

# httpx logs every request line at INFO, and a Telegram URL embeds the bot token
# ("POST https://api.telegram.org/bot123456:ABC…/getMe"). With the plugin inside
# myagent that lands in the agent's own journal, so the credentials would be
# readable by anyone who can read the service log. Its INFO output is per-request
# noise anyway; warnings and errors still come through.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org/bot{token}/{method}"
FILE_API = "https://api.telegram.org/file/bot{token}/{path}"
MAX_MSG = 4096              # Telegram hard limit per message
MAX_FILE = 15 * 1024 * 1024  # 15 MB (Telegram Bot API download cap is 20 MB)
# Long-poll seconds: getUpdates blocks up to this long. A transport knob, so it
# lives with the transport and not in the plugin's shared config.
POLL_TIMEOUT = int(os.environ.get("MYAGENT_TELEGRAM_POLL_TIMEOUT") or 30)

# Commands advertised via setMyCommands — they populate the client's "Menu"
# button and the "/" autocomplete list. These mirror the built-in commands
# handled in BaseConnector._handle_command.
BOT_COMMANDS = [
    {"command": "reset", "description": "Clear the conversation"},
    {"command": "model", "description": "Show or change the model"},
    {"command": "help", "description": "Show help"},
    {"command": "start", "description": "Start the bot"},
]

# Telegram's limits on that menu: a command is 1-32 of a-z, 0-9 and _, a
# description at most 256 characters, the menu at most 100 commands.
_COMMAND_NAME = re.compile(r"[a-z0-9_]{1,32}")
_MAX_COMMANDS = 100


def bot_commands(skills) -> list[dict]:
    """The bot's menu: the built-in commands, then the skills the binding
    can start, written with _ for the - Telegram does not allow (the core
    reads _ as -). A built-in command keeps its name: it is handled first."""
    out = list(BOT_COMMANDS)
    taken = {c["command"] for c in out}
    for skill in skills:
        name = skill.id.replace("-", "_")
        if len(out) < _MAX_COMMANDS and name not in taken and _COMMAND_NAME.fullmatch(name):
            out.append({"command": name, "description": skill.description[:256]})
            taken.add(name)
    return out

# Persistent reply-keyboard buttons: (label shown on the button, command it
# stands for). A tap sends the label as a normal message, which _dispatch maps
# back to the command before the shared pipeline handles it.
COMMAND_BUTTONS = [("🧹 Reset", "/reset"), ("🧠 Model", "/model"), ("❓ Help", "/help")]
_BUTTON_CMD = {label: cmd for label, cmd in COMMAND_BUTTONS}
MENU_KEYBOARD = {
    "keyboard": [[{"text": label} for label, _ in COMMAND_BUTTONS]],
    "resize_keyboard": True,
    "is_persistent": True,
}

# Documents we hand the model as text (by mime or extension). Any other file
# goes as a file: the model gets its path, never its bytes.
_TEXT_MIMES = {
    "application/json", "application/xml", "application/x-yaml",
    "application/yaml", "application/javascript", "application/x-sh",
    "application/x-python", "application/toml", "application/csv",
}
_TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml",
    ".xml", ".ini", ".cfg", ".conf", ".toml", ".log", ".py", ".js", ".ts",
    ".html", ".htm", ".css", ".sh", ".sql", ".c", ".cpp", ".h", ".java",
    ".go", ".rs", ".rb", ".php", ".srt", ".vtt",
}
_AUDIO_EXTS = {
    ".oga", ".ogg", ".opus", ".mp3", ".m4a", ".aac", ".wav", ".flac",
    ".wma", ".amr", ".weba",
}


# ------------------------------------------------------ Markdown -> Telegram
# Telegram's HTML parse mode draws inline tags, <pre> and one level of
# <blockquote>, and nothing else: no headings, lists, rules, tables or images,
# and a tag it does not know gets the whole message refused. So a reply is
# parsed once by the shared renderer (markdown_html, the one Markdown
# definition) and its output is reshaped here into what Telegram draws.
_INLINE_TAGS = {"strong": "b", "em": "i", "del": "s", "code": "code"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Widest table drawn as a grid: about one phone line of monospace. Wider tables
# wrap into noise there, so their rows become records instead.
_TABLE_GRID_MAX = 34
_RULE = "──────────"
_TAG = re.compile(r"<[^>]+>")
_PRE_BLOCK = re.compile(r"^(<pre>(?:<code[^>]*>)?)(.*?)((?:</code>)?</pre>)$", re.S)


class _TelegramHTML(HTMLParser):
    """markdown_html.render() output -> top-level blocks, each balanced
    Telegram HTML, so a long reply is split between messages without
    cutting a tag in half."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.buf: list[str] = []
        self.depth = 0                 # open lists and quotes
        self.lists: list[list] = []    # [ordered, next number] per open list
        self.quotes = 0
        self.pre_code = False
        self.pre = False
        self.rows: list[list[str]] | None = None
        self.cell: list[str] | None = None
        # len(buf) right after a list marker or <blockquote>: the paragraph
        # that follows belongs on that same line.
        self.line_start = 0

    def _newline(self) -> None:
        if (self.buf and len(self.buf) != self.line_start
                and not self.buf[-1].endswith("\n")):
            self.buf.append("\n")

    def _flush(self) -> None:
        if self.depth == 0:
            text = "".join(self.buf).strip("\n")
            if text:
                self.blocks.append(text)
            self.buf = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.rows = []
        elif tag == "tr" and self.rows is not None:
            self.rows.append([])
        elif tag in ("th", "td"):
            self.cell = []
        elif self.cell is not None:
            return                     # a cell is plain text: grid or record
        elif tag == "p" or tag in _HEADINGS:
            self._newline()
            if tag != "p":
                self.buf.append("<b>")
        elif tag == "br":
            self.buf.append("\n")
        elif tag in ("ul", "ol"):
            self._newline()
            self.depth += 1
            self.lists.append([tag == "ol", int(a.get("start") or 1)])
        elif tag == "li" and self.lists:
            self._newline()
            item = self.lists[-1]
            self.buf.append("   " * (len(self.lists) - 1)
                            + (f"{item[1]}. " if item[0] else "• "))
            item[1] += 1
            self.line_start = len(self.buf)
        elif tag == "blockquote":
            self._newline()
            self.depth += 1
            self.quotes += 1
            if self.quotes == 1:       # Telegram refuses nested quotes
                self.buf.append("<blockquote>")
                self.line_start = len(self.buf)
        elif tag == "pre":
            self._newline()
            self.pre = True
            self.buf.append("<pre>")
        elif tag == "code" and self.pre:
            lang = a.get("class") or ""
            if lang.startswith("language-"):
                self.pre_code = True
                self.buf.append(f'<code class="{html.escape(lang)}">')
        elif tag in _INLINE_TAGS:
            self.buf.append(f"<{_INLINE_TAGS[tag]}>")
        elif tag == "a":
            self.buf.append(f'<a href="{html.escape(a.get("href") or "")}">')
        elif tag == "img":
            src = a.get("src") or ""
            self.buf.append(f'<a href="{html.escape(src)}">'
                            f'{html.escape(a.get("alt") or src)}</a>')
        elif tag == "hr":
            self._newline()
            self.buf.append(_RULE)
            self._flush()

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            if self.rows:
                self.rows[-1].append("".join(self.cell).strip())
            self.cell = None
        elif tag == "table" and self.rows is not None:
            self._table([r for r in self.rows if r])
            self.rows = None
            self._flush()
        elif self.cell is not None:
            return
        elif tag == "p":
            self._flush()
        elif tag in _HEADINGS:
            self.buf.append("</b>")
            self._flush()
        elif tag in ("ul", "ol") and self.lists:
            self.lists.pop()
            self.depth -= 1
            self._flush()
        elif tag == "blockquote" and self.quotes:
            self.quotes -= 1
            self.depth -= 1
            if self.quotes == 0:
                if self.buf and self.buf[-1] == "\n":
                    self.buf.pop()
                self.buf.append("</blockquote>")
            self._flush()
        elif tag == "code" and self.pre:
            if self.pre_code:
                self.buf.append("</code>")
            self.pre_code = False
        elif tag == "pre":
            self.buf.append("</pre>")
            self.pre = False
            self._flush()
        elif tag in _INLINE_TAGS:
            self.buf.append(f"</{_INLINE_TAGS[tag]}>")
        elif tag == "a":
            self.buf.append("</a>")

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data.replace("\n", " "))
            return
        if not self.pre:
            # The renderer puts a newline after every tag it closes and every
            # <br>; the line breaks Telegram should show come from the tags.
            data = data.replace("\n", "")
        self.buf.append(html.escape(data, quote=False))

    def _table(self, rows: list[list[str]]) -> None:
        if not rows:
            return
        widths = [max(len(r[k]) if k < len(r) else 0 for r in rows)
                  for k in range(len(rows[0]))]
        if sum(widths) + 3 * (len(widths) - 1) <= _TABLE_GRID_MAX:
            lines = [" │ ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip()
                     for r in rows]
            lines.insert(1, "─┼─".join("─" * w for w in widths))
            self._newline()
            self.buf.append("<pre>" + html.escape("\n".join(lines), quote=False)
                            + "</pre>")
            return
        head, esc = rows[0], (lambda t: html.escape(t, quote=False))
        records = ["\n".join([f"<b>{esc(r[0])}</b>"]
                             + [f"{esc(h)}: {esc(v)}"
                                for h, v in zip(head[1:], r[1:]) if v])
                   for r in rows[1:]]
        if self.depth == 0:
            self.blocks.extend(records)   # each record can travel alone
        else:
            self._newline()
            self.buf.append("\n\n".join(records))


def _plain_text(fragment: str) -> str:
    return html.unescape(_TAG.sub("", fragment))


def _length(text: str) -> int:
    """Length as Telegram counts it against MAX_MSG: UTF-16 units."""
    return len(text.encode("utf-16-le")) // 2


def _cut(text: str, limit: int) -> list[str]:
    """Plain text in pieces of at most ``limit``, cut at a line when there is one."""
    pieces = []
    while text:
        n = min(len(text), limit)
        while _length(text[:n]) > limit:
            n -= max(1, (_length(text[:n]) - limit) // 2)
        if n < len(text) and text.rfind("\n", 0, n) > 0:
            n = text.rfind("\n", 0, n) + 1
        pieces.append(text[:n])
        text = text[n:]
    return pieces


def telegram_messages(text: str, limit: int = MAX_MSG) -> list[str]:
    """Markdown -> Telegram HTML, packed into messages of at most ``limit``
    visible characters, splitting only between blocks. A block that alone is
    over the limit is cut at lines: a code block keeps its <pre> in every part,
    anything else loses its formatting rather than its text."""
    parser = _TelegramHTML()
    parser.feed(markdown_html.render(text))
    parser.close()
    parser.depth = 0
    parser._flush()
    pieces = []
    for block in parser.blocks:
        if _length(_plain_text(block)) <= limit:
            pieces.append(block)
            continue
        m = _PRE_BLOCK.match(block)
        head, body, tail = m.groups() if m else ("", block, "")
        room = limit - 1 if m else limit   # a cut code line keeps its newline
        pieces += [head + html.escape(p, quote=False) + tail
                   for p in _cut(_plain_text(body), room)]
    messages: list[str] = []
    for piece in pieces:
        if messages and (_length(_plain_text(messages[-1])) + 2
                         + _length(_plain_text(piece))) <= limit:
            messages[-1] += "\n\n" + piece
        else:
            messages.append(piece)
    return messages


class TelegramConnector(BaseConnector):
    type = "telegram"

    def __init__(self, binding, client, grants):
        super().__init__(binding, client, grants)
        self._offset = 0
        self._stop = asyncio.Event()
        self._http: httpx.AsyncClient | None = None
        # Chats we've already sent the command keyboard to. Reply keyboards are
        # sticky client-side, so one send per chat keeps the buttons visible
        # without re-attaching (and re-expanding) them on every reply.
        self._menu_shown: set = set()
        # "@botname" once known; the status line shows it while healthy.
        self._account = ""

    # ------------------------------------------------------------- API helper
    async def _call(self, method: str, timeout: float = 15.0, **params):
        url = API.format(token=self.binding.token, method=method)
        assert self._http is not None
        resp = await self._http.post(url, json=params, timeout=timeout)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data.get("result")

    async def verify(self) -> dict:
        """The shared 'test these credentials' hook: getMe, projected for the UI."""
        try:
            me = await self.get_me()
        except httpx.TransportError as e:
            # No network is not a bad token. Reframed HERE and not in get_me():
            # start()'s boot-time retry catches httpx.TransportError by type,
            # and a device that boots before the WiFi depends on it.
            raise Unreachable(f"cannot reach Telegram: "
                              f"{redact(str(e), self.binding.token) or type(e).__name__}")
        return {"bot": me.get("username"), "name": me.get("first_name")}

    async def get_me(self) -> dict:
        """Validate the token and return the bot account. Used by verify() and by
        start(), which also needs the @username for the status line."""
        async with httpx.AsyncClient() as c:
            url = API.format(token=self.binding.token, method="getMe")
            data = (await c.post(url, timeout=10.0)).json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "invalid token"))
        return data["result"]

    # -------------------------------------------------------------- transport
    async def send(self, chat_id, text: str) -> bool:
        # Markdown goes as Telegram HTML; prose as written, with no parse mode,
        # so nothing in it can be misread as markup.
        if markdown_html.looks_like_markdown(text):
            chunks, mode = telegram_messages(text) or [" "], "HTML"
        else:
            chunks, mode = [text[i:i + MAX_MSG]
                            for i in range(0, len(text) or 1, MAX_MSG)], None
        show_menu = chat_id not in self._menu_shown
        ok = True
        for k, chunk in enumerate(chunks):
            params = {"chat_id": chat_id, "text": chunk or " "}
            if mode:
                params["parse_mode"] = mode
            # Attach the persistent command keyboard once per chat, on the last
            # chunk only (it stays visible client-side after that).
            if show_menu and k == len(chunks) - 1:
                params["reply_markup"] = MENU_KEYBOARD
            try:
                try:
                    await self._call("sendMessage", **params)
                except RuntimeError as e:
                    # "can't parse entities": a tag combination Telegram
                    # refuses must not cost the message, so it goes again as
                    # plain text.
                    if not mode or "entities" not in str(e):
                        raise
                    del params["parse_mode"]
                    params["text"] = _plain_text(chunk) or " "
                    await self._call("sendMessage", **params)
            except Exception as e:
                # Redacted: the failure text can quote a URL holding the token.
                log.warning("sendMessage failed (%s): %s", self.binding.id,
                            redact(str(e), self.binding.token))
                ok = False
                break
        self._menu_shown.add(chat_id)
        return ok

    # Formats Telegram reliably renders inline as a photo. SVG and GIF go as
    # documents on purpose: sendPhoto re-encodes and rejects/flattens them.
    _PHOTO_MIMES = {"image/jpeg", "image/png", "image/webp"}

    async def send_file(self, chat_id, name: str, data: bytes, mime: str,
                        title: str) -> bool:
        """Deliver a resource file: images inline as photos, the rest as
        documents. sendPhoto is picky (it re-encodes, and refuses odd sizes or
        formats with a 400), so a refused photo is retried once as a plain
        document instead of being lost."""
        attempts = ([("sendPhoto", "photo")] if mime in self._PHOTO_MIMES else [])
        attempts.append(("sendDocument", "document"))
        caption = (title or name)[:1024]      # Telegram's caption hard limit
        assert self._http is not None
        for method, field in attempts:
            url = API.format(token=self.binding.token, method=method)
            try:
                resp = await self._http.post(
                    url,
                    data={"chat_id": str(chat_id), "caption": caption},
                    files={field: (name, data,
                                   mime or "application/octet-stream")},
                    timeout=60.0,
                )
                out = resp.json()
                if out.get("ok"):
                    return True
                log.warning("%s refused (%s): %s", method, self.binding.id,
                            redact(str(out.get("description")), self.binding.token))
            except Exception as e:
                # Redacted: the failure text can quote a URL holding the token.
                log.warning("%s failed (%s): %s", method, self.binding.id,
                            redact(str(e), self.binding.token))
                return False
        return False

    async def _typing_loop(self, chat_id) -> None:
        # Telegram's "typing…" lasts ~5s; refresh it until the reply is ready
        # (loop is cancelled by the caller when the agent turn finishes).
        try:
            while True:
                try:
                    await self._call("sendChatAction", chat_id=chat_id, action="typing")
                except Exception:
                    return  # transient send error; cosmetic only, stop quietly
                await asyncio.sleep(4)
        except asyncio.CancelledError:
            raise

    # ------------------------------------------------------------------ loop
    async def start(self) -> None:
        self.status.state = "starting"
        self._http = httpx.AsyncClient()
        # The initial getMe must survive a network that isn't there yet: at boot
        # this task starts before DNS/routes are up (systemd's network.target
        # doesn't wait for connectivity), and dying here left the bot in a
        # permanent "error" until a manual resume. Transport errors get the same
        # retry-with-backoff contract as the poll loop; a rejected token is not
        # transient and still fails hard.
        backoff = 1
        last_logged = ""
        while True:
            try:
                me = await self.get_me()
                break
            except httpx.TransportError as e:
                if self._stop.is_set():
                    await self._http.aclose()
                    self._http = None
                    return
                self.status.state = "error"
                self.status.detail = redact(str(e), self.binding.token)
                if self.status.detail != last_logged:
                    last_logged = self.status.detail
                    log.warning("start blocked (%s): %s — retrying, backoff %ss",
                                self.binding.id, self.status.detail, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
            except Exception as e:
                self.status.state = "error"
                self.status.detail = redact(str(e), self.binding.token)
                await self._http.aclose()
                self._http = None
                raise
        # Kept so a recovery can restore it: on the way out of an error the
        # status would otherwise keep showing the stale failure message while
        # reporting "running".
        self._account = "@" + me.get("username", "?")
        self.status.detail = self._account
        # A bot in webhook mode can't use getUpdates — switch it to polling.
        try:
            await self._call("deleteWebhook")
        except Exception:
            pass
        # Advertise the commands and the skills so they show up in the
        # client's Menu button and "/" autocomplete (best-effort; a failure
        # isn't fatal). Saving the binding restarts the bot, so this runs again.
        try:
            await self._call("setMyCommands",
                             commands=bot_commands(self.client.skills(self.binding.agent_id)))
        except Exception as e:
            log.warning("setMyCommands failed (%s): %s", self.binding.id, e)
        self.status.state = "running"
        log.info("Telegram connector '%s' running as %s", self.binding.id, self.status.detail)
        await self._poll_loop()

    async def stop(self) -> None:
        self._stop.set()
        if self._http is not None:
            await self._http.aclose()
            self._http = None
        self.status.state = "stopped"

    async def _poll_loop(self) -> None:
        backoff = 1
        last_logged = ""
        while not self._stop.is_set():
            try:
                updates = await self._get_updates()
                backoff = 1
                self.status.errors = 0
                last_logged = ""
                if self.status.state == "error":
                    self.status.state = "running"
                    self.status.detail = self._account
                for upd in updates or []:
                    self._offset = max(self._offset, upd.get("update_id", 0) + 1)
                    await self._dispatch(upd)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self._stop.is_set():
                    break
                self.status.errors += 1
                self.status.state = "error"
                self.status.detail = redact(str(e), self.binding.token)
                # The state stays "error" until a poll actually succeeds. It used
                # to be reset to "running" right here, which meant a bot broken
                # for hours still reported itself healthy.
                if self.status.errors >= config.MAX_CONSECUTIVE_ERRORS:
                    self.status.state = "paused"
                    log.warning(
                        "connector '%s' paused after %d consecutive errors: %s "
                        "(POST /api/connectors/bindings/%s/resume to retry)",
                        self.binding.id, self.status.errors, self.status.detail,
                        self.binding.id,
                    )
                    return
                # Log the first occurrence of each distinct failure, then stay
                # quiet: this loop shares its journal with the agent now.
                if self.status.detail != last_logged:
                    last_logged = self.status.detail
                    log.warning("poll error (%s): %s — retrying, backoff %ss",
                                self.binding.id, self.status.detail, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _get_updates(self):
        # 'timeout' is a Telegram param (long-poll seconds); the httpx read
        # timeout must be a bit longer so the connection isn't cut mid-poll.
        url = API.format(token=self.binding.token, method="getUpdates")
        params = {"offset": self._offset, "timeout": POLL_TIMEOUT,
                  "allowed_updates": ["message"]}
        resp = await self._http.post(
            url, json=params, timeout=POLL_TIMEOUT + 15
        )
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "getUpdates failed"))
        return data.get("result", [])

    # ------------------------------------------------------------ file download
    async def _fetch_file(self, file_id: str) -> bytes:
        """getFile -> download the file bytes. Raises on size/API/download error."""
        info = await self._call("getFile", file_id=file_id)
        size = info.get("file_size") or 0
        if size and size > MAX_FILE:
            raise ValueError("file is too large")
        path = info.get("file_path")
        if not path:
            raise ValueError("file path unavailable")
        url = FILE_API.format(token=self.binding.token, path=path)
        resp = await self._http.get(url, timeout=90.0)
        # Deliberately NOT raise_for_status(): httpx puts the failing URL in the
        # message, and this URL embeds the bot token. Callers relay these errors
        # to the chat, so that would publish the credentials.
        if resp.status_code >= 400:
            raise RuntimeError(f"download failed: HTTP {resp.status_code}")
        content = resp.content
        if len(content) > MAX_FILE:
            raise ValueError("file is too large")
        return content

    @staticmethod
    def _text_attachment(content: bytes, name: str) -> dict:
        return {"name": name, "kind": "text",
                "data": content.decode("utf-8", errors="replace")}

    @staticmethod
    def _b64_attachment(kind: str, content: bytes, mime: str, name: str) -> dict:
        # Any binary payload travels as a data: URI; the kind tells myagent how
        # the model reads it — image/audio natively when the model can, "file"
        # (e.g. PDF) materialized to the workspace for the file_read tool. Never
        # inlined as text.
        mime = mime or "application/octet-stream"
        b64 = base64.b64encode(content).decode()
        return {"name": name, "kind": kind, "mime": mime,
                "data": f"data:{mime};base64,{b64}"}

    async def _extract_attachments(self, msg: dict):
        """Return (attachments, caption, error_note). error_note is a user-facing
        string when a file was present but couldn't be accepted."""
        caption = msg.get("caption") or ""

        if msg.get("photo"):
            photo = msg["photo"][-1]  # largest rendition
            try:
                content = await self._fetch_file(photo["file_id"])
            except Exception as e:
                return [], caption, f"⚠️ Could not download the image: {redact(str(e), self.binding.token)}"
            return [self._b64_attachment("image", content, "image/jpeg", "photo.jpg")], caption, None

        doc = msg.get("document")
        if doc:
            name = doc.get("file_name") or "file"
            mime = (doc.get("mime_type") or "").lower()
            ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
            is_image = mime.startswith("image/")
            is_text = mime.startswith("text/") or mime in _TEXT_MIMES or ext in _TEXT_EXTS
            is_audio = mime.startswith("audio/") or ext in _AUDIO_EXTS
            try:
                content = await self._fetch_file(doc["file_id"])
            except Exception as e:
                return [], caption, f"⚠️ Could not download the file: {redact(str(e), self.binding.token)}"
            if is_image:
                return [self._b64_attachment("image", content, mime or "image/jpeg", name)], caption, None
            if is_text:
                return [self._text_attachment(content, name)], caption, None
            if is_audio:
                return [self._b64_attachment("audio", content, mime or "audio/ogg", name)], caption, None
            return [self._b64_attachment("file", content, mime, name)], caption, None

        # A video from the gallery is not a "document" in the Bot API, but to
        # the person it is a file like any other.
        video = msg.get("video")
        if video:
            try:
                content = await self._fetch_file(video["file_id"])
            except Exception as e:
                return [], caption, f"⚠️ Could not download the video: {redact(str(e), self.binding.token)}"
            return [self._b64_attachment("file", content, video.get("mime_type") or "video/mp4",
                                         video.get("file_name") or "video.mp4")], caption, None

        # An audio *file* ('audio') → attachment; myagent lets the model read it
        # natively or transcribe it with the file_read tool. (Voice notes 'voice' are
        # handled separately: transcribed to text at the edge, see _dispatch.)
        audio = msg.get("audio")
        if audio:
            mime = (audio.get("mime_type") or "audio/mpeg").lower()
            name = audio.get("file_name") or "audio"
            try:
                content = await self._fetch_file(audio["file_id"])
            except Exception as e:
                return [], caption, f"⚠️ Could not download the audio: {redact(str(e), self.binding.token)}"
            return [self._b64_attachment("audio", content, mime, name)], caption, None

        return [], caption, None

    # ------------------------------------------------------------------ dispatch
    async def _dispatch(self, upd: dict) -> None:
        msg = upd.get("message") or {}
        chat = msg.get("chat") or {}
        frm = msg.get("from") or {}
        if not chat:
            return
        chat_id, user_id, username = chat.get("id"), frm.get("id"), frm.get("username")
        # Telegram's display name — many users have no @username, and this is
        # what the provenance line falls back to when the address book has no
        # contact for the id.
        sender_name = " ".join(
            p for p in (frm.get("first_name"), frm.get("last_name")) if p)
        text = msg.get("text")
        # A tapped reply-keyboard button arrives as its label text — map it back
        # to the command it stands for so the shared pipeline handles it.
        if text is not None:
            text = _BUTTON_CMD.get(text.strip(), text)
        has_media = bool(msg.get("photo") or msg.get("document") or msg.get("video")
                         or msg.get("voice") or msg.get("audio"))

        # Message types we still don't handle (video notes, stickers) and no text.
        if text is None and not has_media:
            if any(msg.get(k) for k in ("video_note", "sticker")):
                if self.quick_authorized(user_id, username):
                    await self.send(chat_id, "📎 For now I handle text, files, images and voice messages.")
            return

        self.status.last_update = now_iso()

        attachments = None
        transcribed = False
        if has_media:
            # Don't download anything from users who aren't authorized anyway.
            if not self.quick_authorized(user_id, username):
                await self.process_message(chat_id, user_id, text or "", username=username)
                return
            if msg.get("voice"):
                # Voice note = the user "speaking": transcribe to text at the edge
                # (standalone STT) so it works with any bound agent/model.
                text, err = await self._transcribe_voice(chat_id, msg)
                if err:
                    await self.send(chat_id, err)
                    return
                transcribed = True
            else:
                atts, caption, err = await self._extract_attachments(msg)
                if err:
                    await self.send(chat_id, err)
                    if not atts:
                        return
                attachments = atts or None
                text = caption

        await self.process_message(chat_id, user_id, text or "", username=username,
                                   attachments=attachments, sender_name=sender_name,
                                   transcribed=transcribed)

    async def _transcribe_voice(self, chat_id, msg: dict):
        """Download a voice note and transcribe it locally to text. Returns
        (text, error_note); error_note is a user-facing string on failure."""
        voice = msg.get("voice") or {}
        caption = msg.get("caption") or ""
        try:  # let the user see 'typing…' during download + transcription
            await self._call("sendChatAction", chat_id=chat_id, action="typing")
        except Exception:
            pass
        try:
            content = await self._fetch_file(voice["file_id"])
        except Exception as e:
            return None, f"⚠️ Could not download the voice message: {redact(str(e), self.binding.token)}"
        try:
            # The sender's app language as the hint: on a short note whisper
            # guesses wrong ("Ciao!" came out as Portuguese).
            transcript = await self.client.transcribe(
                content, "voice.oga", (msg.get("from") or {}).get("language_code"))
        except Exception as e:
            log.warning("transcription failed (%s): %s", self.binding.id, e)
            return None, "⚠️ Voice transcription is not available."
        if not transcript:
            return None, "🎙️ I could not make out any speech in that voice message."
        return (caption + "\n\n" + transcript if caption else transcript), None
