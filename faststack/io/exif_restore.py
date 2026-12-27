"""Put back the EXIF an image editor dropped.

PhotoCraft saves its JPGs with no EXIF at all: no capture time, no GPS, no
camera. Other files of the same camera frame beside it still have them (the
RAW, the developed ``-working.tif``, the JPG it was made from), and the photo
handed to the editor had them when it was handed over. This module finds
such a source and writes its EXIF into the stripped JPG, losslessly: only the
EXIF segment of the file changes, never the image data.
"""

from __future__ import annotations

import io
import logging
import math
import os
import re
import shutil
import time
import warnings
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from PIL import Image, TiffImagePlugin, TiffTags

from faststack.io.indexer import RAW_EXTENSIONS

log = logging.getLogger(__name__)

TAG_EXIF_IFD = 0x8769
TAG_GPS_IFD = 0x8825
TAG_INTEROP_IFD = 0xA005
TAG_MAKE = 0x010F
TAG_MODEL = 0x0110
TAG_ORIENTATION = 0x0112
TAG_DATETIME = 0x0132
TAG_DATETIME_ORIGINAL = 0x9003
TAG_MAKER_NOTE = 0x927C
TAG_PIXEL_X = 0xA002
TAG_PIXEL_Y = 0xA003

# Descriptive IFD0 tags worth carrying over. Structural ones (sizes, strips,
# compression) describe the source file, not the JPG, and stay behind.
_IFD0_KEEP = (
    TAG_MAKE,
    TAG_MODEL,
    0x0131,  # Software (the camera's firmware)
    0x013B,  # Artist
    0x8298,  # Copyright
)
_EXIF_DROP = {TAG_MAKER_NOTE, TAG_INTEROP_IFD, TAG_PIXEL_X, TAG_PIXEL_Y}

# Standard TIFF ('*'), Olympus ORF ('RO', 'RS') and Panasonic RW2 ('U').
_RAW_TIFF_MAGICS = {b"*\0", b"\0*", b"RO", b"OR", b"RS", b"SR", b"U\0"}
_RAW_READ_BYTES = 1024 * 1024  # cameras write their EXIF near the start
_JPEG_EXTENSIONS = {".jpg", ".jpeg", ".jpe"}
SOURCE_EXTENSIONS = RAW_EXTENSIONS | _JPEG_EXTENSIONS | {".tif", ".tiff"}
_MAX_SIBLINGS = 8
# "-backup", "-backup2", "-backup-1", "-working", "-linear": copies FastStack
# keeps.
_DERIVED_SUFFIX_RE = re.compile(
    r"-(?:backup(?:-?\d+)?|working|linear)$", re.IGNORECASE
)
# Dates at the start of a name (2024-08-12, 20240812, 12.08.2024, Ecuador2024).
# Many photos share one.
_DATE_RE = re.compile(
    r"(?:19|20)\d\d([-_.]?)(?!00|1[3-9]|[2-9])\d\d\1(?!00|3[2-9]|[4-9])\d\d"
    r"|\d\d?[-_.]\d\d?[-_.](?:19|20)?\d\d"
    r"|(?<=[A-Za-z]{5})(?:19|20)\d\d$"
)
_MAX_APP1_PAYLOAD = 65533  # a JPEG segment's length field counts itself


# ---------------------------------------------------------------------------
# Reading


def load_exif(path: Path) -> Optional[Image.Exif]:
    """The EXIF of a JPEG, TIFF or TIFF-based RAW (ORF, NEF, DNG...)."""
    path = Path(path)
    try:
        if path.suffix.lower() in RAW_EXTENSIONS:
            with path.open("rb") as f:
                data = f.read(_RAW_READ_BYTES)
            if len(data) < 8 or data[:2] not in (b"II", b"MM"):
                return None
            if data[2:4] not in _RAW_TIFF_MAGICS:
                return None  # CR3 and other non-TIFF raws
            # An ORF is a TIFF with its own magic number: give Pillow the
            # standard one so it reads the IFDs.
            magic = b"*\0" if data[:2] == b"II" else b"\0*"
            exif = Image.Exif()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # "Truncated File Read"
                exif.load(b"Exif\x00\x00" + data[:2] + magic + data[4:])
                exif.get_ifd(TAG_EXIF_IFD)
                exif.get_ifd(TAG_GPS_IFD)
            return exif
        with Image.open(path) as img:
            exif = img.getexif()
            # Read the sub-IFDs while the file is open.
            exif.get_ifd(TAG_EXIF_IFD)
            exif.get_ifd(TAG_GPS_IFD)
            return exif
    except Exception as exc:  # noqa: BLE001 - unreadable just means "none"
        log.debug("EXIF read failed for %s: %s", path, exc)
        return None


def exif_ifd(exif: Optional[Image.Exif], tag: int) -> dict:
    if exif is None:
        return {}
    try:
        return dict(exif.get_ifd(tag) or {})
    except Exception:  # noqa: BLE001
        return {}


def has_original_time(exif: Optional[Image.Exif]) -> bool:
    """True when the EXIF says when the photo was taken (DateTimeOriginal)."""
    value = exif_ifd(exif, TAG_EXIF_IFD).get(TAG_DATETIME_ORIGINAL)
    return isinstance(value, str) and bool(value.strip("\x00 "))


# ---------------------------------------------------------------------------
# Other files of the same camera frame


def base_name(stem: str) -> str:
    """The name a photo was saved under, without FastStack's own suffixes."""
    return _DERIVED_SUFFIX_RE.sub("", stem)


def frame_of(path: Path) -> str:
    """The camera's frame number at the start of the name ("PB237900" for
    "PB237900 stacked-openfocus.jpg"), or the whole base name when it does
    not start with one (a bare word like "IMG" or "sunset" is no frame).

    Two photos taken for one frame swap capture times and GPS, so a first word
    that is a date or a bare number does not count: "2024-08-12 14.33.05" is
    one photo of many that day."""
    base = base_name(Path(path).stem)
    word = base.split(" ", 1)[0]
    number = _DATE_RE.sub("", word)
    if re.search(r"[A-Za-z]", word) and len(re.findall(r"\d", number)) >= 3:
        return word
    return base


def sibling_sources(path: Path) -> list[Path]:
    """Files beside ``path`` from the same camera frame, best first: the same
    base name before the same frame number, and the camera's own RAW before
    the JPGs and TIFFs made from it."""
    path = Path(path)
    base = base_name(path.stem)
    frame = frame_of(path)
    try:
        entries = list(os.scandir(path.parent))
    except OSError:
        return []
    ranked = []
    for entry in entries:
        if entry.name == path.name:
            continue
        p = Path(entry.path)
        ext = p.suffix.lower()
        if ext not in SOURCE_EXTENSIONS or ".__faststack_tmp__" in p.name:
            continue
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        other = base_name(p.stem)
        if other == base:
            rank = 0
        elif frame != base and frame_of(p) == frame:
            rank = 1
        else:
            continue
        kind = 0 if ext in RAW_EXTENSIONS else (1 if p.stem == other else 2)
        ranked.append((rank, kind, p.name, p))
    ranked.sort()
    return [p for *_, p in ranked[:_MAX_SIBLINGS]]


# ---------------------------------------------------------------------------
# What is carried over


@dataclass(frozen=True)
class DonorTags:
    """The tags taken from a source, each with its TIFF type, ready to be
    written into a JPG: {tag: (type, value)} per IFD."""

    ifd0: dict
    exif: dict
    gps: dict
    source: str  # file name, for the status line


def _clean(value: Any) -> Any:
    """``value`` if it is worth writing, else None (empty strings, NaN)."""
    if isinstance(value, str):
        return value if value.strip("\x00 ") else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, TiffImagePlugin.IFDRational):
        try:
            return value if math.isfinite(float(value)) else None
        except ZeroDivisionError:
            return None
    if isinstance(value, tuple):
        return value if all(_clean(v) is not None for v in value) else None
    return value


def _typed_ifds(path: Path) -> Optional[tuple[dict, dict, dict]]:
    """IFD0, EXIF and GPS IFDs of a file as {tag: (type, value)}.

    Read with Pillow's TIFF directory reader rather than Image.getexif(),
    which keeps the values but not their types: written back, a negative
    exposure compensation would come out as a huge unsigned number.
    """
    path = Path(path)
    ext = path.suffix.lower()
    try:
        with path.open("rb") as f:
            if ext in _JPEG_EXTENSIONS:
                with Image.open(f) as img:
                    blob = img.info.get("exif") or b""
                if blob.startswith(b"Exif\x00\x00"):
                    blob = blob[6:]
                if len(blob) < 8:
                    return None
                fp: Any = io.BytesIO(blob)
                head = blob[:8]
            else:
                head = f.read(8)
                fp = f
            if len(head) < 8 or head[:2] not in (b"II", b"MM"):
                return None
            if head[2:4] not in _RAW_TIFF_MAGICS:
                return None
            # An ORF is a TIFF with its own magic number.
            head = head[:2] + (b"*\0" if head[:2] == b"II" else b"\0*") + head[4:]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # "Truncated File Read"
                ifd0 = TiffImagePlugin.ImageFileDirectory_v2(head)
                fp.seek(ifd0.next)
                ifd0.load(fp)
                subs = []
                for pointer in (TAG_EXIF_IFD, TAG_GPS_IFD):
                    sub = TiffImagePlugin.ImageFileDirectory_v2(head, group=pointer)
                    offset = ifd0.get(pointer)
                    if isinstance(offset, int) and offset > 0:
                        fp.seek(offset)
                        sub.load(fp)
                    subs.append(sub)
    except Exception as exc:  # noqa: BLE001 - unreadable just means "none"
        log.debug("EXIF read failed for %s: %s", path, exc)
        return None

    def typed(ifd) -> dict:
        return {tag: (ifd.tagtype.get(tag), value) for tag, value in ifd.items()}

    return typed(ifd0), typed(subs[0]), typed(subs[1])


def donor_tags(path: Path) -> Optional[DonorTags]:
    """The carried-over tags of a file; None without a capture time."""
    ifds = _typed_ifds(path)
    if ifds is None:
        return None
    ifd0, sub, gps = ifds
    original = sub.get(TAG_DATETIME_ORIGINAL, (None, None))[1]
    if not (isinstance(original, str) and original.strip("\x00 ")):
        return None

    def keep(ifd: dict, wanted) -> dict:
        out = {}
        for tag, (typ, value) in ifd.items():
            if not wanted(tag) or typ is None or isinstance(value, dict):
                continue
            value = _clean(value)
            if value is not None:
                out[tag] = (typ, value)
        return out

    return DonorTags(
        ifd0=keep(ifd0, lambda t: t in _IFD0_KEEP),
        exif=keep(sub, lambda t: t not in _EXIF_DROP),
        gps=keep(gps, lambda t: True),
        source=Path(path).name,
    )


tags_from_file = donor_tags


def find_donor(path: Path) -> Optional[DonorTags]:
    """The tags of the best file of the same frame that has a capture time."""
    for source in sibling_sources(path):
        tags = donor_tags(source)
        if tags is not None:
            return tags
    return None


def _ifd_bytes(head: bytes, entries: dict, offset: int, group: Optional[int]) -> bytes:
    ifd = TiffImagePlugin.ImageFileDirectory_v2(head, group=group)
    for tag, (typ, value) in sorted(entries.items()):
        ifd.tagtype[tag] = typ  # set first: Pillow then keeps it
        ifd[tag] = value
    return ifd.tobytes(offset)


def build_payload(
    tags: DonorTags, orientation: int, size: tuple[int, int]
) -> Optional[bytes]:
    """The APP1 payload ("Exif\\0\\0" + TIFF) for a JPG of ``size``.

    Orientation is the JPG's own: its pixels are already turned the way the
    editor showed them, and the source's orientation would turn them again.
    """
    short, long_, ascii_ = TiffTags.SHORT, TiffTags.LONG, TiffTags.ASCII
    head = b"II*\x00" + (8).to_bytes(4, "little")

    def build(sub_tags: dict) -> bytes:
        ifd0 = dict(tags.ifd0)
        ifd0[TAG_ORIENTATION] = (short, orientation)
        ifd0[TAG_DATETIME] = (ascii_, datetime.now().strftime("%Y:%m:%d %H:%M:%S"))
        # Every JPEG has these; a source that is not a JPEG may lack them.
        ifd0.setdefault(0x0213, (short, 1))  # YCbCrPositioning: centred
        sub = dict(sub_tags)
        sub.setdefault(0x9000, (TiffTags.UNDEFINED, b"0231"))  # ExifVersion
        sub.setdefault(0x9101, (TiffTags.UNDEFINED, b"\x01\x02\x03\x00"))  # YCbCr
        sub[TAG_PIXEL_X] = (long_, size[0])
        sub[TAG_PIXEL_Y] = (long_, size[1])
        # The sub-IFDs go after IFD0, whose size does not depend on where
        # they are: lay it out once with placeholders, then for real.
        ifd0[TAG_EXIF_IFD] = (long_, 0)
        if tags.gps:
            ifd0[TAG_GPS_IFD] = (long_, 0)
        first = _ifd_bytes(head, ifd0, 8, None)
        exif_at = 8 + len(first)
        exif_blob = _ifd_bytes(head, sub, exif_at, TAG_EXIF_IFD)
        gps_blob = b""
        ifd0[TAG_EXIF_IFD] = (long_, exif_at)
        if tags.gps:
            gps_at = exif_at + len(exif_blob)
            gps_blob = _ifd_bytes(head, tags.gps, gps_at, TAG_GPS_IFD)
            ifd0[TAG_GPS_IFD] = (long_, gps_at)
        final = _ifd_bytes(head, ifd0, 8, None)
        if len(final) != len(first):
            raise ValueError("IFD0 changed size")
        return b"Exif\x00\x00" + head + final + exif_blob + gps_blob

    try:
        payload = build(tags.exif)
        if len(payload) > _MAX_APP1_PAYLOAD:
            # Large blobs (user comments, padding) first to go.
            small = {
                t: tv
                for t, tv in tags.exif.items()
                if not (isinstance(tv[1], bytes) and len(tv[1]) > 256)
            }
            payload = build(small)
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not build EXIF from %s: %s", tags.source, exc)
        return None
    if len(payload) > _MAX_APP1_PAYLOAD:
        return None
    return payload


# ---------------------------------------------------------------------------
# Writing


def _segments(data: bytes) -> tuple[list[tuple[int, int, int]], int]:
    """(start, end, marker) of each header segment, and where they end.

    Raises ValueError for anything that is not a well-formed JPEG header.
    """
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    segments = []
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            raise ValueError("bad marker")
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker in (0xDA, 0xD9):  # start of scan / end of image
            return segments, i
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            i += 2
            continue
        length = int.from_bytes(data[i + 2 : i + 4], "big")
        if length < 2 or i + 2 + length > n:
            raise ValueError("bad segment length")
        segments.append((i, i + 2 + length, marker))
        i += 2 + length
    raise ValueError("no image data")


def _is_exif_app1(data: bytes, start: int, end: int, marker: int) -> bool:
    return marker == 0xE1 and data[start + 4 : start + 10] == b"Exif\x00\x00"


def strip_exif(data: bytes) -> bytes:
    """The JPEG without its EXIF segments (XMP, ICC and the rest stay)."""
    segments, _ = _segments(data)
    out = bytearray(data[:2])
    pos = 2
    for start, end, marker in segments:
        out += data[pos:start]
        if not _is_exif_app1(data, start, end, marker):
            out += data[start:end]
        pos = end
    out += data[pos:]
    return bytes(out)


def splice_exif(data: bytes, payload: bytes) -> bytes:
    """The JPEG with ``payload`` as its only EXIF segment.

    It goes right after SOI, or after a leading JFIF APP0 segment.
    """
    if len(payload) > _MAX_APP1_PAYLOAD:
        raise ValueError("EXIF too large")
    stripped = strip_exif(data)
    segments, _ = _segments(stripped)
    at = 2
    if segments and segments[0][2] == 0xE0 and segments[0][0] == 2:
        at = segments[0][1]
    app1 = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    return stripped[:at] + app1 + stripped[at:]


def needs_exif(exif: Optional[Image.Exif]) -> bool:
    """A JPG whose EXIF was stripped: no capture time and no camera.

    One that still has either was written by something that keeps EXIF,
    and is left alone.
    """
    if has_original_time(exif):
        return False
    return exif is None or not _clean(exif.get(TAG_MAKE))


def _fingerprint(path: Path) -> Optional[tuple[int, int]]:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


def wait_until_written(
    path: Path, settle_s: float = 1.5, timeout_s: float = 60.0, poll_s: float = 0.25
) -> Optional[tuple[int, int]]:
    """The file's (size, mtime) once it has stopped changing; None if it
    vanished or kept changing past ``timeout_s``."""
    deadline = time.monotonic() + timeout_s
    last = _fingerprint(path)
    stable_since = time.monotonic()
    while time.monotonic() < deadline:
        time.sleep(poll_s)
        now = _fingerprint(path)
        if now is None:
            return None
        if now != last:
            last = now
            stable_since = time.monotonic()
        elif time.monotonic() - stable_since >= settle_s:
            return now
    return None


@dataclass(frozen=True)
class RestoreResult:
    path: Path
    source: str


def restore_exif(
    path: Path,
    snapshot: Optional[DonorTags] = None,
    prefer_snapshot: bool = False,
    settle_s: float = 1.5,
) -> Optional[RestoreResult]:
    """Write the EXIF of another file of the same frame into a stripped JPG.

    ``snapshot`` is the EXIF the photo had when it was handed to the editor:
    used first for the very file that was handed over (``prefer_snapshot``),
    and for any other only when no file beside it has a capture time.
    Returns None when nothing was written: the JPG has its EXIF, no source
    was found, or the file changed while this ran.
    """
    path = Path(path)
    if path.suffix.lower() not in _JPEG_EXTENSIONS:
        return None
    before = wait_until_written(path, settle_s=settle_s)
    if before is None:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    try:
        with Image.open(path) as img:
            if img.format != "JPEG":
                return None
            exif = img.getexif()
            exif.get_ifd(TAG_EXIF_IFD)
            if not needs_exif(exif):
                return None
            orientation = int(exif.get(TAG_ORIENTATION) or 1)
            if not 1 <= orientation <= 8:
                orientation = 1
            size = img.size
            img.load()  # a half-written file fails here
    except Exception as exc:  # noqa: BLE001
        log.debug("Not restoring EXIF of %s: %s", path, exc)
        return None

    tags = snapshot if prefer_snapshot else None
    tags = tags or find_donor(path) or snapshot
    if tags is None:
        return None
    payload = build_payload(tags, orientation, size)
    if payload is None:
        return None
    try:
        out = splice_exif(data, payload)
        # Nothing but the EXIF segment may differ.
        if strip_exif(out) != strip_exif(data):
            raise ValueError("splice changed the image data")
    except ValueError as exc:
        log.warning("Not restoring EXIF of %s: %s", path, exc)
        return None

    tmp = path.with_name(f"{path.stem}.__faststack_tmp__{path.suffix}")
    try:
        with open(tmp, "wb") as f:
            f.write(out)
            f.flush()
            os.fsync(f.fileno())
        try:
            shutil.copymode(path, tmp)
        except OSError:
            pass
        if _fingerprint(path) != before:
            raise OSError("the file changed while its EXIF was being restored")
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("Could not restore EXIF of %s: %s", path, exc)
        try:
            tmp.unlink()
        except OSError:
            pass
        return None
    log.info("Restored EXIF of %s from %s", path.name, tags.source)
    return RestoreResult(path=path, source=tags.source)


__all__ = [
    "DonorTags",
    "RestoreResult",
    "base_name",
    "build_payload",
    "donor_tags",
    "find_donor",
    "frame_of",
    "has_original_time",
    "load_exif",
    "needs_exif",
    "restore_exif",
    "sibling_sources",
    "splice_exif",
    "strip_exif",
    "tags_from_file",
    "wait_until_written",
]

