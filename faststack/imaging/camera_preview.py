"""Read the preview a camera stores in its JPG, without reading the photo.

OM System and Olympus cameras put a 1600x1200 JPG behind the photo and note its
place in the EXIF maker note. A grid thumbnail made from it needs about a tenth
of the data, which matters on a network drive.
"""

import io
import logging
import os
import struct
from pathlib import Path
from typing import NamedTuple, Optional, Tuple

from PIL import Image

log = logging.getLogger(__name__)

# Holds the EXIF of a camera JPG, which is one segment of at most 64 KB.
_HEAD_BYTES = 128 * 1024
_MAX_PREVIEW_BYTES = 4 * 1024 * 1024

_EXIF_IFD = 0x8769
_MAKER_NOTE = 0x927C
_CAMERA_SETTINGS = 0x2020
_PREVIEW_START = 0x0101
_PREVIEW_LENGTH = 0x0102
# Maker note signature -> where its byte order mark is
_SIGNATURES = {b"OM SYSTEM\x00": 12, b"OLYMPUS\x00": 8}


class CameraPreview(NamedTuple):
    jpeg: bytes
    orientation: int  # EXIF orientation of the photo; the preview shares it


def _ifd_values(data: bytes, offset: int, order: str) -> dict:
    """tag -> value field of one IFD (only meaningful for a single LONG)."""
    (count,) = struct.unpack_from(order + "H", data, offset)
    values = {}
    for i in range(count):
        tag, _type, _count, value = struct.unpack_from(
            order + "HHII", data, offset + 2 + 12 * i
        )
        values[tag] = value
    return values


def _preview_place(maker_note: bytes) -> Optional[Tuple[int, int]]:
    """(start, length) of the preview; start counts from the maker note."""
    for signature, mark in _SIGNATURES.items():
        if maker_note.startswith(signature):
            break
    else:
        return None
    order = {b"II": "<", b"MM": ">"}.get(maker_note[mark : mark + 2])
    if order is None:
        return None
    settings = _ifd_values(maker_note, mark + 4, order).get(_CAMERA_SETTINGS)
    if settings is None:
        return None
    values = _ifd_values(maker_note, settings, order)
    start, length = values.get(_PREVIEW_START), values.get(_PREVIEW_LENGTH)
    if not start or not length or length > _MAX_PREVIEW_BYTES:
        return None
    return start, length


def read_camera_preview(path: Path, min_size: int) -> Optional[CameraPreview]:
    """The camera's preview of *path*, or None when it cannot stand in.

    An edited copy keeps the maker note but not the preview, so what is found
    there has to be a whole JPG of the photo's shape.
    """
    try:
        with open(path, "rb") as f:
            if hasattr(os, "posix_fadvise"):
                # Or the system reads ahead into the photo.
                os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_RANDOM)
            head = f.read(_HEAD_BYTES)
            with Image.open(io.BytesIO(head)) as photo:
                width, height = photo.size
                exif = photo.getexif()
            maker_note = exif.get_ifd(_EXIF_IFD).get(_MAKER_NOTE)
            if not isinstance(maker_note, bytes):
                return None
            place = _preview_place(maker_note)
            note_at = head.find(maker_note)
            if place is None or note_at < 0:
                return None
            f.seek(note_at + place[0])
            jpeg = f.read(place[1])
        if (
            len(jpeg) != place[1]
            or not jpeg.startswith(b"\xff\xd8\xff")
            or not jpeg.rstrip(b"\x00").endswith(b"\xff\xd9")
        ):
            return None
        with Image.open(io.BytesIO(jpeg)) as preview:
            preview_width, preview_height = preview.size
        if max(preview_width, preview_height) < min_size:
            return None
        if abs(preview_width * height - preview_height * width) > 0.02 * (
            preview_height * width
        ):
            return None
        return CameraPreview(jpeg, exif.get(274, 1))
    except (
        OSError,
        ValueError,
        struct.error,
        SyntaxError,
        Image.DecompressionBombError,
    ) as e:
        log.debug("No camera preview in %s: %s", path, e)
        return None
