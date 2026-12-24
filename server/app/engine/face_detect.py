"""The faces in a picture, as rectangles for the masking to paint over.

YuNet (OpenCV Zoo, MIT) driven through ``cv2.FaceDetectorYN``, which comes with
OpenCV itself: about ten lines, against the hundred a decoder for the bare ONNX
would take — and a bug in one of those is a face that reaches the model, which
is the one failure a privacy feature cannot have. The model ships with the app
(``config.FACE_MODEL``, 230 KB) instead of being downloaded like the PII ones:
a masked chat has to cover a face with no network at all.

``cv2`` is optional, like every other capability the app can do without
(``engine/libraries.py``, Settings -> Diagnostics). Installed without it,
``find`` answers ``None``, and that means "cannot tell", NEVER "no faces": the
caller withholds the picture, the same rule as one that cannot be read. That
is why the answer is not an empty list.
"""
from __future__ import annotations

import io
import threading

from app import config

try:                                    # the package is optional
    from PIL import Image
except ImportError:                     # pragma: no cover - a broken install
    Image = None

#: The picture is reduced to this side before it is looked at, and the boxes
#: scaled back. YuNet takes a dynamic input size, so a 12 MP photograph would
#: be seconds of CPU for faces that are already big.
DETECT_SIDE = 1024
#: How sure the detector must be. The wrapper's own default is 0.9, which is a
#: detector for recognition: here a face wrongly covered costs nothing and a
#: face missed costs everything, so the bar sits lower.
SCORE = 0.6
#: How much bigger than the face the box is painted. Hair, ears and the jaw
#: line identify as much as the face itself does.
PAD = 0.15

#: The detector, created once: loading the model is tens of milliseconds and
#: it holds no per-picture state except the input size.
_detector = None
_unavailable = False
# ``cv2.FaceDetectorYN`` keeps the input size between calls, so two threads
# (two pictures at a time in mask_call) must not use it together.
_lock = threading.Lock()


def _build():
    """The detector, or None when this server cannot have one."""
    global _detector, _unavailable
    if _detector is not None or _unavailable:
        return _detector
    try:
        import cv2                              # noqa: PLC0415 - optional
        if not config.FACE_MODEL.is_file():
            raise FileNotFoundError(config.FACE_MODEL)
        # OpenCV 5 loads YuNet on its new graph engine and warns, once per
        # process, that the target it was asked for is not supported there.
        # Nothing is wrong with the detection; the warning would only be noise
        # in the journal on every start. Errors still print.
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        _detector = cv2.FaceDetectorYN.create(
            str(config.FACE_MODEL), "", (DETECT_SIDE, DETECT_SIDE), SCORE, 0.3, 5000)
    except Exception:                           # noqa: BLE001
        # No OpenCV, no model, a model this build of OpenCV cannot read: all
        # the same to the caller, which must then withhold the picture. Logged
        # once, not per picture.
        _unavailable = True
    return _detector


def available() -> bool:
    """Whether this server can look for a face at all."""
    return _build() is not None


def find(raw: bytes) -> list[tuple[int, int, int, int]] | None:
    """The faces in ``raw``, as ``(left, top, width, height)`` in ITS pixels,
    top to bottom. ``None`` when this server cannot look for them."""
    detector = _build()
    if detector is None or Image is None:
        return None
    try:
        import cv2
        import numpy as np
        # The same decode as the painting (_render): no EXIF rotation, so the
        # boxes and the pixels they cover are in the same space.
        image = Image.open(io.BytesIO(raw))
        image.load()
        if image.mode != "RGB":
            image = image.convert("RGB")
        width, height = image.size
        scale = min(1.0, DETECT_SIDE / max(width, height))
        if scale < 1.0:
            image = image.resize((max(1, round(width * scale)),
                                  max(1, round(height * scale))), Image.Resampling.BILINEAR)
        # RGB -> BGR. cvtColor, not a reversed view: OpenCV wants a contiguous
        # array, and a negative stride is the kind of thing that works until it
        # does not.
        pixels = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
        with _lock:
            detector.setInputSize((image.width, image.height))
            _found, faces = detector.detect(pixels)
    except Exception:                           # noqa: BLE001 - a broken file
        return None
    boxes = []
    for face in faces if faces is not None else ():
        left, top, box_w, box_h = (float(v) / scale for v in face[:4])
        pad_x, pad_y = box_w * PAD, box_h * PAD
        x0 = max(0, round(left - pad_x))
        y0 = max(0, round(top - pad_y))
        x1 = min(width, round(left + box_w + pad_x))
        y1 = min(height, round(top + box_h + pad_y))
        if x1 > x0 and y1 > y0:
            boxes.append((x0, y0, x1 - x0, y1 - y0))
    # Deterministic, and the order a reader would use: it costs nothing and
    # keeps a test from depending on the detector's own ordering.
    return sorted(boxes, key=lambda box: (box[1], box[0]))
