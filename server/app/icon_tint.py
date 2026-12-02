"""The installable app's icons, repainted in this server's instance color.

Two MyAgent servers installed as apps on the same phone or desktop differ by
name only under the icon, and a launcher is read by picture first. So the PNGs
in ui/icons are templates — a white robot over Bootstrap's blue (#0d6efd),
shaded darker toward the bottom — and the blue is swapped for `instance_color`
when the browser fetches them (see the /icons route in server/main.py).

Every pixel of the template is a sum of the two inks, the glyph's white and the
shaded blue: ``pixel = t * white + k * blue``. The blue's red channel is tiny,
so red and blue give both weights exactly (antialiased edges and the gradient
included), and the repainted pixel is ``t * glyph + k * color``. On a light
color the glyph turns dark, with the same luminance threshold the UI uses for
navbar text (``App._contrastText`` in ui/js/app.js), or a yellow app would
carry an invisible robot.

Standard library only (zlib/struct). The decoder accepts what the icons are,
8-bit RGBA, non-interlaced; anything else is served untouched.
"""
import struct
import zlib
from functools import lru_cache
from pathlib import Path

_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_TEMPLATE_BLUE = (13, 110, 253)   # #0d6efd, the top of the template gradient
_LIGHT_GLYPH = (255, 255, 255)
_DARK_GLYPH = (33, 37, 41)        # Bootstrap's dark body, as the UI uses it


def _chunks(data: bytes):
    if not data.startswith(_SIGNATURE):
        raise ValueError("not a PNG")
    pos = len(_SIGNATURE)
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        yield kind, data[pos + 8:pos + 8 + length]
        pos += 12 + length


def _decode(data: bytes) -> tuple[int, int, bytearray]:
    """(width, height, RGBA bytes) of an 8-bit RGBA non-interlaced PNG."""
    header, compressed = None, []
    for kind, body in _chunks(data):
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            compressed.append(body)
    if header is None:
        raise ValueError("PNG without IHDR")
    width, height, depth, color_type, _, _, interlace = header
    if (depth, color_type, interlace) != (8, 6, 0):
        raise ValueError("only 8-bit RGBA non-interlaced PNGs are supported")
    raw = zlib.decompress(b"".join(compressed))
    stride = width * 4
    pixels = bytearray(height * stride)
    previous = bytearray(stride)
    pos = 0
    for y in range(height):
        kind = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if kind == 1:
            for x in range(4, stride):
                line[x] = (line[x] + line[x - 4]) & 255
        elif kind == 2:
            for x in range(stride):
                line[x] = (line[x] + previous[x]) & 255
        elif kind == 3:
            for x in range(stride):
                left = line[x - 4] if x >= 4 else 0
                line[x] = (line[x] + ((left + previous[x]) >> 1)) & 255
        elif kind == 4:
            for x in range(stride):
                a = line[x - 4] if x >= 4 else 0
                b = previous[x]
                c = previous[x - 4] if x >= 4 else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif kind != 0:
            raise ValueError(f"unknown PNG filter {kind}")
        pixels[y * stride:(y + 1) * stride] = line
        previous = line
    return width, height, pixels


def _encode(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))
    stride = width * 4
    rows = b"".join(b"\x00" + bytes(pixels[y * stride:(y + 1) * stride])
                    for y in range(height))
    return (_SIGNATURE
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9))
            + chunk(b"IEND", b""))


def _luminance(rgb) -> float:
    """WCAG relative luminance, as ``App._luminance`` in ui/js/app.js."""
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def tint(data: bytes, color: str) -> bytes:
    """The template PNG ``data`` with its blue replaced by ``color`` (#rrggbb)."""
    target = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    glyph = _DARK_GLYPH if _luminance(target) > 0.4 else _LIGHT_GLYPH
    width, height, pixels = _decode(data)
    base_r, _, base_b = _TEMPLATE_BLUE
    memo: dict[bytes, bytes] = {}   # an icon has few distinct colors
    for pos in range(0, len(pixels), 4):
        rgb = bytes(pixels[pos:pos + 3])
        out = memo.get(rgb)
        if out is None:
            r, _, b = rgb
            blue = max(0.0, (b - r) / (base_b - base_r))
            white = min(1.0, max(0.0, (r - base_r * blue) / 255))
            out = bytes(min(255, max(0, round(white * g + blue * c)))
                        for g, c in zip(glyph, target))
            memo[rgb] = out
        pixels[pos:pos + 3] = out
    return _encode(width, height, pixels)


@lru_cache(maxsize=16)
def _tinted_file(path: Path, mtime_ns: int, color: str) -> bytes:
    # mtime in the key: an update that ships new templates is not answered
    # from the cache. Bounded because the color only comes from Settings.
    return tint(path.read_bytes(), color)


def icon_bytes(path: Path, color: str) -> bytes:
    """The icon at ``path`` in ``color``, or as it is on disk when ``color``
    is empty or the file is not a template this module can read."""
    if color:
        try:
            return _tinted_file(path, path.stat().st_mtime_ns, color.lower())
        except (ValueError, zlib.error, struct.error):
            pass
    return path.read_bytes()
