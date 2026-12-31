"""What the camera noted about the colour of a JPG it made.

Two things matter to white balance (faststack/imaging/color_chart.py):

* the camera and its picture mode, which decide the JPG's tone curve;
* the white balance the camera applied. On auto white balance it differs from
  photo to photo, so a correction measured on one photo fits another only
  after allowing for the difference.

The picture mode and the applied white balance are in the maker note, which is
read here for OM System and Olympus cameras. For others only the EXIF model
and "white balance: auto or manual" are known.
"""

import logging
import struct
from dataclasses import dataclass
from typing import Any, Dict, NamedTuple, Optional, Tuple

import numpy as np

log = logging.getLogger(__name__)

_EXIF_IFD = 0x8769
_MAKER_NOTE = 0x927C
_MODEL = 0x0110
_SOFTWARE = 0x0131
_WHITE_BALANCE = 0xA403  # EXIF: 0 auto, 1 manual

# Maker note signature -> where its byte order mark is
_SIGNATURES = {b"OM SYSTEM\x00": 12, b"OLYMPUS\x00": 8}
_CAMERA_SETTINGS = 0x2020
_IMAGE_PROCESSING = 0x2040
_PICTURE_MODE = 0x0520  # in the camera settings
_WB_LEVELS = 0x0100  # in the image processing part: red and blue, x 256
_COLOR_MATRIX = 0x0200  # 3 x 3, x 256

_PICTURE_MODES = {
    1: "Vivid",
    2: "Natural",
    3: "Muted",
    4: "Portrait",
    5: "i-Enhance",
    256: "Monotone",
    512: "Sepia",
}

_SHORT = 3


class _Entry(NamedTuple):
    kind: int
    count: int
    at: int  # where the value is, or where the offset to it is
    value: int  # the value field read as a LONG


@dataclass(frozen=True)
class CameraBalance:
    """The white balance a camera applied, on sensor light."""

    red: float
    blue: float  # both relative to green
    matrix: Tuple[float, ...]  # 3 x 3 row by row: balanced sensor light to sRGB


@dataclass(frozen=True)
class CameraNotes:
    model: str = ""
    picture_mode: str = ""
    balance: Optional[CameraBalance] = None
    auto_white_balance: Optional[bool] = None  # None: not noted
    # Made from the RAW by RawTherapee (W), so the camera's picture mode and
    # white balance do not apply.
    developed: bool = False

    @property
    def curve_key(self) -> str:
        """What JPGs with the same tone curve share; empty when unknown."""
        if not self.model:
            return ""
        return f"{self.model} / {self.picture_mode}" if self.picture_mode else self.model


def _entries(data: bytes, offset: int, order: str) -> Dict[int, _Entry]:
    (count,) = struct.unpack_from(order + "H", data, offset)
    found = {}
    for i in range(min(count, 512)):
        at = offset + 2 + 12 * i
        tag, kind, n, value = struct.unpack_from(order + "HHII", data, at)
        found[tag] = _Entry(kind, n, at + 8, value)
    return found


def _shorts(
    data: bytes, entry: Optional[_Entry], order: str, letter: str = "H"
) -> Tuple[int, ...]:
    """The 16-bit numbers of an entry; ``letter`` "h" reads them as signed."""
    if entry is None or entry.kind != _SHORT:
        return ()
    if not 0 < entry.count <= 64:
        return ()
    # Up to four bytes sit in the entry itself.
    at = entry.at if entry.count <= 2 else entry.value
    return struct.unpack_from(f"{order}{entry.count}{letter}", data, at)


def _read_maker_note(note: bytes) -> Tuple[str, Optional[CameraBalance]]:
    """(picture mode, applied white balance) of an OM / Olympus maker note."""
    for signature, mark in _SIGNATURES.items():
        if note.startswith(signature):
            break
    else:
        return "", None
    order = {b"II": "<", b"MM": ">"}.get(note[mark : mark + 2])
    if order is None:
        return "", None
    top = _entries(note, mark + 4, order)
    mode = ""
    balance = None
    # Offsets count from the start of the maker note.
    if _CAMERA_SETTINGS in top:
        settings = _entries(note, top[_CAMERA_SETTINGS].value, order)
        numbers = _shorts(note, settings.get(_PICTURE_MODE), order)
        if numbers:
            mode = _PICTURE_MODES.get(numbers[0], f"mode {numbers[0]}")
    if _IMAGE_PROCESSING in top:
        processing = _entries(note, top[_IMAGE_PROCESSING].value, order)
        levels = _shorts(note, processing.get(_WB_LEVELS), order)
        # Stored as unsigned, but meant as signed.
        matrix = _shorts(note, processing.get(_COLOR_MATRIX), order, "h")
        if len(levels) >= 2 and min(levels[:2]) > 0 and len(matrix) == 9:
            m = np.asarray(matrix, dtype=np.float64).reshape(3, 3) / 256.0
            if abs(np.linalg.det(m)) > 0.05:
                balance = CameraBalance(
                    levels[0] / 256.0, levels[1] / 256.0, tuple(float(v) for v in m.ravel())
                )
    return mode, balance


def read_camera_notes(exif: Any) -> CameraNotes:
    """The notes in a Pillow ``Exif`` object. Never raises."""
    if exif is None:
        return CameraNotes()
    try:
        model = str(exif.get(_MODEL) or "").strip("\x00 ")
        if str(exif.get(_SOFTWARE) or "").startswith("RawTherapee"):
            return CameraNotes(model, developed=True)
        details = exif.get_ifd(_EXIF_IFD)
        white_balance = details.get(_WHITE_BALANCE)
        auto = {0: True, 1: False}.get(white_balance)
        mode, balance = "", None
        note = details.get(_MAKER_NOTE)
        if isinstance(note, bytes):
            try:
                mode, balance = _read_maker_note(note)
            except (struct.error, ValueError, OverflowError) as e:
                log.debug("Unreadable maker note: %s", e)
        return CameraNotes(model, mode, balance, auto)
    except Exception as e:  # a damaged EXIF block must not stop a photo loading
        log.debug("Could not read the camera's notes: %s", e)
        return CameraNotes()


def neutral_under(
    neutral: Tuple[float, float, float],
    measured: Optional[CameraBalance],
    other: Optional[CameraBalance],
) -> Optional[Tuple[float, float, float]]:
    """The colour a neutral has in another JPG taken in the same light.

    ``neutral`` is its colour (scene light, linear sRGB) in the JPG it was
    measured on, which the camera balanced with ``measured``; the other JPG
    was balanced with ``other``. None when the camera did not note one of
    them.
    """
    if measured is None or other is None:
        return None
    if measured == other:
        return neutral
    before = np.asarray(measured.matrix).reshape(3, 3)
    after = np.asarray(other.matrix).reshape(3, 3)
    sensor = np.linalg.solve(before, np.asarray(neutral, dtype=np.float64))
    sensor *= np.array([other.red / measured.red, 1.0, other.blue / measured.blue])
    colour = after @ sensor
    if not np.all(np.isfinite(colour)) or colour.min() <= 0.0:
        return None
    return tuple(float(v) for v in colour / colour[1])
