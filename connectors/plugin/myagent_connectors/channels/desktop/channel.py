"""Desktop channel: a computer's screen, reached over VNC.

The computer runs any VNC server (krfb, x11vnc, wayvnc, macOS Screen Sharing,
TightVNC...). Nothing of MyAgent is installed there, and that is what makes
the channel the same on every platform: MyAgent is the client
(``channels/rfb.py``).

A Device channel (``channels/remote_device.py``) with VNC as its transport:
the agents it serves (``Binding.agents``), the tool name prefixed with the
binding and the way a picture reaches the model are the Device's. The
binding's URL is the server's address (``vnc://host:5900``), its token the
VNC password.

One tool, ``<binding>_desktop``: an action (look, click, a drag, type, a key,
a wheel turn), then a picture of the screen once it stops changing, with a
ring where the action pointed (DeepSeek, missing its clicks by 100 px, never
saw where they went) and a numbered grid, so a model reads where things are
instead of guessing. It answers with a picture, so a model that cannot see
is never offered it, and it is declared ``attended``, so a turn nobody
watches (a wake) is never offered it either (``_device_defs`` in the core).

The picture is a square of 1000 x 1000 pixels, the screen at its top and
black below it (beside it, for a screen taller than wide), so that a point's
pixels and its thousandths of the picture are the same two numbers. Small
vision models (Qwen3.5 4B, Gemma 4) point in thousandths whatever they are
told, and clicked the taskbar when read as pixels; DeepSeek, told thousandths
of a 1280 x 720 picture, gave its pixels for y every few clicks, 72 % of the
way down to the thing, five times in a row with the miss marked on the
picture. Either reading is now right.

Or it names the text to click (``target``), found by tesseract on the MyAgent
host: the small model, that missed a 36 x 18 button five times running, does
not have to point at all. Without tesseract the argument is not offered.
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
import shutil
import time
import unicodedata

from PIL import Image, ImageChops, ImageDraw, ImageFont

from myagent_connectors.channels import rfb
from myagent_connectors.channels.base import Unreachable
from myagent_connectors.channels.remote_device import DeviceConnector

log = logging.getLogger("connectors.desktop")

CLICKS = {"click": (rfb.LEFT, 1), "double_click": (rfb.LEFT, 2), "right_click": (rfb.RIGHT, 1)}
WHEEL = {"up": rfb.WHEEL_UP, "down": rfb.WHEEL_DOWN}
TOOL = {
    "name": "desktop",
    "description": "The screen: a picture of it, taken after the action, a grid numbering x and y; "
                   "a red ring marks where it pointed.",
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["look", *CLICKS, "scroll", "drag", "type", "key"],
                   "description": "click, double_click, right_click, scroll at target or x, y; "
                                  "drag from there to drop; type text; key text; look. "
                                  "Default: click given a point, else look"},
        "target": {"type": "string", "description": "text on the screen to point at, more precise than x, y"},
        "x": {"type": "integer", "description": "pixels of the picture from its left edge"},
        "y": {"type": "integer", "description": "pixels of the picture from its top edge"},
        "text": {"type": "string",
                 "description": "type: the text. key: e.g. ctrl+s, Return. scroll: up or down"},
        "drop": {"type": "string", "description": "drag: where to drop, x,y or text on the screen"},
    }},
    "returns": "image",
    "attended": True,
}
# A screen the power saving switched off is black to any capture, and moving
# the pointer wakes it. The first frame came torn 2 s after (a laptop, KDE
# Wayland, krfb).
WAKE_WAIT = 3.0
# From an action to the picture of its effect: a menu opening, a key echoed.
# Something slower (an application starting) is the model's next look.
SETTLE = 1.0
# A picture comes in strips, over a second for 1920 x 1080 (krfb sends the
# whole screen even when asked only for what changed), so one taken while a
# window opens is half old, half new: two in a DeepSeek session of 80 calls,
# each misleading it. Pictures are taken until two in a row agree but for this
# share of their pixels (a blinking text cursor: 0.001 %), or for this long.
STEADY_SHARE, STEADY_MAX = 0.001, 6.0
# The ring around where the action pointed: its radius, a fraction of the
# screen's longer side.
RING = 80
# The grid on the screen's part of the picture: a faint line every GRID
# pixels, numbered along the top and left edges, drawn inside the picture.
GRID, GRID_COLOUR, GRID_FONT = 100, (255, 0, 255, 90), 13
# Wheel notches per scroll: about a screenful of a list.
SCROLL_NOTCHES = 5
# The side of the square picture, in pixels: the scale of x and y.
SCALE = 1000
# Before each picture the pointer goes this far right of where the tool left
# it, and back, a pause each way. KWin left krfb with the picture of a menu
# half open (9 times in 10, the application launcher, animations on or off)
# until something else on the screen changed: a hover coming and going is that
# change (23 in 24).
DETOUR, DETOUR_WAIT = 60, 0.5
# OCR of ``target``: the screen in grey, twice as large up to this width (small
# labels), black or white at the first threshold, at the second only when the
# first finds nothing. Measured on 75 labels of a Plasma desktop and a web page:
# 25 of the launcher's 31 on the plain screen, 71 at 140, 74 at 140 then 120.
# At 140 the border of a small button sticks to its text ("Prugnal"); 120
# alone loses other labels (KolourPaint).
OCR_ZOOM_BELOW, OCR_THRESHOLDS = 2500, (140, 120)
OCR_TIMEOUT = 30.0


class Refused(Exception):
    """Arguments the tool cannot act on, worded for the model."""


def _dark(image) -> bool:
    """Black but for a few pixels, such as a cursor the server paints in."""
    histogram = image.convert("L").histogram()
    return sum(histogram[17:]) < image.width * image.height // 1000


def _changed(before, after) -> float:
    """The share of the pixels that differ between two pictures."""
    histogram = ImageChops.difference(before.convert("L"), after.convert("L")).histogram()
    return sum(histogram[1:]) / (before.width * before.height)


def _data_uri(image, point: tuple[int, int] | None = None) -> str:
    image = image.copy()
    if point:
        # Red with white on both sides, so it shows on any colour.
        x, y = point
        radius = max(image.size) // RING
        draw = ImageDraw.Draw(image)
        draw.ellipse((x - radius - 2, y - radius - 2, x + radius + 2, y + radius + 2), outline="white", width=8)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline="red", width=4)
    image.thumbnail((SCALE, SCALE))
    picture = Image.new("RGB", (SCALE, SCALE))
    picture.paste(_grid(image))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _grid(image):
    """``image``, the screen reduced to the picture's scale, with the grid
    drawn over it."""
    layer = Image.new("RGBA", image.size)
    draw, font = ImageDraw.Draw(layer), ImageFont.load_default(size=GRID_FONT)
    for value in range(GRID, SCALE, GRID):
        lines = []
        if value < image.width:
            lines.append(((value, 0, value, image.height), (value + 2, 1)))
        if value < image.height:
            lines.append(((0, value, image.width, value), (1, value + 1)))
        for line, corner in lines:
            draw.line(line, fill=GRID_COLOUR)
            draw.rectangle(draw.textbbox(corner, str(value), font=font), fill=(255, 255, 255, 200))
            draw.text(corner, str(value), fill=(128, 0, 128, 255), font=font)
    return Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def _words(text: str) -> list[str]:
    """Lower case, no accents, no punctuation: the screen and the model write
    the same label differently ("Editor’s Choice", "Search…")."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return [w for w in (re.sub(r"[\W_]", "", w) for w in plain.split()) if w]


async def _find(image, target: str) -> list[tuple[int, int]]:
    """The screen points where ``target`` is written: the middle of each run
    of its words, in order, on one line of text."""
    wanted = _words(target)
    zoom = 2 if image.width < OCR_ZOOM_BELOW else 1
    grey = image.convert("L").resize((image.width * zoom, image.height * zoom), Image.Resampling.LANCZOS)
    for threshold in OCR_THRESHOLDS:
        found = []
        for words in (await _lines(grey.point(lambda v: 255 if v > threshold else 0))).values():
            for i in range(len(words) - len(wanted) + 1):
                run = words[i:i + len(wanted)]
                if [w[0] for w in run] == wanted:
                    left, top = min(w[1] for w in run), min(w[2] for w in run)
                    right, bottom = max(w[1] + w[3] for w in run), max(w[2] + w[4] for w in run)
                    found.append(((left + right) // 2 // zoom, (top + bottom) // 2 // zoom))
        if found:
            return found
    return []


async def _lines(page) -> dict[tuple, list]:
    """The words tesseract reads on ``page``, by line of text: each one with
    its left, top, width and height."""
    png = io.BytesIO()
    page.save(png, "PNG")
    proc = await asyncio.create_subprocess_exec(
        "tesseract", "stdin", "stdout", "--psm", "11", "tsv",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(png.getvalue()), OCR_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise Refused(f"reading the screen took over {OCR_TIMEOUT:.0f} s: use x, y")
    lines: dict[tuple, list] = {}
    for row in out.decode("utf-8", "replace").splitlines()[1:]:
        cells = row.split("\t")
        words = _words(cells[11]) if len(cells) == 12 else []
        if words:  # keyed by block, paragraph, line
            lines.setdefault(tuple(cells[2:5]), []).append((words[0], *map(int, cells[6:10])))
    return lines


def _side(session: rfb.Session) -> int:
    """The screen's longer side: the picture's SCALE pixels, in pixels of the
    screen."""
    return max(session.width, session.height)


def _screen_point(session: rfb.Session, arguments: dict) -> tuple[int, int]:
    """``x``, ``y``, pixels of the picture, as a point of the screen."""
    try:
        x, y = int(float(arguments["x"])), int(float(arguments["y"]))
    except (KeyError, TypeError, ValueError):
        raise Refused(f"{arguments.get('action')} needs x and y")
    side = _side(session)
    width, height = session.width * SCALE // side, session.height * SCALE // side
    if not (0 <= x <= width and 0 <= y <= height):
        raise Refused(f"x goes from 0 to {width}, y from 0 to {height}")
    return min(x * side // SCALE, session.width - 1), min(y * side // SCALE, session.height - 1)


class DesktopConnector(DeviceConnector):
    type = "desktop"
    # Where this tool last left the pointer, as a point of the screen.
    _pointer: tuple[int, int] | None = None

    async def _offered_tools(self) -> list:
        if not self.binding.url:
            return []
        if shutil.which("tesseract"):
            return [TOOL]
        properties = {k: v for k, v in TOOL["parameters"]["properties"].items() if k != "target"}
        properties["drop"] = {**properties["drop"], "description": "drag: where to drop, x,y"}
        return [{**TOOL, "parameters": {**TOOL["parameters"], "properties": properties}}]

    async def _run_tool(self, name: str, arguments: dict) -> dict:
        if name != TOOL["name"]:
            return {"error": f"no tool {name!r} on this desktop"}
        try:
            session = await self._session()
            try:
                point = await self._act(session, arguments)
                await self._repaint(session)
                return {"image": _data_uri(await self._look(session), point)}
            finally:
                await session.close()
        except (Unreachable, rfb.VncError, Refused) as e:
            # The reason, not the generic "could not be reached": a wrong
            # password and a computer switched off call for different answers.
            return {"error": str(e)}

    async def _act(self, session: rfb.Session, arguments: dict) -> tuple[int, int] | None:
        """Do what ``arguments`` ask, then give the screen time to show it.
        The screen point it acted at, if it pointed."""
        action = arguments.get("action")
        text = str(arguments.get("text") or "")
        if not action:
            # Qwen3.5 4B left the action out, 30 calls running: x, y with a
            # description in text, which means a click; or only text
            # ("ctrl+alt+t", "discover"), where a silent look let it believe
            # the key was pressed.
            if arguments.get("target") or arguments.get("x") is not None:
                action = "click"
            elif text:
                raise Refused("text needs action type or key")
            else:
                action = "look"
        if action == "look":
            return None
        point = None
        if action in CLICKS:
            button, times = CLICKS[action]
            point = self._pointer = await self._aim(session, arguments)
            await session.click(*self._pointer, button, times)
        elif action == "scroll":
            wheel = WHEEL.get(text.strip().lower())
            if wheel is None:
                raise Refused("scroll needs text up or down")
            point = self._pointer = ((session.width // 2, session.height // 2)
                                     if arguments.get("x") is None and not arguments.get("target")
                                     else await self._aim(session, arguments))
            await session.click(*self._pointer, wheel, SCROLL_NOTCHES)
        elif action == "drag":
            start = await self._aim(session, arguments)
            point = self._pointer = await self._drop(session, arguments.get("drop"))
            await session.drag(start, point)
        elif action in ("type", "key"):
            if not text:
                raise Refused(f"{action} needs text")
            keys = list(text) if action == "type" else [k.strip() for k in text.split("+")]
            codes = [rfb.keysym(k) for k in keys]
            if None in codes:
                raise Refused(f"unknown key in {text!r}")
            if action == "key":
                await session.press(codes)
            else:
                for code in codes:
                    await session.press([code])
        else:
            raise Refused(f"unknown action {action!r}")
        await asyncio.sleep(SETTLE)
        return point

    async def _aim(self, session: rfb.Session, arguments: dict) -> tuple[int, int]:
        """The screen point an action aims at: its ``target`` read on the
        screen, its ``x``, ``y``, or the two together."""
        target = str(arguments.get("target") or "").strip()
        if not target or not _words(target) or not shutil.which("tesseract"):
            return _screen_point(session, arguments)
        found = await _find(await session.frame(), target)
        if len(found) == 1:
            return found[0]
        if arguments.get("x") is not None:
            # x, y as well: they choose among several, and stand in for a
            # target that is a description rather than text on the screen
            # (DeepSeek wrote "menu icon bottom left" with the icon's x, y).
            x, y = _screen_point(session, arguments)
            return min(found, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2, default=(x, y))
        if not found:
            raise Refused(f'"{target}" not on screen')
        side = _side(session)
        where = "; ".join(f"{x * SCALE // side},{y * SCALE // side}" for x, y in found[:10])
        raise Refused(f'"{target}" is on screen {len(found)} times, at x,y: {where}')

    async def _drop(self, session: rfb.Session, drop) -> tuple[int, int]:
        """Where a drag ends: ``drop`` as x,y of the picture, or text on the
        screen as for ``target``."""
        drop = str(drop or "").strip()
        # Two numbers and nothing but their names and punctuation are a point,
        # however written: "520,300", "[520, 300]", DeepSeek's "x: 950, y: 400".
        numbers = re.findall(r"\d+(?:\.\d+)?", drop)
        if len(numbers) == 2 and set(re.sub(r"[\d.\s]", "", drop.lower())) <= set("xy:=,;()[]{}"):
            return _screen_point(session, {"x": numbers[0], "y": numbers[1]})
        if not _words(drop) or not shutil.which("tesseract"):
            raise Refused("drag needs drop: x,y" + (" or text on the screen" if shutil.which("tesseract") else ""))
        return await self._aim(session, {"target": drop})

    async def _repaint(self, session: rfb.Session) -> None:
        """Make the screen change and change back (see DETOUR), so the picture
        is today's. A pointer the tool has not placed yet goes to the middle of
        the screen: left alone, the first look after a restart got the picture
        krfb had kept from before the screen went off, dimmed and 67 minutes
        old, which is not dark enough for ``_look`` to wake it."""
        x, y = self._pointer = self._pointer or (session.width // 2, session.height // 2)
        await session.point(min(x + DETOUR, session.width - 2), y)
        await asyncio.sleep(DETOUR_WAIT)
        await session.point(x, y)
        await asyncio.sleep(DETOUR_WAIT)

    async def _look(self, session: rfb.Session):
        image = await session.frame()
        if _dark(image):
            log.info("desktop %s: the screen is dark, waking it", self.binding.id)
            # A hand on the mouse: the pointer ends in the middle of the screen.
            await session.point(session.width // 2, session.height // 2)
            self._pointer = (session.width // 2 + 1, session.height // 2)
            await session.point(*self._pointer)
            await asyncio.sleep(WAKE_WAIT)
            image = await session.frame()
        deadline = time.monotonic() + STEADY_MAX
        while True:
            later = await session.frame()
            if _changed(image, later) <= STEADY_SHARE or time.monotonic() > deadline:
                return later
            image = later

    async def _session(self) -> rfb.Session:
        try:
            return await rfb.connect(self.binding.url, self.binding.token)
        except (OSError, asyncio.TimeoutError) as e:
            raise self._unreachable(e)

    async def verify(self) -> dict:
        """The Test button: log in and read the name the server gives itself."""
        session = await self._session()
        await session.close()
        return {"name": session.name or self.binding.url}
