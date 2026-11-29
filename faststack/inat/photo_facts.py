"""Read the capture time and GPS fix grouping needs from a photo's EXIF."""

from __future__ import annotations

import logging
import os
import re
import struct
from datetime import datetime
from pathlib import Path
from typing import Optional

from PIL import ExifTags, Image

from faststack.imaging.metadata import (
    _GPS_IFD_TAG,
    _gps_coordinates_from_info,
    clean_exif_value,
)
from faststack.inat.grouping import PhotoRecord
from faststack.io.focus_order import _ifd_entries
from faststack.io.indexer import RAW_EXTENSIONS as _RAW_EXTENSIONS

log = logging.getLogger(__name__)

_DATETIME_ORIGINAL = 0x9003
_DATETIME = 0x0132
_MAKE = 0x010F
_MODEL = 0x0110
_BODY_SERIAL = 0xA431
# Standard TIFF ('*'), Olympus ORF ('RO', 'RS') and Panasonic RW2 ('U').
_TIFF_MAGICS = {b"*\0", b"\0*", b"RO", b"OR", b"RS", b"SR", b"U\0"}
_RAW_READ_BYTES = 1024 * 1024  # the camera writes its EXIF near the start
_SOURCE_EXTENSIONS = _RAW_EXTENSIONS | {".jpg", ".jpeg", ".jpe", ".tif", ".tiff"}
_MAX_SIBLINGS = 8
# "-backup", "-backup2", "-working": copies FastStack keeps beside a photo.
_DERIVED_SUFFIX_RE = re.compile(r"-(?:backup\d*|working)$", re.IGNORECASE)
_EXIF_DT_RE = re.compile(r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})")


def parse_exif_datetime(value: object) -> Optional[datetime]:
    """Parse ``YYYY:MM:DD HH:MM:SS`` (and close variants); ``None`` if unusable."""
    if value is None:
        return None
    text = clean_exif_value(value) if not isinstance(value, str) else value
    match = _EXIF_DT_RE.search(text or "")
    if not match:
        return None
    y, mo, d, h, mi, s = (int(x) for x in match.groups())
    try:
        dt = datetime(y, mo, d, h, mi, s)
    except ValueError:
        return None
    if dt.year <= 1970:
        return None
    return dt


def camera_identity(exif, sub: dict) -> str:
    """"Make Model #serial" from EXIF, as far as the camera wrote it."""
    parts = []
    for raw in (exif.get(_MAKE), exif.get(_MODEL)):
        text = clean_exif_value(raw) if raw is not None else ""
        text = " ".join(str(text or "").replace("\x00", " ").split())
        if text and text not in parts:
            parts.append(text)
    name = " ".join(parts)
    serial = sub.get(_BODY_SERIAL)
    serial = " ".join(str(clean_exif_value(serial) or "").split()) if serial else ""
    return f"{name} #{serial}" if name and serial else name


def _exif_facts(
    path: Path,
) -> tuple[Optional[datetime], Optional[tuple[float, float]], str]:
    """(capture time, GPS fix, camera) from a JPEG's or TIFF's EXIF."""
    taken: Optional[datetime] = None
    coords: Optional[tuple[float, float]] = None
    camera = ""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if exif:
                sub = {}
                try:
                    sub = dict(exif.get_ifd(ExifTags.IFD.Exif) or {})
                except Exception:
                    sub = {}
                raw_dt = sub.get(_DATETIME_ORIGINAL) or exif.get(_DATETIME)
                taken = parse_exif_datetime(raw_dt)
                try:
                    camera = camera_identity(exif, sub)
                except Exception:
                    camera = ""
                gps_ifd = {}
                try:
                    gps_ifd = dict(exif.get_ifd(_GPS_IFD_TAG) or {})
                except Exception:
                    gps_ifd = {}
                if not gps_ifd:
                    raw = dict(exif).get(_GPS_IFD_TAG)
                    gps_ifd = raw if isinstance(raw, dict) else {}
                coords = _gps_coordinates_from_info(gps_ifd) if gps_ifd else None
    except Exception as exc:
        log.debug("EXIF read failed for %s: %s", path, exc)
    if coords is not None and (coords[0] == 0.0 and coords[1] == 0.0):
        # Null Island means "no fix" on many cameras.
        coords = None
    return taken, coords, camera


def _raw_facts(path: Path) -> tuple[Optional[datetime], str]:
    """(capture time, "Make Model") from a TIFF-based RAW (ORF, NEF, DNG...)."""
    try:
        with path.open("rb") as f:
            data = f.read(_RAW_READ_BYTES)
    except OSError:
        return None, ""
    if len(data) < 8 or data[:2] not in (b"II", b"MM") or data[2:4] not in _TIFF_MAGICS:
        return None, ""
    order = data[:2].decode("ascii")
    endian = "<" if order == "II" else ">"

    def ascii_value(field_type: int, count: int, value: bytes) -> str:
        if field_type != 2 or count < 1:
            return ""
        if count <= 4:
            raw = value[:count]
        else:
            at = struct.unpack_from(f"{endian}I", value)[0]
            raw = data[at : at + count]
        return raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()

    try:
        ifd0 = _ifd_entries(data, struct.unpack_from(f"{endian}I", data, 4)[0], order)
        names = {}
        taken = None
        exif_at = None
        for tag, field_type, count, value in ifd0:
            if tag in (_MAKE, _MODEL):
                names[tag] = ascii_value(field_type, count, value)
            elif tag == _DATETIME:
                taken = taken or parse_exif_datetime(ascii_value(field_type, count, value))
            elif tag == 0x8769 and count == 1:
                exif_at = struct.unpack_from(f"{endian}I", value)[0]
        if exif_at is not None:
            for tag, field_type, count, value in _ifd_entries(data, exif_at, order):
                if tag == _DATETIME_ORIGINAL:
                    original = parse_exif_datetime(ascii_value(field_type, count, value))
                    taken = original or taken
                elif tag == _BODY_SERIAL:
                    names[tag] = ascii_value(field_type, count, value)
    except struct.error:
        return None, ""
    camera = []
    for text in (names.get(_MAKE, ""), names.get(_MODEL, "")):
        text = " ".join(text.split())
        if text and text not in camera:
            camera.append(text)
    name = " ".join(camera)
    serial = " ".join(names.get(_BODY_SERIAL, "").split())
    # The same "Make Model #serial" camera_identity() gives for its JPGs.
    return taken, (f"{name} #{serial}" if name and serial else name)


def _base_name(stem: str) -> str:
    """The name a photo was saved under, without FastStack's own suffixes."""
    return _DERIVED_SUFFIX_RE.sub("", stem)


def _sibling_sources(path: Path) -> list[Path]:
    """Files beside ``path`` from the same camera frame, best first.

    An editor that drops EXIF (PhotoCraft does) leaves the name: the RAW,
    the developed TIFF or the original ``PB237900 stacked.JPG`` of
    ``PB237900 stacked-openfocus.jpg`` still have the capture time.
    """
    base = _base_name(path.stem)
    frame = base.split(" ", 1)[0]
    # A frame number, not a bare word like "IMG" or "stacked".
    if len(frame) < 4 or not any(ch.isdigit() for ch in frame):
        frame = ""
    ranked = []
    try:
        entries = list(os.scandir(path.parent))
    except OSError:
        return []
    for entry in entries:
        if entry.name == path.name or not entry.is_file():
            continue
        p = Path(entry.path)
        ext = p.suffix.lower()
        if ext not in _SOURCE_EXTENSIONS:
            continue
        other = _base_name(p.stem)
        if other == base:
            rank = 0
        elif frame and (other == frame or other.split(" ", 1)[0] == frame):
            rank = 1
        else:
            continue
        # The camera's own files first: they were never re-saved.
        kind = 0 if ext in _RAW_EXTENSIONS else (1 if p.stem == other else 2)
        ranked.append((rank, kind, p.name, p))
    ranked.sort()
    return [p for *_, p in ranked[:_MAX_SIBLINGS]]


def _facts_from_siblings(
    path: Path,
) -> tuple[Optional[datetime], Optional[tuple[float, float]], str]:
    for source in _sibling_sources(path):
        if source.suffix.lower() in _RAW_EXTENSIONS:
            taken, camera = _raw_facts(source)
            coords = None
        else:
            taken, coords, camera = _exif_facts(source)
        if taken is not None:
            log.debug("Capture time of %s taken from %s", path.name, source.name)
            return taken, coords, camera
    return None, None, ""


def read_photo_facts(path: Path, order: int) -> PhotoRecord:
    """Build a :class:`PhotoRecord` for ``path``; missing EXIF leaves fields None.

    A photo whose EXIF was stripped by an editor gets the capture time (and
    GPS and camera, when those are gone too) of another file of the same
    camera frame beside it: its RAW, developed TIFF or the JPG it was made
    from. Failing that, the file's modification time, so a batch of
    EXIF-less files still groups sensibly.
    """
    taken, coords, camera = _exif_facts(path)
    if taken is None:
        taken, sibling_coords, sibling_camera = _facts_from_siblings(path)
        if taken is not None:
            coords = coords or sibling_coords
            camera = camera or sibling_camera

    from_exif = taken is not None
    if taken is None:
        try:
            taken = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            taken = None

    return PhotoRecord(
        path=path,
        order=order,
        taken=taken,
        lat=coords[0] if coords else None,
        lon=coords[1] if coords else None,
        taken_from_exif=from_exif,
        camera=camera,
    )
