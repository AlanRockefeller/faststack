"""Shrink photos for upload, keeping EXIF (date, GPS, orientation) and ICC."""

from __future__ import annotations

import io
import logging
from pathlib import Path

from PIL import Image, ImageOps

log = logging.getLogger(__name__)

VISION_LONG_EDGE = 1024  # MycoMap Vision: "a long side of 640-1024 px is plenty"
INAT_LONG_EDGE = 2048  # iNaturalist stores at most 2048 px
JPEG_QUALITY = 85


def prepare_jpeg(path: Path, long_edge: int, quality: int = JPEG_QUALITY) -> bytes:
    """Return JPEG bytes no larger than ``long_edge`` on the longest side.

    A file already within the limit is returned untouched (no re-encode). The
    EXIF block is carried over verbatim so Vision can read DateTimeOriginal
    and iNaturalist the GPS fix; the orientation tag stays valid because the
    pixels are not rotated here.
    """
    with Image.open(path) as img:
        width, height = img.size
        if max(width, height) <= long_edge and _is_jpeg(img):
            return path.read_bytes()
        exif = img.info.get("exif")
        icc = img.info.get("icc_profile")
        # Let libjpeg decode at a reduced DCT scale: far faster than a full
        # decode followed by a resize for 24-50 MP sources.
        scale = long_edge / max(width, height)
        try:
            img.draft("RGB", (int(width * scale), int(height * scale)))
        except Exception:
            pass
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
        kwargs = {"quality": quality, "optimize": True}
        if icc:
            kwargs["icc_profile"] = icc
        if exif:
            # A JPEG segment holds at most 64 KB. EXIF taken from another
            # container (TIFF, HEIC) can be larger; the photo still has to go
            # up, and the observation carries its own date and place.
            buf = io.BytesIO()
            try:
                img.save(buf, format="JPEG", exif=exif, **kwargs)
                return buf.getvalue()
            except ValueError as exc:
                log.warning("Sending %s without EXIF: %s", path.name, exc)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", **kwargs)
        return buf.getvalue()



def prepare_jpeg_pixels_only(
    path: Path, long_edge: int, quality: int = JPEG_QUALITY
) -> bytes:
    """Like ``prepare_jpeg``, for a service that must not learn the location.

    Always encoded anew from the pixels alone, turned upright, with nothing but
    the colour profile kept: GPS can be in EXIF, XMP or a maker note, and a
    file within the size limit has them too.
    """
    with Image.open(path) as img:
        scale = min(1.0, long_edge / max(img.size))
        icc = img.info.get("icc_profile") if img.mode in ("RGB", "L") else None
        try:
            img.draft("RGB", (int(img.width * scale), int(img.height * scale)))
        except Exception:
            pass
        upright = ImageOps.exif_transpose(img)
        if upright.mode not in ("RGB", "L"):
            upright = upright.convert("RGB")
        upright.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
        clean = Image.frombytes(upright.mode, upright.size, upright.tobytes())
    kwargs = {"icc_profile": icc} if icc else {}
    buf = io.BytesIO()
    clean.save(buf, format="JPEG", quality=quality, optimize=True, **kwargs)
    return buf.getvalue()


def _is_jpeg(img: Image.Image) -> bool:
    return (img.format or "").upper() in ("JPEG", "MPO")
