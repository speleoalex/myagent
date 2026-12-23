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

The picture is a square of 1000 x 1000 pixels, the screen stretched to fill
it, so that a point's pixels and its thousandths of the picture are the same
two numbers. Small vision models (Qwen3.5 4B, Gemma 4) point in thousandths
whatever they are told, and clicked the taskbar when read as pixels;
DeepSeek, told thousandths of a 1280 x 720 picture, gave its pixels for y
every few clicks, 72 % of the way down to the thing, five times in a row with
the miss marked on the picture. Either reading is now right. Until 2026-12-21
the screen sat at the top of the square, black below: clicking 20 small words
of a web page, stretched hit as often or more (DeepSeek 24 of 60 against 11
of 40, Kimi K3 60 of 60 against 36 of 40) for the same tokens, and the screen
alone, 1000 x 563, hit less (2 of 20, 14 of 20).

A look at a point is a closer picture: a quarter of the last one around it,
stretched the same way, and the next x, y are pixels of that picture. The same
20 words: DeepSeek 17 of 20, Gemma 4 31B 16 of 20, Qwen3.5 4B 9 of 12, which
hit none of them on the whole screen. Any other action shows the whole screen
again.

Each action's picture is compared with the turn's last one, or, for the
turn's first action, with the screen just before it. When nothing changed,
the answer says so before the picture; typing that shows nowhere is not OK,
and the answer says how to choose the field.
When the page moved under a click, the ring is on what was clicked, where it
is now (``_followed``).

Or it names the text to click (``target``), found by tesseract on the MyAgent
host: the small model, that missed a 36 x 18 button five times running, does
not have to point at all. Text not in the picture comes back as an ERROR
with the text most like it, and where (the tooltip "Cerca su Wikipedia" for
the field "Cerca in Wikipedia"). Without tesseract the argument is not
offered.
"""
from __future__ import annotations

import asyncio
import base64
import difflib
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
                                  "drag from there to drop; type text, first clicking target or x, y "
                                  "if given; key text; look, closer around target or x, y if given. "
                                  "Default: click given a point, else look"},
        "target": {"type": "string", "description": "text on the screen to point at, more precise than x, y"},
        "x": {"type": "integer", "description": "pixels of the last picture from its left edge"},
        "y": {"type": "integer", "description": "pixels of the last picture from its top edge"},
        "text": {"type": "string",
                 "description": "type: the text. key: e.g. ctrl+s, Return. scroll: up or down"},
        "drop": {"type": "string", "description": "drag: where to drop, x,y or text on the screen"},
    }},
    "returns": "image",
    # Every answer is a frame of the same screen: a view, of which only the
    # newest is shown (app/tools/resources.py). A film of twenty clicks is not
    # a result, and the chat drew all twenty.
    "view": True,
    "attended": True,
}
# A screen the power saving switched off is black to any capture, and moving
# the pointer wakes it. The first frame came torn 2 s after (a laptop, KDE
# Wayland, krfb).
WAKE_WAIT = 3.0
# From an action to the picture of its effect: a menu opening, a key echoed.
# Something slower (an application starting) is the model's next look.
SETTLE = 1.0
# From the click into a field to the first key typed in it.
FOCUS_WAIT = 0.3
# A picture comes in strips, over a second for 1920 x 1080 (krfb sends the
# whole screen even when asked only for what changed), so one taken while a
# window opens is half old, half new: two in a DeepSeek session of 80 calls,
# each misleading it. Pictures are taken until two in a row agree but for this
# share of their pixels (a blinking text cursor: 0.001 %), or for this long.
STEADY_SHARE, STEADY_MAX = 0.001, 6.0
# An action that changed the screen no more than two frames of a still screen
# differ says so: the model never sees two pictures together (a device's
# picture lives one round). DeepSeek clicked an address bar five times, each
# picture like the one before, and typed the new address after the old one.
UNCHANGED = "the screen did not change"
# Typing that shows nowhere went to no field. Qwen3.5 4B, asked to type an
# address in a browser's bar, typed it with no field chosen first, every run.
# Told only UNCHANGED, it typed again or pressed Return: 0 of 5. Told to give
# the field's target, it described the bar ("barra degli indirizzi"), text
# found nowhere on the screen: 0 of 5. Told x, y, its y fell 30 to 70 below
# the 28 px bar: 0 of 5. Told the key, ctrl+l, after an OK: 3 of 10, the
# rest read OK as done and answered, or pressed Return without typing again.
# A password prompt that does not echo is the case this misreads.
UNTYPED = ("NOT typed: " + UNCHANGED + ". A browser's address bar: key ctrl+l, then type. "
           "Another field: type with its x, y")
# The ring follows what was clicked when it moved: a page scrolling to the
# section clicked carried Wikipedia's contents 100 px up, the ring sat on
# «Culture» instead of «Economy», and Qwen3.5 4B, believing it had missed,
# typed "Culture" into the page. The point's surroundings, an eighth of the
# screen's sides, three quarters of it above the point (an item opened pushes
# down what is under it, not what is above), are looked for up and down a
# third of the screen as ink: the patch's less common side of its middle grey,
# so a link turned bold and black is the same ink. A move is taken when its
# mismatch is at most FOLLOW_MATCH, and FOLLOW_MARGIN below the one in place
# and below any other move more than FOLLOW_NEAR px away: on that click 0.37,
# against 0.67 and 0.85 (a patch centred on the point: 0.46, the lines under
# the link matching 22 px lower).
FOLLOW_PATCH, FOLLOW_REACH, FOLLOW_NEAR = 8, 3, 2
FOLLOW_MATCH, FOLLOW_MARGIN, FOLLOW_CONTRAST = 0.6, 0.15, 40
# The ring around where the action pointed: its radius, a fraction of the
# picture's side.
RING = 80
# The grid on the picture: a faint line every GRID pixels, numbered along the
# top and left edges, drawn inside the picture.
GRID, GRID_COLOUR, GRID_FONT = 100, (255, 0, 255, 90), 13
# Wheel notches per scroll: about a screenful of a list.
SCROLL_NOTCHES = 5
# The side of the square picture, in pixels: the scale of x and y.
SCALE = 1000
# A look at a point shows the last picture's sides divided by ZOOM, down to
# the screen's divided by ZOOM_LIMIT (240 x 135 of a 1080p screen, its text
# about four times as large as on the whole screen).
ZOOM, ZOOM_LIMIT = 2, 8
# Text like ``target`` offered when it is not in the picture, at least this
# alike (difflib's ratio): "cerca su wikipedia" for "Cerca in Wikipedia".
# Then a word of ``target`` on the screen, of at least ALIKE_WORD letters:
# Qwen3.5 4B sent the user's whole phrase, «Gemellaggio» nell'indice a
# sinistra, three times out of three.
ALIKE, ALIKE_SHOWN, ALIKE_WORD = 0.7, 5, 4
# A quoted part of ``target`` is looked for when the whole is not there.
QUOTED = re.compile(r'(?<!\w)[«“"\']([^»”"\']+)[»”"\']')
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


def _followed(before, after, point: tuple[int, int]) -> tuple[int, int]:
    """Where what surrounded ``point`` in ``before`` is in ``after``: the
    point itself, unless it moved up or down (see FOLLOW_PATCH)."""
    width, height = before.width // FOLLOW_PATCH, before.height // FOLLOW_PATCH
    left = min(max(point[0] - width // 2, 0), before.width - width)
    top = min(max(point[1] - height * 3 // 4, 0), before.height - height)
    patch = before.convert("L").crop((left, top, left + width, top + height))
    low, high = patch.getextrema()
    if high - low < FOLLOW_CONTRAST:
        return point  # a plain area: nothing to recognise
    middle = (low + high) // 2
    dark = sum(patch.histogram()[:middle]) * 2 < width * height
    table = [255 if (v < middle) == dark else 0 for v in range(256)]
    old, ink = patch.point(table), after.convert("L").point(table)
    old_ink = old.histogram()[255]

    def mismatch(shift: int) -> float:
        new = ink.crop((left, top + shift, left + width, top + shift + height))
        return ImageChops.difference(old, new).histogram()[255] / max(old_ink + new.histogram()[255], 1)

    reach = before.height // FOLLOW_REACH
    scores = {shift: mismatch(shift) for shift in range(max(-top, -reach),
                                                        min(before.height - height - top, reach) + 1)}
    best = min(scores, key=scores.get)
    rival = min((score for shift, score in scores.items() if abs(shift - best) > FOLLOW_NEAR), default=1.0)
    if best and scores[best] <= FOLLOW_MATCH and scores[best] + FOLLOW_MARGIN <= rival:
        return point[0], point[1] + best
    return point


# The part of the screen a picture shows: left, top, width, height, in pixels
# of the screen.
View = tuple[int, int, int, int]


def _to_screen(view: View, x: int, y: int) -> tuple[int, int]:
    left, top, width, height = view
    return left + min(x * width // SCALE, width - 1), top + min(y * height // SCALE, height - 1)


def _to_picture(view: View, point: tuple[int, int]) -> tuple[int, int]:
    left, top, width, height = view
    return (point[0] - left) * SCALE // width, (point[1] - top) * SCALE // height


def _zoom(view: View, point: tuple[int, int], screen: tuple[int, int]) -> View:
    """A ZOOM times closer view around ``point``, inside the screen."""
    width = max(view[2] // ZOOM, screen[0] // ZOOM_LIMIT)
    height = max(view[3] // ZOOM, screen[1] // ZOOM_LIMIT)
    left = min(max(point[0] - width // 2, 0), screen[0] - width)
    top = min(max(point[1] - height // 2, 0), screen[1] - height)
    return left, top, width, height


def _data_uri(image, view: View, point: tuple[int, int] | None = None) -> str:
    left, top, width, height = view
    picture = _grid(image.crop((left, top, left + width, top + height))
                    .resize((SCALE, SCALE), Image.Resampling.LANCZOS))
    if point:
        # Red with white on both sides, so it shows on any colour.
        x, y = _to_picture(view, point)
        radius = SCALE // RING
        draw = ImageDraw.Draw(picture)
        draw.ellipse((x - radius - 2, y - radius - 2, x + radius + 2, y + radius + 2), outline="white", width=8)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline="red", width=4)
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _grid(image):
    """``image``, the picture, with the grid drawn over it."""
    layer = Image.new("RGBA", image.size)
    draw, font = ImageDraw.Draw(layer), ImageFont.load_default(size=GRID_FONT)
    for value in range(GRID, SCALE, GRID):
        for line, corner in (((value, 0, value, SCALE), (value + 2, 1)), ((0, value, SCALE, value), (1, value + 1))):
            draw.line(line, fill=GRID_COLOUR)
            draw.rectangle(draw.textbbox(corner, str(value), font=font), fill=(255, 255, 255, 200))
            draw.text(corner, str(value), fill=(128, 0, 128, 255), font=font)
    return Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def _words(text: str) -> list[str]:
    """Lower case, no accents, no punctuation: the screen and the model write
    the same label differently ("Editor’s Choice", "Search…")."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return [w for w in (re.sub(r"[\W_]", "", w) for w in plain.split()) if w]


async def _find(image, target: str) -> tuple[list[tuple[int, int]], list[tuple[str, tuple[int, int]]]]:
    """The points of ``image`` where ``target`` is written, or else its quoted
    part: the middle of each run of its words, in order, on one line of text.
    When there is none, the text most alike it, best first, with its point."""
    wanted = _words(target)
    phrases = [wanted] + [_words(part) for part in QUOTED.findall(target)]
    zoom = 2 if image.width < OCR_ZOOM_BELOW else 1
    grey = image.convert("L").resize((image.width * zoom, image.height * zoom), Image.Resampling.LANCZOS)
    alike: dict[str, tuple[float, tuple[int, int]]] = {}
    for threshold in OCR_THRESHOLDS:
        found: list[list[tuple[int, int]]] = [[] for _ in phrases]
        for words in (await _lines(grey.point(lambda v: 255 if v > threshold else 0))).values():
            for size in {len(phrase) for phrase in phrases if phrase}:
                for i in range(len(words) - size + 1):
                    run = words[i:i + size]
                    left, top = min(w[1] for w in run), min(w[2] for w in run)
                    right, bottom = max(w[1] + w[3] for w in run), max(w[2] + w[4] for w in run)
                    middle = ((left + right) // 2 // zoom, (top + bottom) // 2 // zoom)
                    text = [w[0] for w in run]
                    for phrase, points in zip(phrases, found):
                        if text == phrase:
                            points.append(middle)
                    if size == len(wanted) and text != wanted:
                        ratio = difflib.SequenceMatcher(None, " ".join(wanted), " ".join(text)).ratio()
                        if ratio >= ALIKE:
                            alike.setdefault(" ".join(text), (ratio, middle))
            for word, left, top, width, height in words:
                if word in wanted and len(word) >= ALIKE_WORD:
                    # Below any ALIKE ratio, the longer word first.
                    middle = ((left + width // 2) // zoom, (top + height // 2) // zoom)
                    alike.setdefault(word, (len(word) / 100, middle))
        points = next((points for points in found if points), [])
        if points:
            return points, []
    best = sorted(alike.items(), key=lambda item: -item[1][0])[:ALIKE_SHOWN]
    return [], [(text, middle) for text, (_, middle) in best]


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


def _action(arguments: dict) -> str:
    """The action ``arguments`` ask for, also when they leave it out."""
    action = arguments.get("action")
    if action:
        return str(action)
    # Qwen3.5 4B left the action out, 30 calls running: x, y with a
    # description in text, which means a click; or only text ("ctrl+alt+t",
    # "discover"), where a silent look let it believe the key was pressed.
    if arguments.get("target") or arguments.get("x") is not None:
        return "click"
    if arguments.get("text"):
        raise Refused("text needs action type or key")
    return "look"


def _screen_point(view: View, arguments: dict) -> tuple[int, int]:
    """``x``, ``y``, pixels of the picture of ``view``, as a point of the
    screen."""
    try:
        x, y = int(float(arguments["x"])), int(float(arguments["y"]))
    except (KeyError, TypeError, ValueError):
        raise Refused(f"{arguments.get('action')} needs x and y")
    if not (0 <= x <= SCALE and 0 <= y <= SCALE):
        raise Refused(f"x and y go from 0 to {SCALE}")
    return _to_screen(view, x, y)


class DesktopConnector(DeviceConnector):
    type = "desktop"
    # Where this tool last left the pointer, as a point of the screen.
    _pointer: tuple[int, int] | None = None
    # What the model's last picture shows, closer than the whole screen after
    # a look at a point: the frame of its next x, y.
    _view: View | None = None
    # The screen of the model's last picture: what the next action changes.
    _frame: Image.Image | None = None

    async def device(self, agent):
        """A turn's tools. Its model has seen no picture yet (one lives a
        round), so its x, y are of the whole screen, and the screen may have
        changed since the last picture: the first action measures what it
        changes from the screen as it is."""
        tools = await super().device(agent)
        if tools:
            self._view = self._frame = None
        return tools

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
                whole = (0, 0, session.width, session.height)
                view = self._view or whole
                if view[0] + view[2] > session.width or view[1] + view[3] > session.height:
                    view = whole  # the screen's size changed since
                action = _action(arguments)
                if action != "look" and (self._frame is None or self._frame.size != whole[2:]):
                    # krfb's picture before a repaint can be hours old.
                    await self._repaint(session)
                    self._frame = await self._look(session)
                before = self._frame
                # A refused call shows no picture: the model still has the last one.
                point, self._view = await self._act(session, action, arguments, view)
                await self._repaint(session)
                frame = self._frame = await self._look(session)
                answer = {}
                if action != "look":
                    if _changed(before, frame) <= STEADY_SHARE:
                        answer["result"] = UNTYPED if action == "type" else "OK\n" + UNCHANGED
                    elif point and action not in ("scroll", "drag"):
                        point = _followed(before, frame, point)
                return {**answer, "image": _data_uri(frame, self._view or whole, point)}
            finally:
                await session.close()
        except (Unreachable, rfb.VncError, Refused) as e:
            # The reason, not the generic "could not be reached": a wrong
            # password and a computer switched off call for different answers.
            return {"error": str(e)}

    async def _act(self, session: rfb.Session, action: str, arguments: dict,
                   view: View) -> tuple[tuple[int, int] | None, View | None]:
        """Do ``action`` as ``arguments`` ask, their points in the picture of
        ``view``, then give the screen time to show it. The screen point it
        acted at if it pointed, and the view of the next picture (None: the
        whole screen)."""
        text = str(arguments.get("text") or "")
        pointed = bool(arguments.get("target")) or arguments.get("x") is not None
        if action == "look":
            if not pointed:
                return None, None
            return None, _zoom(view, await self._aim(session, arguments, view), (session.width, session.height))
        point = None
        if action in CLICKS:
            button, times = CLICKS[action]
            point = self._pointer = await self._aim(session, arguments, view)
            await session.click(*self._pointer, button, times)
        elif action == "scroll":
            wheel = WHEEL.get(text.strip().lower())
            if wheel is None:
                raise Refused("scroll needs text up or down")
            point = self._pointer = (await self._aim(session, arguments, view) if pointed
                                     else (session.width // 2, session.height // 2))
            await session.click(*self._pointer, wheel, SCROLL_NOTCHES)
        elif action == "drag":
            start = await self._aim(session, arguments, view)
            point = self._pointer = await self._drop(session, arguments.get("drop"), view)
            await session.drag(start, point)
        elif action in ("type", "key"):
            if not text:
                raise Refused(f"{action} needs text")
            keys = list(text) if action == "type" else [k.strip() for k in text.split("+")]
            codes = [rfb.keysym(k) for k in keys]
            if None in codes:
                raise Refused(f"unknown key in {text!r}")
            if action == "type" and pointed:
                # Into the field it names: one call, not a click and a type
                # with a picture each, and no focus lost between them.
                point = self._pointer = await self._aim(session, arguments, view)
                await session.click(*point)
                await asyncio.sleep(FOCUS_WAIT)
            if action == "key":
                await session.press(codes)
            else:
                for code in codes:
                    await session.press([code])
        else:
            raise Refused(f"unknown action {action!r}")
        await asyncio.sleep(SETTLE)
        return point, None

    async def _aim(self, session: rfb.Session, arguments: dict, view: View) -> tuple[int, int]:
        """The screen point an action aims at: its ``target`` read in the
        picture of ``view`` (text the model cannot see is not looked for), its
        ``x``, ``y``, or the two together."""
        target = str(arguments.get("target") or "").strip()
        if not target or not _words(target) or not shutil.which("tesseract"):
            return _screen_point(view, arguments)
        left, top, width, height = view
        found, alike = await _find((await session.frame()).crop((left, top, left + width, top + height)), target)
        found = [(left + x, top + y) for x, y in found]
        if len(found) == 1:
            return found[0]
        if arguments.get("x") is not None:
            # x, y as well: they choose among several, and stand in for a
            # target that is a description rather than text on the screen
            # (DeepSeek wrote "menu icon bottom left" with the icon's x, y).
            x, y = _screen_point(view, arguments)
            return min(found, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2, default=(x, y))
        if found:
            where = "; ".join("{},{}".format(*_to_picture(view, p)) for p in found[:10])
            raise Refused(f'"{target}" is in the picture {len(found)} times, at x,y: {where}')
        if not alike:
            raise Refused(f'"{target}" not in the picture')
        # What the screen says instead ("Cerca su Wikipedia"), with where, so
        # the next call need not guess either.
        where = "; ".join('"{}" {},{}'.format(text, *_to_picture(view, (left + x, top + y)))
                          for text, (x, y) in alike)
        raise Refused(f'"{target}" not in the picture; alike, at x,y: {where}')

    async def _drop(self, session: rfb.Session, drop, view: View) -> tuple[int, int]:
        """Where a drag ends: ``drop`` as x,y of the picture, or text on the
        screen as for ``target``."""
        drop = str(drop or "").strip()
        # Two numbers and nothing but their names and punctuation are a point,
        # however written: "520,300", "[520, 300]", DeepSeek's "x: 950, y: 400".
        numbers = re.findall(r"\d+(?:\.\d+)?", drop)
        if len(numbers) == 2 and set(re.sub(r"[\d.\s]", "", drop.lower())) <= set("xy:=,;()[]{}"):
            return _screen_point(view, {"x": numbers[0], "y": numbers[1]})
        if not _words(drop) or not shutil.which("tesseract"):
            raise Refused("drag needs drop: x,y" + (" or text on the screen" if shutil.which("tesseract") else ""))
        return await self._aim(session, {"target": drop}, view)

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
