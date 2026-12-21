"""The scene develop: a RAW developed once into scene-linear light.

RAW mode edits a float TIFF that RawTherapee develops with no tone curve
and nothing clipped (see raw_look for the data). This module holds the
pieces that do not need Qt: the RawTherapee profile that makes such a
develop, turning RawTherapee's output into the stored file (decode, turn
and trim it to the camera JPG's frame, fit the look), and reading it back.

The stored file is <stem>-linear.tif: float16 RGB, linear light in sRGB
primaries, the look's per-channel gains and scale already applied, and the
look itself as JSON in the TIFF ImageDescription. It is never edited in
place; RAW mode saves its edits to <stem>-developed.jpg.
"""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageOps

from faststack.imaging.raw_look import (
    LookFit,
    RawLook,
    compress_gamut,
    fit_look,
    srgb_decode_extended,
    srgb_encode_extended,
)

log = logging.getLogger(__name__)

SCENE_MARKER = "faststack-raw-scene"
SCENE_FORMAT_VERSION = 1
SCENE_SUFFIX = "-linear.tif"

# Long edge the look is fitted at: plenty of blocks, under a second.
_FIT_LONG_EDGE = 1200

# Settings laid over the ISO band's Auto-Matched Curve profile (lens, noise,
# sharpening and demosaic stay as that profile has them): no tone curve, no
# histogram matching, no exposure or contrast changes, nothing clamped, and
# colour-opposed highlight reconstruction so blown channels get plausible
# values above 1.0 instead of a flat cap. The DCP look table is perceptual
# (it bends values as well as hues), so it is off to keep the data linear.
# Crop and resize are off whatever the user's profile or arguments say: the
# develop is the RAW's whole frame at full size, trimmed to the camera JPG's.
SCENE_PROFILE = """[Crop]
Enabled=false

[Resize]
Enabled=false

[Exposure]
Auto=false
Compensation=0
Brightness=0
Contrast=0
Saturation=0
Black=0
HighlightCompr=0
HistogramMatching=false
CurveFromHistogramMatching=false
ClampOOG=false
CurveMode=Standard
CurveMode2=Standard
Curve=0;
Curve2=0;

[HLRecovery]
Enabled=true
Method=Coloropp

[Color Management]
ToneCurve=false
ApplyLookTable=false
ApplyHueSatMap=true
OutputProfile=RTv4_sRGB
OutputBPC=false
"""

# A small display-referred render for fitting the look when there is no
# camera JPG to fit it to: laid over the same Auto-Matched Curve profile,
# which matches the RAW's embedded camera preview. Crop is off as in the
# develop, so both show the same frame.
REFERENCE_PROFILE = """[Crop]
Enabled=false

[Resize]
Enabled=true
AppliesTo=Full image
Method=Lanczos
DataSpecified=3
Width=1600
Height=1600
AllowUpscaling=false
"""


def scene_path_for(image_path: Path) -> Path:
    """Where the scene develop of the photo at image_path lives."""
    image_path = Path(image_path)
    return image_path.with_name(f"{image_path.stem}{SCENE_SUFFIX}")


def write_profile(text: str, directory: Optional[Path] = None) -> Path:
    """Write a RawTherapee profile to a temporary .pp3; the caller deletes it."""
    handle, name = tempfile.mkstemp(
        prefix=".faststack-", suffix=".pp3", dir=str(directory) if directory else None
    )
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(text)
    return Path(name)


# ---------------------------------------------------------------------------
# Reading and writing the stored file
# ---------------------------------------------------------------------------


def _scene_metadata(tif: Any) -> Optional[dict]:
    try:
        description = tif.pages[0].description
    except (IndexError, AttributeError):
        return None
    if not description or not description.lstrip().startswith("{"):
        return None
    try:
        meta = json.loads(description)
    except ValueError:
        return None
    if not isinstance(meta, dict) or meta.get("faststack") != SCENE_MARKER:
        return None
    try:
        if int(meta.get("version", 0)) != SCENE_FORMAT_VERSION:
            return None
    except (TypeError, ValueError):
        return None
    return meta


def read_scene_metadata(path: Path) -> Optional[dict]:
    """The stored file's metadata, or None when path is not a scene develop
    (or not readable). Reads only the file's header."""
    try:
        import tifffile

        with tifffile.TiffFile(str(path)) as tif:
            return _scene_metadata(tif)
    except Exception:
        return None


def is_scene_tiff(path: Path) -> bool:
    path = Path(path)
    if path.suffix.lower() not in (".tif", ".tiff"):
        return False
    return read_scene_metadata(path) is not None


def read_scene_tiff(path: Path) -> Optional[tuple[np.ndarray, RawLook, dict]]:
    """(scene float32 HxWx3, look, metadata), or None when path is not a
    valid scene develop."""
    import tifffile

    with tifffile.TiffFile(str(path)) as tif:
        meta = _scene_metadata(tif)
        if meta is None:
            return None
        look = RawLook.from_dict(meta.get("look"))
        if look is None:
            log.warning("Scene develop %s has an invalid look", path)
            return None
        data = tif.pages[0].asarray()
    if data.ndim != 3 or data.shape[2] < 3:
        log.warning("Scene develop %s has unexpected shape %s", path, data.shape)
        return None
    scene = np.ascontiguousarray(data[:, :, :3], dtype=np.float32)
    if not np.isfinite(scene).all():
        scene = np.nan_to_num(scene, nan=0.0, posinf=64.0, neginf=-1.0)
    return scene, look, meta


def write_scene_tiff(path: Path, scene: np.ndarray, look: RawLook, info: dict) -> None:
    import tifffile

    meta = {
        "faststack": SCENE_MARKER,
        "version": SCENE_FORMAT_VERSION,
        "look": look.to_dict(),
        **info,
    }
    data = np.clip(scene, -60000.0, 60000.0).astype(np.float16)
    tifffile.imwrite(
        str(path),
        data,
        photometric="rgb",
        description=json.dumps(meta, separators=(",", ":")),
        metadata=None,
        software="FastStack",
    )


# ---------------------------------------------------------------------------
# Making the stored file from RawTherapee's output
# ---------------------------------------------------------------------------


def read_rawtherapee_float(path: Path) -> np.ndarray:
    """RawTherapee's float TIFF (sRGB-encoded, unclamped) as linear light."""
    import tifffile

    data = tifffile.imread(str(path))
    if not np.issubdtype(data.dtype, np.floating):
        raise ValueError(f"RawTherapee wrote a {data.dtype} TIFF, not a float one")
    if data.ndim == 2:
        data = np.stack([data] * 3, axis=-1)
    data = np.ascontiguousarray(data[:, :, :3], dtype=np.float32)
    return srgb_decode_extended(data)


def render_preview_u8(scene: np.ndarray, look: RawLook) -> np.ndarray:
    """An 8-bit sRGB rendering of scene data through the look."""
    display = look.apply(scene)
    compress_gamut(display)
    np.clip(display, 0.0, 1.0, out=display)
    return np.rint(srgb_encode_extended(display) * 255.0).astype(np.uint8)


def _resize(arr: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    import cv2

    return cv2.resize(arr, size, interpolation=cv2.INTER_AREA)


def _fit_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, _FIT_LONG_EDGE / max(width, height))
    return max(16, round(width * scale)), max(16, round(height * scale))


def _reference_in_srgb(img: Image.Image, icc: Optional[bytes]) -> Image.Image:
    """img (RGB) in sRGB: converted from an embedded profile that is not
    sRGB (Adobe RGB, say), so the look is fitted to the colours the JPG
    shows. Without a profile it is taken as sRGB, as the loupe does."""
    if not icc:
        return img
    try:
        from PIL import ImageCms

        source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        if "srgb" in (ImageCms.getProfileDescription(source) or "").lower():
            return img
        return ImageCms.profileToProfile(
            img, source, ImageCms.createProfile("sRGB"), outputMode="RGB"
        )
    except Exception as e:  # unreadable profile: the codes as they are
        log.warning("Could not convert the reference to sRGB (%s); using it as is", e)
        return img


def _load_reference_rgb(path: Path) -> np.ndarray:
    """A JPG or TIFF reference as displayed, sRGB codes in [0, 1]."""
    path = Path(path)
    if path.suffix.lower() in (".tif", ".tiff"):
        import tifffile

        data = tifffile.imread(str(path))
        data = data[:, :, :3] if data.ndim == 3 else np.stack([data] * 3, -1)
        if data.dtype == np.uint16:
            return data.astype(np.float32) / 65535.0
        if data.dtype == np.uint8:
            return data.astype(np.float32) / 255.0
        return np.clip(data.astype(np.float32), 0.0, 1.0)
    with Image.open(path) as img:
        icc = img.info.get("icc_profile")
        upright = ImageOps.exif_transpose(img).convert("RGB")
        upright = _reference_in_srgb(upright, icc)
        return np.asarray(upright, dtype=np.float32) / 255.0


def fit_to_reference(
    scene: np.ndarray, reference_rgb: np.ndarray, source: str
) -> LookFit:
    """Fit the look of reference_rgb (same framing as scene, any size)."""
    h, w = scene.shape[:2]
    size = _fit_size(w, h)
    small_scene = _resize(scene, size)
    small_ref = _resize(reference_rgb.astype(np.float32), size)
    return fit_look(small_scene, small_ref, source=source)


def align_to_jpg(scene: np.ndarray, jpg_path: Path, work_dir: Path) -> dict:
    """Turn and trim scene data to show what the camera JPG at jpg_path shows.

    Uses the same picture matching as W (raw_white_balance): RawTherapee
    turns by the RAW's orientation tag, which is wrong when the JPG was turned
    afterwards, and its frame is a few pixels larger than the camera's.
    Returns {"scene": array, "angle": int, "crop": box or None,
    "whole_frame": bool}; whole_frame is False when the JPG shows only part
    of the frame (cropped), and the scene data is then left untrimmed.
    """
    from faststack.controller.raw_white_balance import (
        _displayed_size,
        _is_whole_frame,
        _same_aspect,
        frame_crop_box,
        match_output_rotation,
    )

    preview = render_preview_u8(scene, RawLook.default())
    handle, name = tempfile.mkstemp(
        prefix=".faststack-", suffix=".jpg", dir=str(work_dir)
    )
    os.close(handle)
    tmp = Path(name)
    try:
        Image.fromarray(preview).save(tmp, "JPEG", quality=85)
        try:
            angle = match_output_rotation(jpg_path, tmp)
        except RuntimeError as e:
            log.info(
                "Scene develop: orientation not matched (%s); keeping RawTherapee's",
                e,
            )
            angle = 0
    finally:
        tmp.unlink(missing_ok=True)
    if angle:
        scene = np.ascontiguousarray(np.rot90(scene, k=angle // 90))
        preview = np.ascontiguousarray(np.rot90(preview, k=angle // 90))
    ref_w, ref_h = _displayed_size(jpg_path)
    h, w = scene.shape[:2]
    same_frame = _is_whole_frame((ref_w, ref_h), (w, h))
    # A smaller camera JPG (S or M size) of the same frame fits as well once
    # resized; only a crop does not.
    whole_frame = (same_frame or _same_aspect((ref_w, ref_h), (w, h))) and (
        (ref_w >= ref_h) == (w >= h) or abs(w - h) < 0.02 * max(w, h)
    )
    box = None
    if same_frame and (w, h) != (ref_w, ref_h) and w >= ref_w and h >= ref_h:
        with Image.open(jpg_path) as ref:
            reference = np.asarray(ImageOps.exif_transpose(ref).convert("L"))
        grey = np.asarray(Image.fromarray(preview).convert("L"))
        box = frame_crop_box(reference, grey)
        if box is not None:
            left, top, right, bottom = box
            scene = np.ascontiguousarray(scene[top:bottom, left:right])
    return {"scene": scene, "angle": angle, "crop": box, "whole_frame": whole_frame}


def finish_scene_develop(
    rt_output: Path,
    destination: Path,
    *,
    jpg_path: Optional[Path],
    reference_path: Optional[Path],
    rawtherapee_reference: Optional[Path] = None,
    fallback_to_default: bool = False,
    info: Optional[dict] = None,
) -> dict:
    """Turn RawTherapee's float output into the stored scene develop.

    jpg_path is the photo's camera JPG (None for a RAW without one): the
    develop is turned and trimmed to its frame. reference_path is the image
    the look is fitted to: the camera JPG, or the copy of it from before
    FastStack edits, whose frame the develop then takes instead (so the
    JPG recipe's crop and turn fit it). rawtherapee_reference is a small Auto-Matched Curve
    render of the same RAW, used when there is no JPG to fit to. With
    neither, the default look is used.

    Writes destination (a temporary path; the caller moves it into place)
    and returns a summary for the log. A summary with "needs_reference"
    set means there was nothing to fit the look to (no JPG, or one that does
    not show the whole frame) and nothing was written: develop the
    RawTherapee reference and call again with it. fallback_to_default uses
    the default look instead of asking.
    """
    scene = read_rawtherapee_float(rt_output)
    work_dir = destination.parent
    fit: Optional[LookFit] = None
    summary: dict[str, Any] = {"size": [scene.shape[1], scene.shape[0]]}

    if rawtherapee_reference is not None:
        # Same geometry as the develop: fit before any turn or trim.
        try:
            fit = fit_to_reference(
                scene, _load_reference_rgb(rawtherapee_reference), "rawtherapee"
            )
        except Exception:
            log.exception("Scene develop: fitting to RawTherapee's render failed")
            fit = None

    aligned: Optional[dict] = None
    frame_source: Optional[Path] = None
    if (
        jpg_path is not None
        and reference_path is not None
        and Path(reference_path) != Path(jpg_path)
    ):
        # The JPG was edited in FastStack (turned, cropped, recoloured). The
        # develop takes the frame of the camera's copy of it, which the JPG
        # recipe was made on, so its crop and turn carry over to RAW mode;
        # the look is fitted to that copy too.
        try:
            candidate = align_to_jpg(scene, Path(reference_path), work_dir)
        except Exception:
            log.exception("Scene develop: matching %s failed", reference_path)
            candidate = None
        if candidate is not None and candidate["whole_frame"]:
            aligned = candidate
            frame_source = Path(reference_path)
            if fit is None and rawtherapee_reference is None:
                try:
                    reference = _load_reference_rgb(reference_path)
                    ref_scene = aligned["scene"]
                    if reference.shape[:2] != ref_scene.shape[:2]:
                        reference = _resize(
                            reference, (ref_scene.shape[1], ref_scene.shape[0])
                        )
                    fit = fit_to_reference(ref_scene, reference, "jpg")
                except Exception:
                    log.exception("Scene develop: fitting to %s failed", reference_path)
                    fit = None
        del candidate
        # Tried; the JPG itself shows edits, so it is no reference either.
        reference_path = None

    if jpg_path is not None:
        if aligned is None:
            aligned = align_to_jpg(scene, jpg_path, work_dir)
            frame_source = Path(jpg_path)
        scene = aligned["scene"]
        summary.update(
            angle=aligned["angle"],
            crop=aligned["crop"],
            frame_source=frame_source.name,
            whole_frame=bool(aligned["whole_frame"]),
        )
        if fit is None and rawtherapee_reference is None:
            if not aligned["whole_frame"] or reference_path is None:
                if not fallback_to_default:
                    summary["needs_reference"] = True
                    return summary
                reference_path = None
        if fit is None and rawtherapee_reference is None and reference_path:
            try:
                reference = _load_reference_rgb(reference_path)
                if reference.shape[:2] != scene.shape[:2]:
                    reference = _resize(reference, (scene.shape[1], scene.shape[0]))
                fit = fit_to_reference(scene, reference, "jpg")
            except Exception:
                log.exception("Scene develop: fitting to %s failed", reference_path)
                fit = None
    elif fit is None and rawtherapee_reference is None and not fallback_to_default:
        summary["needs_reference"] = True
        return summary

    if fit is None:
        look = RawLook.default()
        gains, scale = (1.0, 1.0, 1.0), 1.0
    else:
        look, gains, scale = fit.look, fit.gains, fit.scale
        summary.update(blocks=fit.blocks, error=fit.error)
    scene *= np.asarray(gains, dtype=np.float32) * np.float32(scale)
    summary.update(source=look.source, gains=list(gains), scale=scale)
    write_scene_tiff(
        destination,
        scene,
        look,
        {
            "gains": [round(float(g), 6) for g in gains],
            "scale": round(float(scale), 6),
            "angle": summary.get("angle", 0),
            # The file whose frame the develop shows (a FastStack recipe of
            # it fits the develop when whole_frame), see app's RAW mode.
            "frame_source": summary.get("frame_source"),
            "whole_frame": summary.get("whole_frame", False),
            **(info or {}),
        },
    )
    return summary
