"""Pick RawTherapee's bundled "Auto-Matched Curve" profile by the photo's ISO.

RawTherapee's command line develops with a neutral profile unless it is given
one, which looks flat and dark next to the camera's JPEG. Its bundled
Auto-Matched Curve profiles match the camera JPEG's tone curve and come in
three noise-handling strengths: ISO Low (capture sharpening, no noise
reduction), ISO Medium (no sharpening) and ISO High (noise reduction and the
LMMSE demosaic). FastStack picks one from the photo's ISO.
"""

import logging
import struct
from pathlib import Path
from typing import Callable, Optional, Sequence

from faststack.io.focus_order import _ifd_entries

log = logging.getLogger(__name__)

# The camera writes its EXIF block near the start of the raw.
_EXIF_READ_BYTES = 1024 * 1024
_TAG_EXIF_IFD = 0x8769
_TAG_ISO = 0x8827  # ISOSpeedRatings / PhotographicSensitivity
_TIFF_SHORT = 3
_TIFF_LONG = 4

# Standard TIFF ('*'), Olympus ORF ('RO', 'RS') and Panasonic RW2 ('U').
_TIFF_MAGICS = {b"*\0", b"\0*", b"RO", b"OR", b"RS", b"SR", b"U\0"}

DEFAULT_ISO_MEDIUM_FROM = 800
DEFAULT_ISO_HIGH_FROM = 3200

# Arguments that already choose a processing profile; FastStack then adds none.
_PROFILE_ARGS = {"-p", "-d", "-s", "-S"}

_PROFILE_NAME = "Auto-Matched Curve - ISO {band}.pp3"


def _iso_from_entries(
    entries: Sequence[tuple[int, int, int, bytes]], byte_order: str
) -> Optional[int]:
    endian = "<" if byte_order == "II" else ">"
    for tag, field_type, count, value in entries:
        if tag != _TAG_ISO or count < 1:
            continue
        # Only inline values: up to two SHORTs or one LONG fit in the entry.
        if field_type == _TIFF_SHORT and count <= 2:
            iso = struct.unpack_from(f"{endian}H", value)[0]
        elif field_type == _TIFF_LONG and count == 1:
            iso = struct.unpack_from(f"{endian}I", value)[0]
        else:
            continue
        if iso > 0:
            return int(iso)
    return None


def read_raw_iso(raw_path: Path) -> Optional[int]:
    """Read ISO from a TIFF-based raw's EXIF, or None if it cannot."""
    try:
        with Path(raw_path).open("rb") as raw_file:
            data = raw_file.read(_EXIF_READ_BYTES)
    except OSError:
        return None
    if len(data) < 8 or data[:2] not in (b"II", b"MM"):
        return None
    if data[2:4] not in _TIFF_MAGICS:
        return None
    byte_order = data[:2].decode("ascii")
    endian = "<" if byte_order == "II" else ">"
    ifd0 = struct.unpack_from(f"{endian}I", data, 4)[0]
    entries = _ifd_entries(data, ifd0, byte_order)
    iso = _iso_from_entries(entries, byte_order)
    if iso is not None:
        return iso
    for tag, _field_type, count, value in entries:
        if tag == _TAG_EXIF_IFD and count == 1:
            exif_ifd = struct.unpack_from(f"{endian}I", value)[0]
            return _iso_from_entries(
                _ifd_entries(data, exif_ifd, byte_order), byte_order
            )
    return None


def read_jpeg_iso(jpg_path: Path) -> Optional[int]:
    """Read ISO from a JPEG's EXIF with Pillow, or None if it cannot."""
    try:
        from PIL import Image

        with Image.open(jpg_path) as image:
            exif = image.getexif()
            iso = exif.get_ifd(_TAG_EXIF_IFD).get(_TAG_ISO) or exif.get(_TAG_ISO)
    except Exception:  # noqa: BLE001 - any unreadable file just means "unknown"
        return None
    if isinstance(iso, (list, tuple)):
        iso = iso[0] if iso else None
    try:
        iso = int(iso)
    except (TypeError, ValueError):
        return None
    return iso if iso > 0 else None


def read_iso(raw_path: Path, jpg_path: Optional[Path] = None) -> Optional[int]:
    """ISO of a photo: from the raw, else from its paired JPEG."""
    iso = read_raw_iso(raw_path)
    if iso is None and jpg_path is not None and Path(jpg_path).is_file():
        iso = read_jpeg_iso(jpg_path)
    return iso


def iso_band(
    iso: Optional[int],
    medium_from: int = DEFAULT_ISO_MEDIUM_FROM,
    high_from: int = DEFAULT_ISO_HIGH_FROM,
) -> str:
    """ "Low", "Medium" or "High". An unknown ISO counts as Low, which is
    RawTherapee's own default raw profile."""
    if iso is None:
        return "Low"
    if iso >= high_from:
        return "High"
    if iso >= medium_from:
        return "Medium"
    return "Low"


def find_profiles_dir(rt_exe: str) -> Optional[Path]:
    """Find RawTherapee's bundled profiles folder from its executable path."""
    exe = Path(rt_exe)
    roots = [exe]
    try:
        resolved = exe.resolve()
    except OSError:
        resolved = exe
    if resolved != exe:
        roots.append(resolved)
    for root in roots:
        bin_dir = root.parent
        candidates = (
            bin_dir / "profiles",  # Windows: next to rawtherapee-cli.exe
            bin_dir.parent / "share" / "rawtherapee" / "profiles",  # Linux
            bin_dir.parent / "Resources" / "profiles",  # macOS .app bundle
        )
        for candidate in candidates:
            if (candidate / _PROFILE_NAME.format(band="Low")).is_file():
                return candidate
    return None


def _config_int(get: Callable[[str, str], object], option: str, default: int) -> int:
    value = get("rawtherapee", option)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _config_enabled(get: Callable[[str, str], object]) -> bool:
    value = get("rawtherapee", "auto_profile")
    if value is None or str(value).strip() == "":
        return True
    return str(value).strip().lower() not in ("false", "0", "no", "off")


def profile_args(
    rt_exe: str,
    raw_path: Path,
    jpg_path: Optional[Path],
    user_args: Sequence[str],
    get: Callable[[str, str], object],
) -> list[str]:
    """RawTherapee arguments that choose the ISO-matched profile, or [].

    Returns [] (RawTherapee's neutral profile, as before) when the feature is
    off, the user's own arguments already pick a profile, or the bundled
    profiles cannot be found.
    """
    if not _config_enabled(get):
        return []
    if any(arg in _PROFILE_ARGS for arg in user_args):
        return []
    profiles = find_profiles_dir(rt_exe)
    if profiles is None:
        log.info("RawTherapee's bundled profiles not found near %s", rt_exe)
        return []
    medium_from = _config_int(get, "iso_medium_from", DEFAULT_ISO_MEDIUM_FROM)
    high_from = _config_int(get, "iso_high_from", DEFAULT_ISO_HIGH_FROM)
    iso = read_iso(raw_path, jpg_path)
    band = iso_band(iso, medium_from, high_from)
    profile = profiles / _PROFILE_NAME.format(band=band)
    if not profile.is_file():
        return []
    log.info("ISO %s: developing %s with %s", iso, Path(raw_path).name, profile.name)
    return ["-p", str(profile)]
