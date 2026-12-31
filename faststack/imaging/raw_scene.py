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
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageOps

from faststack.imaging.raw_detail import DEFAULT_STRENGTHS, apply_detail, fit_detail
from faststack.imaging.raw_highlights import roll_off_saturated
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

# Olympus and OM cameras store the lens correction their JPGs get in the RAW.
# RawTherapee's lens database corrects some lenses differently, and others
# (the OM 8-25mm) not at all, which bends wide-angle develops by up to 100 px
# against the JPG.
CAMERA_LENS_PROFILE = """
[LensProfile]
LcMode=metadata
UseDistortion=true
UseVignette=true
UseCA=false
"""
_CAMERA_LENS_SUFFIXES = {".orf", ".ori"}


def with_camera_lens(profile: str, raw_path: Path) -> str:
    """profile, plus the RAW's own lens correction when raw_path stores one."""
    if Path(raw_path).suffix.lower() in _CAMERA_LENS_SUFFIXES:
        return profile + CAMERA_LENS_PROFILE
    return profile


def scene_profile(raw_path: Path) -> str:
    """The profile text for the scene develop of raw_path."""
    return with_camera_lens(SCENE_PROFILE, raw_path)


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


# read_scene_metadata's results by path, each with the file state it was read
# from: RAW mode asks several times per preview frame.
_metadata_cache: OrderedDict[str, tuple[tuple, Optional[dict]]] = OrderedDict()
_METADATA_CACHE_SIZE = 256
_metadata_lock = threading.Lock()


def read_scene_metadata(path: Path) -> Optional[dict]:
    """The stored file's metadata, or None when path is not a scene develop
    (or not readable). Reads only the file's header, once per version of the
    file. The dict is shared: do not change it."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    if stat.st_size == 0:
        return None
    key = str(path)
    state = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    with _metadata_lock:
        cached = _metadata_cache.get(key)
        if cached is not None and cached[0] == state:
            _metadata_cache.move_to_end(key)
            return cached[1]
    try:
        import tifffile

        with tifffile.TiffFile(str(path)) as tif:
            meta = _scene_metadata(tif)
    except Exception:
        return None
    with _metadata_lock:
        _metadata_cache[key] = (state, meta)
        _metadata_cache.move_to_end(key)
        while len(_metadata_cache) > _METADATA_CACHE_SIZE:
            _metadata_cache.popitem(last=False)
    return meta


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
    shown = roll_off_saturated(np.clip(display, 0.0, 1.0), display)
    return np.rint(srgb_encode_extended(shown) * 255.0).astype(np.uint8)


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


def _from_camera(jpg_path: Path) -> bool:
    """Whether the JPG is the camera's own rather than one saved under a
    frame's name: a stacking result names no camera, and a RawTherapee render
    names RawTherapee even when it kept the camera's EXIF. Their brightness
    is not what the camera gave this RAW."""
    if jpg_path.suffix.lower() in (".tif", ".tiff"):
        return True  # a backup FastStack made
    try:
        with Image.open(jpg_path) as img:
            exif = img.getexif()
        model, software = (str(exif.get(tag) or "").strip("\0 ") for tag in (272, 305))
    except Exception as e:  # unreadable: fitting to it says so
        log.debug("Could not read the camera of %s: %s", jpg_path, e)
        return True
    return bool(model) and not software.lower().startswith("rawtherapee")


def fit_to_reference(
    scene: np.ndarray, reference_rgb: np.ndarray, source: str
) -> LookFit:
    """Fit the look of reference_rgb (same framing as scene, any size)."""
    h, w = scene.shape[:2]
    size = _fit_size(w, h)
    small_scene = _resize(scene, size)
    small_ref = _resize(reference_rgb.astype(np.float32), size)
    # RawTherapee's develop has the sensor's clipping level at 1.0.
    return fit_look(small_scene, small_ref, source=source, raw_white=1.0)


def _resample(scene: np.ndarray, matched: tuple, box: tuple) -> np.ndarray:
    """scene as the JPG frames it: box, then _match_scale's scale and shift."""
    import cv2

    scale, dx, dy = matched
    left, top, right, bottom = box
    warp = np.float64([[scale, 0, dx + left], [0, scale, dy + top]])
    return cv2.warpAffine(
        scene,
        warp,
        (right - left, bottom - top),
        flags=cv2.INTER_LANCZOS4 | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _match_scale(reference: np.ndarray, candidate: np.ndarray) -> Optional[tuple]:
    """(scale, dx, dy): the pixel (x, y) of reference shows what candidate
    shows at (scale * x + dx, scale * y + dy). Both greyscale uint8, sizes
    within a few pixels. None when too few places agree.

    RawTherapee and the camera correct the lens the same way but then enlarge
    the picture by up to 3% differently.
    """
    import cv2

    def texture(img: np.ndarray, shrink: int) -> np.ndarray:
        size = (img.shape[1] // shrink, img.shape[0] // shrink)
        small = cv2.resize(img, size, interpolation=cv2.INTER_AREA)
        plane = np.log(np.maximum(small.astype(np.float32), 2.0))
        return plane - cv2.GaussianBlur(plane, (0, 0), 8)

    height, width = reference.shape
    scale, dx, dy = 1.0, 0.0, 0.0
    for shrink, tile in ((4, 256), (2, 256)):
        a, b = texture(reference, shrink), texture(candidate, shrink)
        h, w = a.shape
        if min(h, w) < 2 * tile:
            return None
        warp = np.float32([[scale, 0, dx / shrink], [0, scale, dy / shrink]])
        b = cv2.warpAffine(b, warp, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        window = cv2.createHanningWindow((tile, tile), cv2.CV_64F)
        points = []
        for top in np.linspace(0, h - tile, 7).astype(int):
            for left in np.linspace(0, w - tile, 9).astype(int):
                box = np.s_[top : top + tile, left : left + tile]
                (sx, sy), response = cv2.phaseCorrelate(
                    a[box].astype(np.float64), b[box].astype(np.float64), window
                )
                if response > 0.1:
                    points.append((left + tile / 2, top + tile / 2, sx, sy))
        if len(points) < 12:
            return None
        x, y, sx, sy = np.array(points).T * shrink
        ones, zeros = np.ones_like(x), np.zeros_like(x)
        rows = np.r_[np.c_[x, ones, zeros], np.c_[y, zeros, ones]]
        shifts = np.r_[sx, sy]
        weight = np.ones_like(shifts)
        for _ in range(10):
            fit = np.linalg.lstsq(
                rows * weight[:, None], shifts * weight, rcond=None
            )[0]
            off = np.abs(shifts - rows @ fit)
            weight = 1.0 / np.sqrt(1.0 + np.square(off / shrink))
        # The shifts were found in the warped candidate: chain the two.
        dx, dy = dx + scale * fit[1], dy + scale * fit[2]
        scale *= 1.0 + fit[0]
    if np.median(off) > 2.0 or not 0.94 < scale < 1.06:
        log.info("Scene develop: frame not matched (off by %.1f px)", np.median(off))
        return None
    return float(scale), float(dx), float(dy)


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
            matched = _match_scale(reference, grey[top:bottom, left:right])
            if matched is not None and abs(matched[0] - 1.0) * max(ref_w, ref_h) > 2.0:
                scene = _resample(scene, matched, box)
                log.info("Scene develop: scaled to the JPG by %.4f", matched[0])
            else:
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
    not show the whole frame or did not come from the camera) and nothing was
    written: develop the
    RawTherapee reference and call again with it. fallback_to_default uses
    the default look instead of asking.
    """
    scene = read_rawtherapee_float(rt_output)
    work_dir = destination.parent
    fit: Optional[LookFit] = None
    summary: dict[str, Any] = {"size": [scene.shape[1], scene.shape[0]]}
    camera_made = reference_path is None or _from_camera(Path(reference_path))
    if not camera_made:
        log.info("Scene develop: %s is not the camera's own JPG", reference_path)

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
    # The camera JPG at the develop's own size, to match its crispness to.
    detail_reference: Optional[np.ndarray] = None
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
            if fit is None and rawtherapee_reference is None and camera_made:
                try:
                    reference = _load_reference_rgb(reference_path)
                    ref_scene = aligned["scene"]
                    if reference.shape[:2] == ref_scene.shape[:2]:
                        detail_reference = reference
                    else:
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
            if (
                not aligned["whole_frame"]
                or reference_path is None
                or not camera_made
            ):
                if not fallback_to_default:
                    summary["needs_reference"] = True
                    return summary
                reference_path = None
        if fit is None and rawtherapee_reference is None and reference_path:
            try:
                reference = _load_reference_rgb(reference_path)
                if reference.shape[:2] == scene.shape[:2]:
                    detail_reference = reference
                else:
                    reference = _resize(reference, (scene.shape[1], scene.shape[0]))
                fit = fit_to_reference(scene, reference, "jpg")
            except Exception:
                log.exception("Scene develop: fitting to %s failed", reference_path)
                fit = None
    elif fit is None and rawtherapee_reference is None and not fallback_to_default:
        summary["needs_reference"] = True
        return summary

    if fit is None:
        fit = LookFit(RawLook.default(), (1.0, 1.0, 1.0), 1.0, 0, None)
    else:
        summary.update(blocks=fit.blocks, error=fit.error)
    look, gains, scale = fit.look, fit.gains, fit.scale
    fit.bake(scene)
    detail: Optional[tuple] = None
    if detail_reference is not None:
        try:
            detail = fit_detail(scene, look, detail_reference)
        except Exception:
            log.exception("Scene develop: measuring the JPG's detail failed")
        del detail_reference
    detail = detail or DEFAULT_STRENGTHS
    apply_detail(scene, detail)
    summary.update(source=look.source, gains=list(gains), scale=scale, detail=detail)
    write_scene_tiff(
        destination,
        scene,
        look,
        {
            "gains": [round(float(g), 6) for g in gains],
            "scale": round(float(scale), 6),
            "matrix": np.round(fit.matrix, 5).tolist(),
            "detail": [round(float(v), 3) for v in detail],
            "angle": summary.get("angle", 0),
            # The file whose frame the develop shows (a FastStack recipe of
            # it fits the develop when whole_frame), see app's RAW mode.
            "frame_source": summary.get("frame_source"),
            "whole_frame": summary.get("whole_frame", False),
            **(info or {}),
        },
    )
    return summary


def finish_balanced_develop(
    rt_output: Path, camera_jpg: Path, work_dir: Path
) -> tuple[np.ndarray, RawLook, dict]:
    """A scene develop that RawTherapee already gave the right white balance
    (raw_chart.py), with the frame, tones and saturation of camera_jpg but not
    its white balance: (scene, look, summary for the log)."""
    aligned = align_to_jpg(read_rawtherapee_float(rt_output), camera_jpg, work_dir)
    scene = aligned["scene"]
    summary: dict[str, Any] = {k: aligned[k] for k in ("angle", "crop", "whole_frame")}
    fit = LookFit(RawLook.default(), (1.0, 1.0, 1.0), 1.0, 0, None)
    detail: Optional[tuple] = None
    if aligned["whole_frame"]:
        try:
            reference = _load_reference_rgb(camera_jpg)
            same_size = reference.shape[:2] == scene.shape[:2]
            if not same_size:
                reference = _resize(reference, (scene.shape[1], scene.shape[0]))
            fit = fit_to_reference(scene, reference, "jpg").keeping_neutral()
            fit.bake(scene)
            if same_size:
                detail = fit_detail(scene, fit.look, reference)
        except Exception:
            log.exception("Balanced develop: matching %s's tones failed", camera_jpg)
    else:
        log.info("Balanced develop: %s is cropped; default tones", camera_jpg)
    apply_detail(scene, detail or DEFAULT_STRENGTHS)
    summary.update(source=fit.look.source, blocks=fit.blocks, detail=detail)
    return scene, fit.look, summary
