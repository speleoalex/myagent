"""A VNC client (RFB 3.8) for the Desktop channel: log in, read the screen,
use the mouse and the keyboard.

It sits here and not in ``channels/desktop/`` because the registry loads a
channel folder as one lone module, which cannot import a file beside it.

Only what the channel uses: VNC authentication (or none), the Zlib encoding
with Raw as the fallback every server has, the whole screen per request. The
channel opens one connection per tool call, so nothing survives between calls.

The client takes the cursor as a separate shape (Cursor pseudo-encoding) and
throws it away: a server that paints it into the frame paints it where it
believes the pointer is, and krfb believes (0, 0) whatever the pointer does.
"""
from __future__ import annotations

import asyncio
import struct
import zlib
from urllib.parse import urlsplit

from PIL import Image

try:  # cryptography >= 43 keeps DES among the "decrepit" ciphers
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
except ImportError:
    from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives.ciphers import Cipher, modes

DEFAULT_PORT = 5900
CONNECT_TIMEOUT = 5.0
# Long enough for a whole Raw frame over a slow link: 8 MB took 9 s between
# the Jetson Orin and a laptop on ZeroTier.
READ_TIMEOUT = 30.0
# A click's pauses: after the pointer moves, and with the button held. krfb
# hands the input to the compositor through the desktop portal, which can
# reorder a motion and the press after it: sent back to back, 5 clicks in 30
# got lost or landed where the pointer had been. With these, 30 in 30 landed
# (KDE Plasma 6.8).
MOVE_PAUSE, HOLD = 0.2, 0.1
# After each key event, for the same reason: sent back to back, "abc" came
# out as "acbbbbbbbbb", the release of b arriving after c. With 10 ms letters
# went missing, from 20 ms none did: about ten characters a second. Over
# ZeroTier, pings up to 170 ms, none of 2,660 went missing either. A second
# client watching the screen keeps krfb busy, and it passes keys on in bursts
# whatever their pace: at 50, 100 and 150 ms, 12, 4 and 3 of 880 got lost;
# waiting for the server's answer after each key made it worse (keys held
# that long repeat).
KEY_PAUSE = 0.05
# A drag moves in steps with the button held: applications start a drag only
# after some motion past a threshold (Qt: 10 px), and a web page's drag and
# drop wants motion events over its drop zone. Then it moves this far either
# side of the end and back before the release: Chrome drops where it last saw
# the pointer, which lags, so a drop just inside a zone's edge landed outside
# 3 times in 3, and inside 3 in 3 with these moves.
DRAG_STEPS, DRAG_PAUSE, DRAG_WIGGLE = 10, 0.05, 4
_RAW, _ZLIB, _CURSOR = 0, 6, -239
_NONE, _VNC_AUTH = 1, 2
# Pointer buttons as RFB numbers them; the wheel is two buttons.
LEFT, MIDDLE, RIGHT, WHEEL_UP, WHEEL_DOWN = 1, 2, 4, 8, 16
# X11 keysyms, the key codes of RFB, by the names a model writes.
KEYS = {
    "return": 0xff0d, "enter": 0xff0d, "tab": 0xff09, "escape": 0xff1b,
    "esc": 0xff1b, "backspace": 0xff08, "delete": 0xffff, "del": 0xffff,
    "insert": 0xff63, "home": 0xff50, "end": 0xff57, "pageup": 0xff55,
    "pagedown": 0xff56, "left": 0xff51, "up": 0xff52, "right": 0xff53,
    "down": 0xff54, "space": 0x20, "shift": 0xffe1, "ctrl": 0xffe3,
    "control": 0xffe3, "alt": 0xffe9, "super": 0xffeb, "win": 0xffeb,
    "meta": 0xffeb, "cmd": 0xffeb,
    **{f"f{n}": 0xffbe + n - 1 for n in range(1, 13)},
}
# 32 bits per pixel, little endian, true colour: B, G, R, padding in memory.
_PIXEL_FORMAT = struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0)


class VncError(RuntimeError):
    """A refusal or a broken exchange, worded for the person who reads it."""


def address(url: str) -> tuple[str, int]:
    """``vnc://host:port``, ``host:port`` or ``host`` (port 5900)."""
    text = (url or "").strip()
    parts = urlsplit(text if "://" in text else "vnc://" + text)
    try:
        port = parts.port or DEFAULT_PORT
    except ValueError:
        port = 0
    if parts.scheme != "vnc" or not parts.hostname or not port:
        raise VncError(f"not a VNC address: {url!r} (write vnc://host:5900)")
    return parts.hostname, port


def keysym(key: str) -> int | None:
    """The keysym of a key name (``Return``, ``ctrl``, ``F5``) or of one
    character. None for a name it does not know."""
    if len(key) == 1:
        code = ord(key)
        if code < 0x20:
            return {"\n": KEYS["return"], "\t": KEYS["tab"]}.get(key)
        # Latin-1 characters are their own keysym, the others are Unicode's.
        return code if code <= 0x7e or 0xa0 <= code <= 0xff else 0x01000000 + code
    return KEYS.get(key.lower().replace("_", "").replace(" ", ""))


def auth_response(password: str, challenge: bytes) -> bytes:
    """VNC authentication: DES over the challenge, keyed with the password's
    first 8 bytes, each byte's bits reversed (a quirk of the first server that
    every server copies). Triple DES with three equal keys is single DES."""
    raw = password.encode("latin-1", "replace")[:8].ljust(8, b"\0")
    key = bytes(int(f"{b:08b}"[::-1], 2) for b in raw)
    encryptor = Cipher(TripleDES(key * 3), modes.ECB()).encryptor()
    return encryptor.update(challenge) + encryptor.finalize()


class Session:
    """One logged-in connection. ``width``, ``height`` and ``name`` are the
    server's own."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._reader, self._writer = reader, writer
        # Zlib is one stream per connection, not one per rectangle.
        self._inflater = zlib.decompressobj()
        self.width = self.height = 0
        self.name = ""

    async def _read(self, size: int) -> bytes:
        try:
            return await asyncio.wait_for(self._reader.readexactly(size), READ_TIMEOUT)
        except asyncio.IncompleteReadError:
            raise VncError("the VNC server closed the connection")
        except asyncio.TimeoutError:
            raise VncError(f"the VNC server sent nothing for {READ_TIMEOUT:.0f} s")

    async def _send(self, data: bytes) -> None:
        self._writer.write(data)
        await self._writer.drain()

    async def _reason(self) -> str:
        size = struct.unpack(">I", await self._read(4))[0]
        return (await self._read(min(size, 1000))).decode("utf-8", "replace")

    async def login(self, password: str) -> None:
        version = await self._read(12)
        if not version.startswith(b"RFB 003."):
            raise VncError("not a VNC server")
        if int(version[8:11]) < 8:
            raise VncError(f"the server speaks {version.decode().strip()}, this client RFB 3.8")
        await self._send(b"RFB 003.008\n")
        count = (await self._read(1))[0]
        if not count:
            raise VncError(f"the VNC server refused: {await self._reason()}")
        offered = await self._read(count)
        if _VNC_AUTH in offered:
            await self._send(bytes([_VNC_AUTH]))
            await self._send(auth_response(password, await self._read(16)))
        elif _NONE in offered:
            await self._send(bytes([_NONE]))
        else:
            raise VncError(f"no authentication this client speaks (the server offers {list(offered)}): "
                           "set a VNC password on the server")
        if struct.unpack(">I", await self._read(4))[0]:
            raise VncError(f"VNC login refused: {await self._reason() or 'wrong password'}")
        await self._send(b"\x01")  # shared: whoever is watching stays connected
        self.width, self.height = struct.unpack(">HH", await self._read(4))
        await self._read(16)  # the server's pixel format, replaced below
        self.name = await self._reason()
        await self._send(b"\x00\x00\x00\x00" + _PIXEL_FORMAT)
        await self._send(struct.pack(">BxHiii", 2, 3, _ZLIB, _RAW, _CURSOR))

    async def frame(self) -> Image.Image:
        """The whole screen, as it is now."""
        width, height = self.width, self.height
        await self._send(struct.pack(">BBHHHH", 3, 0, 0, 0, width, height))
        pixels = bytearray(width * height * 4)
        covered = 0
        while covered < width * height:
            kind = (await self._read(1))[0]
            if kind == 2:  # Bell
                continue
            if kind == 3:  # ServerCutText: the clipboard, not asked for
                await self._read(3)
                await self._reason()
                continue
            if kind != 0:
                raise VncError(f"unexpected VNC message {kind}")
            count = struct.unpack(">xH", await self._read(3))[0]
            for _ in range(count):
                x, y, w, h, encoding = struct.unpack(">HHHHi", await self._read(12))
                if encoding == _CURSOR:  # its pixels, then its mask
                    await self._read(w * h * 4 + (w + 7) // 8 * h)
                    continue
                if x + w > width or y + h > height:
                    raise VncError("the VNC server sent a rectangle outside the screen")
                if encoding == _RAW:
                    data = await self._read(w * h * 4)
                elif encoding == _ZLIB:
                    size = struct.unpack(">I", await self._read(4))[0]
                    data = self._inflater.decompress(await self._read(size))
                else:
                    raise VncError(f"the VNC server sent encoding {encoding}, not asked for")
                if len(data) != w * h * 4:
                    raise VncError("the VNC server sent a damaged rectangle")
                for row in range(h):
                    start = ((y + row) * width + x) * 4
                    pixels[start:start + w * 4] = data[row * w * 4:(row + 1) * w * 4]
                covered += w * h
        return Image.frombuffer("RGB", (width, height), bytes(pixels), "raw", "BGRX")

    async def point(self, x: int, y: int, buttons: int = 0) -> None:
        """Move the pointer to ``x``, ``y`` with ``buttons`` held."""
        await self._send(struct.pack(">BBHH", 5, buttons, x, y))

    async def click(self, x: int, y: int, button: int = LEFT, times: int = 1) -> None:
        """Press and release ``button`` at ``x``, ``y``: a wheel notch too."""
        await self.point(x, y)
        await asyncio.sleep(MOVE_PAUSE)
        for _ in range(times):
            await self.point(x, y, button)
            await asyncio.sleep(HOLD)
            await self.point(x, y)

    async def drag(self, start: tuple[int, int], end: tuple[int, int], button: int = LEFT) -> None:
        """Press ``button`` at ``start``, move to ``end`` in steps, a few
        moves on the spot for the drop zone to notice, then release."""
        await self.point(*start)
        await asyncio.sleep(MOVE_PAUSE)
        await self.point(*start, button)
        await asyncio.sleep(HOLD)
        for step in range(1, DRAG_STEPS + 1):
            await self.point(start[0] + (end[0] - start[0]) * step // DRAG_STEPS,
                             start[1] + (end[1] - start[1]) * step // DRAG_STEPS, button)
            await asyncio.sleep(DRAG_PAUSE)
        for side in (DRAG_WIGGLE, -DRAG_WIGGLE, 0):
            await self.point(min(max(end[0] + side, 0), self.width - 1), end[1], button)
            await asyncio.sleep(HOLD)
        await asyncio.sleep(MOVE_PAUSE)
        await self.point(*end)

    async def press(self, keysyms: list[int]) -> None:
        """Hold the keys down in order and release them the other way round:
        ``[ctrl, s]`` is Ctrl+S."""
        for down, codes in ((1, keysyms), (0, keysyms[::-1])):
            for code in codes:
                await self._send(struct.pack(">BBxxI", 4, down, code))
                await asyncio.sleep(KEY_PAUSE)

    async def close(self) -> None:
        self._writer.close()
        try:
            await self._writer.wait_closed()
        except OSError:
            pass


async def connect(url: str, password: str) -> Session:
    """A session logged in to the server at ``url``. Raises VncError, or
    OSError / asyncio.TimeoutError when the server cannot be reached."""
    host, port = address(url)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), CONNECT_TIMEOUT)
    session = Session(reader, writer)
    try:
        await session.login(password)
    except BaseException:
        await session.close()
        raise
    return session
