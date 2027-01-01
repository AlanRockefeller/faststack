"""Non-destructive image editor: crop, rotate, exposure, contrast, WB, sharpness."""

import copy
import hashlib
import io
import logging
import math
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import wait as wait_for_futures
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import ExifTags, Image, ImageFilter, ImageOps, JpegImagePlugin

from faststack.imaging.jpeg import TURBO_AVAILABLE, decode_jpeg_rgb

# Local adjustment layers (dodge & burn)
from faststack.imaging.local_adjust import (
    LEVELS_MIN_SPAN as _LEVELS_MIN_SPAN,
    LOCAL_GAIN_KEYS,
    LOCAL_LINEAR_KEYS,
    LOCAL_SRGB_KEYS,
    apply_local_gains,
    apply_local_shadows,
    apply_local_srgb_block,
    build_local_adjustments,
    effective_layers,
    layers_use_keys,
)
from faststack.imaging.mask import MaskData
from faststack.imaging.mask_engine import LayerDensityCache
from faststack.imaging.math_utils import (
    _analyze_highlight_state,
    _apply_headroom_shoulder,
    _linear_to_srgb,
    _linear_to_srgb_fast,
    _smoothstep01,
    _srgb_to_linear,
    _srgb_to_linear_fast,
    _srgb_u8_exact_to_linear,
    apply_highlight_tone,
    compute_highlight_base,
)
from faststack.imaging.orientation import apply_orientation_to_np, get_exif_orientation
from faststack.imaging.prefetch import apply_loupe_color_correction

from faststack.imaging.depth_select import DepthMap, edits_need_depth_map

# Stack paint: focus-stack input pixels painted over the stacked output
from faststack.imaging.halo_fix import (
    HaloResult,
    composite_halo_layers,
    halo_identity,
    halo_layers,
)
from faststack.imaging.stack_paint import (
    STACK_OUTPUT_SOURCE,
    StackAlignError,
    StackSource,
    composite_stack_layers,
    is_stack_layer,
    load_stack_source,
    stack_identity,
    stack_layers,
    warp_source_to_base,
)
from faststack.imaging.camera_curves import curve_for_exif
from faststack.imaging.wb_curve import (
    DEFAULT_CURVE,
    Knots,
    balanced_code_table,
    balancing_decoder,
    curve_of,
    get_curve,
)
from faststack.imaging.wb_pick import read_disc
from faststack.imaging import raw_highlights, raw_scene
from faststack.imaging.raw_look import RawLook, compress_gamut, srgb_encode_extended
from faststack.io.indexer import JPG_EXTENSIONS
from faststack.io.utils import fsync_directory, fsync_file
from faststack.models import DecodedImage
from faststack.util.executors import create_daemon_threadpool_executor

try:
    from PySide6.QtGui import QImage
except ImportError:
    QImage = None

from faststack.imaging.optional_deps import get_cv2

log = logging.getLogger(__name__)

_CV2_UNLOADED = object()
cv2: Any = _CV2_UNLOADED

# _apply_edits default for depth_map_override: use the live editor's map.
_LIVE_DEPTH_MAP: Any = object()
# Default for _apply_edits(scene_look=...): the live session's look.
_LIVE_SCENE_LOOK: Any = object()

# RAW mode (scene develops) only: Shadows lifts up to this many times the
# JPEG gain (the RAW holds clean shadow detail an 8-bit JPEG does not).
_SCENE_SHADOWS_BOOST = 2.0

# Recipe entries that change no pixels unless another one does.
_NOT_PIXEL_KEYS = ("tone_curve_version", "white_balance_curve", "white_balance_chart")

# "white_balance_chart" of a white balance set with Pick or Auto. An empty one says
# nothing about charts: a JPG that W developed for a chart still has its light.
NO_COLOR_CHART = "-"

_SRGB_ICC_BYTES: Optional[bytes] = None


def _srgb_icc_bytes() -> Optional[bytes]:
    """An sRGB ICC profile for renders of scene develops (cached)."""
    global _SRGB_ICC_BYTES
    if _SRGB_ICC_BYTES is None:
        try:
            from PIL import ImageCms

            _SRGB_ICC_BYTES = ImageCms.ImageCmsProfile(
                ImageCms.createProfile("sRGB")
            ).tobytes()
        except Exception:
            log.debug("Could not build an sRGB ICC profile", exc_info=True)
            _SRGB_ICC_BYTES = b""
    return _SRGB_ICC_BYTES or None


def _get_cv2():
    """Resolve the lazy OpenCV import while preserving module-level overrides."""
    global cv2
    if cv2 is _CV2_UNLOADED:
        cv2 = get_cv2()
    return cv2


class EditRenderCancelled(RuntimeError):
    """Raised when a display-only render is superseded by a newer edit."""


def fit_scale_in_box(width: int, height: int, box: Tuple[int, int]) -> float:
    """Downscale factor that fits ``width x height`` inside ``box`` (never up)."""
    box_w, box_h = box
    if width <= 0 or height <= 0 or box_w <= 0 or box_h <= 0:
        return 1.0
    return min(box_w / float(width), box_h / float(height), 1.0)


_REPLACE_RETRY_DELAY = 0.3
_REPLACE_MAX_RETRIES = 3
_AUTO_VIBRANCE_MAX = 0.18
_AUTO_VIBRANCE_MIN = 0.03
_AUTO_VIBRANCE_TARGET_SAT = 0.22
_AUTO_VIBRANCE_SAT_CEILING = 0.18
_AUTO_VIBRANCE_MIN_COLOR_DELTA = 0.015
_AUTO_VIBRANCE_CLIP_TOLERANCE = 0.0001
# Longest edge of the strided sample auto-levels renders and histograms. The
# endpoints are percentiles of roughly a million pixels at this size; a larger
# sample moved them by less than one 10-bit bin and cost in proportion.
_AUTO_LEVELS_ANALYSIS_MAX_EDGE = 1280
# Box the source-space preview master (``float_preview``) is fitted into.
# Quick live-preview renders apply edits to that buffer, so this is the
# resolution the user sees while editing until the display-resolution
# refinement pass lands. AppController overrides it from the window size and
# core.editor_preview_long_edge; this default keeps standalone ImageEditor
# users (tests, scripts) on the historical size.
DEFAULT_PREVIEW_MASTER_BOX = (1920, 1080)
# Subject-midtone estimation (see analyze_auto_levels). Pixels below the floor
# are treated as backdrop and excluded from the midtone median; if fewer than
# MIN_SUBJECT_FRAC of the frame clears the floor the sample is too small to
# trust and the whole-frame median is used instead.
_AUTO_MIDTONE_BG_FLOOR = 0.08
_AUTO_MIDTONE_MIN_SUBJECT_FRAC = 0.15
# Colorful-subject guard: median saturation can be low while a small subject
# is already vivid. Scale the boost down as the 90th-percentile saturation
# approaches full saturation so that subject is not pushed garish.
_AUTO_VIBRANCE_P90_SOFT = 0.55
_AUTO_VIBRANCE_P90_HARD = 0.85
# Skin protection: halve the boost when a meaningful share of the analyzed
# pixels falls in the skin-tone hue/saturation envelope.
_AUTO_VIBRANCE_SKIN_FRACTION = 0.04
_AUTO_VIBRANCE_SKIN_FACTOR = 0.5

# Levels soft knee/toe: instead of hard-clipping the linear blacks/whites
# ramp, values beyond the shoulder (or toe) are compressed smoothly so
# stretched highlights keep tonal separation and hue instead of slamming each
# channel to pure white/black independently. Spans are output-range fractions.
_LEVELS_SHOULDER_SPAN = 0.05
_LEVELS_TOE_SPAN = 0.02
# Output values that correspond to a pre-soft-clip value of exactly 1.0 / 0.0:
# shoulder(1.0) = knee + span*(1 - e^-1) = 1 - span*e^-1, toe(0.0) = toe*e^-1.
# Used to count "effectively clipped" pixels whether or not the knee is active.
_SOFT_CLIP_HI_MARK = 1.0 - _LEVELS_SHOULDER_SPAN * math.exp(-1.0)
_SOFT_CLIP_LO_MARK = _LEVELS_TOE_SPAN * math.exp(-1.0)

# Export dither: TPDF noise hides the 8-bit banding that appears when a
# levels stretch amplifies the source's quantization steps. Only applied at
# or above this stretch gain.
_EXPORT_DITHER_MIN_GAIN = 1.2
# Cap on the longest edge of the buffer analyze_auto_vibrance renders. The
# recommendation only depends on aggregate saturation/clipping statistics, which
# are stable under uniform downsampling, so bounding the resolution keeps the
# several _apply_edits passes cheap on the UI thread (Shift+L is synchronous).
_AUTO_VIBRANCE_ANALYSIS_MAX_EDGE = 640


# Per-hue saturation ("color mix") bands. Eight Lightroom-style bands, each an
# edit key ``color_sat_<name>`` paired with its center hue in HSV degrees. A
# raised-cosine weight (see _apply_edits) falls off either side of the center
# with deliberate overlap so adjacent bands blend instead of banding; red wraps
# across 360->0. Centers are tunable.
_COLOR_MIX_BANDS: Tuple[Tuple[str, float], ...] = (
    ("red", 0.0),
    ("orange", 30.0),
    ("yellow", 60.0),
    ("green", 120.0),
    ("aqua", 180.0),
    ("blue", 240.0),
    ("purple", 285.0),
    ("magenta", 320.0),
)
# Half-width of each band's cosine falloff in degrees. Wider than the mean band
# spacing so neighboring bands overlap and sum smoothly.
_COLOR_MIX_HALF_WIDTH = 45.0
# Sensitivity scaling, matching the global saturation slider (see step 16).
_COLOR_MIX_GAIN = 0.5
_COLOR_MIX_KEYS: Tuple[str, ...] = tuple(f"color_sat_{n}" for n, _ in _COLOR_MIX_BANDS)


_REC601_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)
# Recorded on every recipe as provenance -- which curve generation the edit was
# authored under. It no longer selects a renderer: v2's bounded brightness
# roll-off and contrast S-curve are applied to every recipe, including ones
# stamped v1, so a photo looks the same wherever it is opened. Values outside
# the known set are still rejected rather than guessed at.
_TONE_CURVE_VERSION = 2


def _resolve_tone_curve_version(value: Any = 1) -> int:
    """Unversioned recipes are legacy; never guess at an unknown renderer."""
    if type(value) is int and value in (1, _TONE_CURVE_VERSION):
        return value
    raise RuntimeError(
        f"Unsupported tone curve version {value!r}. "
        "Use a compatible FastStack version to edit or save this photo."
    )


# Exports at or above this many pixels run their table-lookup colour-space
# passes on several threads (see _apply_in_parallel_bands).
_EXPORT_PARALLEL_MIN_PIXELS = 4_000_000
_EXPORT_BAND_WORKERS = 4


def _apply_in_parallel_bands(operation, source: np.ndarray) -> np.ndarray:
    """Run a per-pixel ``operation`` over horizontal bands on several threads.

    For the 65536-entry transfer lookups of a full-resolution export, which
    are single-threaded numpy gathers that release the GIL: a 20 MP pass takes
    roughly half as long on four threads. Not worth it for passes OpenCV
    already threads or that are cheap to begin with, where the extra copy
    costs more than it saves. ``operation`` must map every pixel independently
    and return an array of the input's shape and dtype; the result is then
    identical to a single call.
    """
    workers = max(1, min(_EXPORT_BAND_WORKERS, os.cpu_count() or 1))
    rows = source.shape[0]
    if workers < 2 or rows < workers:
        return operation(source)
    output = np.empty_like(source)
    band_height = math.ceil(rows / workers)

    def _band(top: int, bottom: int) -> None:
        output[top:bottom] = operation(source[top:bottom])

    executor = create_daemon_threadpool_executor(
        max_workers=workers,
        thread_name_prefix="ExportPixels",
    )
    try:
        futures = [
            executor.submit(_band, top, min(rows, top + band_height))
            for top in range(0, rows, band_height)
        ]
        for future in futures:
            future.result()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    return output


# Display renders at or above this many pixels run their per-pixel passes on
# several threads (see _apply_in_preview_bands).
_PREVIEW_PARALLEL_MIN_PIXELS = 500_000
# Few enough rows that a band's temporaries stay in the CPU cache.
_PREVIEW_BAND_ROWS = 64
_PREVIEW_BAND_WORKERS = max(1, min(10, (os.cpu_count() or 1) // 2))

_preview_band_pool = None
_preview_band_pool_lock = threading.Lock()


def _get_preview_band_pool():
    """The shared daemon pool for display renders, created on first use.

    Kept for the life of the process: a slider drag renders many frames, and
    each one makes several passes.
    """
    global _preview_band_pool
    with _preview_band_pool_lock:
        if _preview_band_pool is None:
            _preview_band_pool = create_daemon_threadpool_executor(
                max_workers=_PREVIEW_BAND_WORKERS,
                thread_name_prefix="PreviewPixels",
            )
        return _preview_band_pool


def _apply_in_preview_bands(
    operation, source: np.ndarray, check_cancelled: Callable[[], None]
) -> np.ndarray:
    """Run a per-pixel ``operation`` over thin row bands for a display render.

    Same contract and same result as ``_apply_in_parallel_bands``.
    ``check_cancelled`` runs before every band and raises to abandon the
    render; no band is still running when this returns or raises.
    ``operation`` must not use this pool itself.
    """
    rows = source.shape[0]
    output = np.empty_like(source)

    def _band(top: int) -> None:
        check_cancelled()
        bottom = min(rows, top + _PREVIEW_BAND_ROWS)
        output[top:bottom] = operation(source[top:bottom])

    pool = _get_preview_band_pool()
    futures = [pool.submit(_band, top) for top in range(0, rows, _PREVIEW_BAND_ROWS)]
    try:
        for future in futures:
            future.result()
    except BaseException:
        for future in futures:
            future.cancel()
        wait_for_futures(futures)
        raise
    return output


def _apply_local_srgb_in_bands(
    region_in: np.ndarray, edits: dict, local, *, levels_soft_knee: bool
) -> np.ndarray:
    """``apply_local_srgb_block`` over horizontal bands on several threads.

    The block maps every pixel on its own (its numpy passes release the
    GIL), so each band gets the matching rows of the layer maps and the
    result is the same as one call; on a 20 MP export with a background
    layer it is the slowest step by far.
    """
    rows = region_in.shape[0]
    workers = max(1, min(_EXPORT_BAND_WORKERS, os.cpu_count() or 1))
    if workers < 2 or rows < workers:
        return apply_local_srgb_block(
            region_in, edits, local, levels_soft_knee=levels_soft_knee
        )
    output = np.empty(region_in.shape, np.float32)
    band_height = math.ceil(rows / workers)

    def _band(top: int, bottom: int) -> None:
        output[top:bottom] = apply_local_srgb_block(
            region_in[top:bottom],
            edits,
            local.rows(top, bottom),
            levels_soft_knee=levels_soft_knee,
        )

    executor = create_daemon_threadpool_executor(
        max_workers=workers,
        thread_name_prefix="ExportPixels",
    )
    try:
        futures = [
            executor.submit(_band, top, min(rows, top + band_height))
            for top in range(0, rows, band_height)
        ]
        for future in futures:
            future.result()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    return output


# _LEVELS_MIN_SPAN (from local_adjust, shared with the painted ramp) is the
# narrowest black-to-white span the levels ramp accepts. The Whites/Blacks
# sliders reach far enough that the endpoints could otherwise cross and turn
# the image into a negative.


def _levels_endpoints(blacks: float, whites: float) -> Tuple[float, float]:
    """Black and white points (bp, wp) of the levels ramp, never crossed."""
    bp = -blacks * 0.15
    wp = 1.0 - whites * 0.15
    if wp - bp < _LEVELS_MIN_SPAN:
        # Split the shortfall so neither slider alone wins the collision.
        mid = 0.5 * (bp + wp)
        bp = mid - 0.5 * _LEVELS_MIN_SPAN
        wp = mid + 0.5 * _LEVELS_MIN_SPAN
    return bp, wp


def _apply_levels_ramp(arr: np.ndarray, blacks: float, whites: float) -> np.ndarray:
    """Set the working black/white range without clipping or mutating input."""
    bp, wp = _levels_endpoints(blacks, whites)
    return (arr - bp) / (wp - bp)


def _rec601_gray(arr: np.ndarray) -> np.ndarray:
    """Rec.601 luma of an (H, W, 3) float32 array, staying in float32.

    The naive ``arr.dot([0.299, 0.587, 0.114])`` promotes through float64
    (Python-list coefficients), which silently doubles the memory traffic of
    every downstream blend; cv2.transform is also multithreaded.
    """
    cv2 = _get_cv2()
    if cv2 is not None and arr.flags["C_CONTIGUOUS"]:
        return cv2.transform(arr, _REC601_LUMA.reshape(1, 3)).reshape(arr.shape[:2])
    return arr @ _REC601_LUMA


def _hsv_hue_degrees(arr: np.ndarray) -> np.ndarray:
    """HSV hue in degrees [0, 360) of an (H, W, 3) float RGB array."""
    cv2 = _get_cv2()
    if cv2 is not None:
        # Clip first: arr can hold out-of-[0,1] values here (headroom from
        # earlier contrast/brightness overshoot), where HSV hue is
        # ill-defined. np.clip also returns a C-contiguous copy, so no
        # separate contiguity check is needed for cv2.cvtColor.
        return cv2.cvtColor(
            np.clip(arr, 0.0, 1.0).astype(np.float32, copy=False),
            cv2.COLOR_RGB2HSV,
        )[:, :, 0]
    hue_source = np.clip(arr, 0.0, 1.0)
    cmax = hue_source.max(axis=2)
    cmin = hue_source.min(axis=2)
    delta = cmax - cmin
    safe = delta > 1e-6
    r, g, b = hue_source[:, :, 0], hue_source[:, :, 1], hue_source[:, :, 2]
    hue = np.zeros_like(cmax)
    # Standard HSV hue (degrees), guarding the achromatic case.
    rmax = safe & (cmax == r)
    gmax = safe & (cmax == g) & ~rmax
    bmax = safe & (cmax == b) & ~rmax & ~gmax
    with np.errstate(invalid="ignore", divide="ignore"):
        hue[rmax] = (60.0 * ((g - b)[rmax] / delta[rmax]) + 360.0) % 360.0
        hue[gmax] = 60.0 * ((b - r)[gmax] / delta[gmax]) + 120.0
        hue[bmax] = 60.0 * ((r - g)[bmax] / delta[bmax]) + 240.0
    return hue


def _apply_basic_srgb_adjustments(
    arr: np.ndarray,
    brightness: float,
    contrast: float,
    saturation: float,
    vibrance: float,
    tone_curve_version: int = 1,
) -> np.ndarray:
    """Apply the common per-pixel sRGB chain without modifying the input band.

    ``tone_curve_version`` no longer selects a curve -- every recipe renders
    with the v2 response. It is still resolved here so a recipe written by a
    newer FastStack fails loudly instead of being silently rendered with
    curves it was not authored for.
    """
    _resolve_tone_curve_version(tone_curve_version)
    cv2 = _get_cv2()
    if abs(brightness) > 0.001:
        gain = 1.0 + brightness
        brightened = arr * gain
        if brightness > 0.0:
            # Keep the familiar gain until output reaches 90%, then roll off
            # smoothly to white. The join preserves both value and slope;
            # delaying protection keeps pale midtone texture from flattening.
            knee = 0.90
            source_knee = knee / gain
            exponent = gain * (1.0 - source_knee) / (1.0 - knee)
            upper = arr > source_knee
            remaining = (1.0 - arr[upper]) / (1.0 - source_knee)
            # Levels has already had the chance to bring WB/exposure headroom
            # into range. Guard any remaining out-of-range input before powers.
            np.maximum(remaining, 0.0, out=remaining)
            brightened[upper] = 1.0 - (1.0 - knee) * np.power(remaining, exponent)
        # Darkening retains the original gain, including its black endpoint.
        arr = brightened
    if abs(contrast) > 0.001:
        contrast_factor = 1.0 + contrast * 0.4
        if contrast < 0.0:
            arr = (arr - 0.5) * contrast_factor + 0.5
        else:
            # An S-curve with the old slope at mid-gray, but fixed black/white
            # endpoints instead of pushing more values past the clipping limits.
            # Clip working copies for safe powers after WB/exposure headroom;
            # never mutate the source shared by the no-copy export path.
            upper = np.clip(arr, 0.0, 1.0)
            lower = 1.0 - upper
            np.power(upper, contrast_factor, out=upper)
            np.power(lower, contrast_factor, out=lower)
            lower += upper
            upper /= lower
            arr = upper

    if abs(saturation) > 0.001:
        factor = 1.0 + saturation * 0.5
        gray = _rec601_gray(arr)[..., None]
        arr = gray + (arr - gray) * factor

    if abs(vibrance) > 0.001:
        if cv2 is not None:
            cmax = cv2.max(cv2.max(arr[:, :, 0], arr[:, :, 1]), arr[:, :, 2])
            cmin = cv2.min(cv2.min(arr[:, :, 0], arr[:, :, 1]), arr[:, :, 2])
        else:
            cmax = arr.max(axis=2)
            cmin = arr.min(axis=2)
        delta = cmax - cmin
        sat = np.zeros_like(cmax)
        np.divide(delta, cmax, out=sat, where=cmax > 0.0001)
        sat_mask = np.clip(1.0 - sat, 0.0, 1.0)
        factor = 1.0 + vibrance * sat_mask
        gray = _rec601_gray(arr)[..., None]
        arr = gray + (arr - gray) * factor[..., None]

    return arr


def _float01_to_u8(arr: np.ndarray) -> np.ndarray:
    """Convert [0,1]-range float RGB to uint8 for encoding.

    cv2.convertScaleAbs fuses scale+round+saturate into one multithreaded
    pass (the numpy fallback truncates instead of rounding — a <=1 LSB
    difference well below JPEG encoding noise).
    """
    cv2 = _get_cv2()
    clipped = np.clip(arr, 0.0, 1.0)
    if cv2 is not None:
        return cv2.convertScaleAbs(clipped, alpha=255.0)
    return (clipped * 255).astype(np.uint8)


def _apply_levels_soft_clip(arr: np.ndarray) -> np.ndarray:
    """Soft shoulder/toe for the levels ramp (mutates ``arr`` in place).

    The linear blacks/whites ramp sends out-of-range values past [0, 1] where
    they would later hard-clip per channel — hue shifts in bright saturated
    areas and abrupt steps in crushed shadows. Compress everything beyond the
    shoulder/toe with an exponential rolloff that is C1-continuous at the
    junction and asymptotes to the range limits, so a value of exactly 1.0
    lands at ``_SOFT_CLIP_HI_MARK`` and strong overshoot still approaches 1.0.

    Callers must pass an array they own (the levels ramp always allocates).
    """
    knee = 1.0 - _LEVELS_SHOULDER_SPAN
    hi = arr > knee
    if np.any(hi):
        v = arr[hi]
        # minimum() guards float32 rounding (knee + span can sum past 1.0)
        arr[hi] = np.minimum(
            knee
            + _LEVELS_SHOULDER_SPAN
            * (1.0 - np.exp((knee - v) / _LEVELS_SHOULDER_SPAN)),
            1.0,
        )
    toe = _LEVELS_TOE_SPAN
    lo = arr < toe
    if np.any(lo):
        v = arr[lo]
        arr[lo] = np.maximum(toe * np.exp((v - toe) / toe), 0.0)
    return arr


def _normalized_wb_gains(by: float, mg: float) -> Tuple[float, float, float]:
    """Linear-space WB channel gains, normalized to preserve luminance.

    ``by``/``mg`` are the slider values already scaled by 0.5. The gains are
    divided by their Rec.709-weighted sum so a neutral gray keeps its linear
    luminance: white balance shifts hue only instead of also brightening or
    darkening the image. Channel ratios (what the AWB estimator solves for)
    are unaffected by the normalization.
    """
    r_gain = 1.0 + by
    b_gain = 1.0 - by
    g_gain = 1.0 - mg
    luma_gain = 0.2126 * r_gain + 0.7152 * g_gain + 0.0722 * b_gain
    if luma_gain > 1e-6:
        r_gain /= luma_gain
        g_gain /= luma_gain
        b_gain /= luma_gain
    return r_gain, g_gain, b_gain


def _safe_replace(
    tmp_path: Path,
    target_path: Path,
    *,
    check: Optional[Callable[[], None]] = None,
    renamed: Optional[Callable[[], None]] = None,
) -> None:
    """Durably and atomically replace target with tmp.

    The temporary file's data is flushed before the rename and the parent
    directory afterwards, so a crash or power loss leaves either the old or the
    new file under ``target_path`` rather than a truncated one. Retries on
    Windows file-lock errors.

    ``check`` runs immediately before each rename attempt (after the flush and
    any retry delay); it raises to abort with the target left untouched. It
    must not raise OSError, which is retried. ``renamed`` runs as soon as the
    target is replaced, before the directory is flushed, which can take long.
    """
    # Strict: a write-back error must fail the save rather than replace the
    # original with data that never reached the disk.
    fsync_file(tmp_path, strict=True)
    for attempt in range(_REPLACE_MAX_RETRIES):
        if check is not None:
            check()
        try:
            os.replace(str(tmp_path), str(target_path))
            if renamed is not None:
                renamed()
            fsync_directory(Path(target_path).parent)
            return
        except OSError:
            if attempt < _REPLACE_MAX_RETRIES - 1:
                time.sleep(_REPLACE_RETRY_DELAY)
            else:
                raise


def _validate_temp_output(path: Path) -> None:
    """Reject a missing or empty encoded output before a live file is touched."""
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            raise OSError(f"encoder did not produce a usable output: {path}")
    except OSError as exc:
        raise RuntimeError(f"Temporary output validation failed: {path}") from exc


def _commit_temp_outputs(
    outputs: List[Tuple[Path, Path]],
    *,
    rollback_sources: Optional[dict[Path, Path]] = None,
) -> None:
    """Commit encoded outputs as one rollback-capable filesystem transaction.

    Every temporary file is validated before the first destination changes.
    Existing destinations use either a supplied durable backup or a private
    rollback file. If a later replacement fails, destinations already
    committed by this call are restored in reverse order.
    """
    if not outputs:
        raise ValueError("output transaction must contain at least one file")

    for tmp_path, _destination in outputs:
        _validate_temp_output(tmp_path)

    supplied_sources = rollback_sources or {}
    rollback_paths: dict[Path, Optional[Path]] = {}
    owned_rollback_paths: set[Path] = set()
    retained_rollback_paths: set[Path] = set()
    committed: list[Path] = []
    committed_identities: dict[Path, tuple[int, int, int, int, int]] = {}
    try:
        for _tmp_path, destination in outputs:
            if destination.exists():
                rollback_path = supplied_sources.get(destination)
                if rollback_path is None:
                    rollback_path = destination.with_name(
                        f".{destination.name}.__faststack_rollback__{uuid.uuid4().hex}"
                    )
                    shutil.copy2(destination, rollback_path)
                    owned_rollback_paths.add(rollback_path)
                _validate_temp_output(rollback_path)
                rollback_paths[destination] = rollback_path
            else:
                rollback_paths[destination] = None

        for tmp_path, destination in outputs:
            _safe_replace(tmp_path, destination)
            committed.append(destination)
            stat = destination.stat()
            committed_identities[destination] = (
                stat.st_dev,
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
            )
    except BaseException as commit_error:
        rollback_errors = []
        for destination in reversed(committed):
            rollback_path = rollback_paths.get(destination)
            try:
                stat = destination.stat()
                current_identity = (
                    stat.st_dev,
                    stat.st_ino,
                    stat.st_size,
                    stat.st_mtime_ns,
                    stat.st_ctime_ns,
                )
                if current_identity != committed_identities[destination]:
                    raise OSError(
                        "destination changed after FastStack committed it; "
                        "refusing to overwrite the replacement during rollback"
                    )
                if rollback_path is None:
                    destination.unlink(missing_ok=True)
                elif rollback_path in owned_rollback_paths:
                    _safe_replace(rollback_path, destination)
                    rollback_paths[destination] = None
                else:
                    # The normal user backup is an external rollback source:
                    # copy it only on the failure path so successful saves do
                    # not duplicate a large working TIFF twice, and never
                    # consume the user's undo backup with os.replace.
                    restore_tmp = destination.with_name(
                        f".{destination.name}.__faststack_restore__{uuid.uuid4().hex}"
                    )
                    try:
                        shutil.copy2(rollback_path, restore_tmp)
                        _validate_temp_output(restore_tmp)
                        _safe_replace(restore_tmp, destination)
                    finally:
                        restore_tmp.unlink(missing_ok=True)
            except (OSError, RuntimeError) as rollback_error:
                rollback_errors.append(f"{destination}: {rollback_error}")
                if rollback_path is not None:
                    retained_rollback_paths.add(rollback_path)
                log.critical(
                    "Could not roll back partially committed save destination %s; "
                    "recovery artifact retained at %s",
                    destination,
                    rollback_path,
                    exc_info=True,
                )
        if rollback_errors:
            detail = "; ".join(rollback_errors)
            raise RuntimeError(
                f"Save commit failed and rollback was incomplete: {detail}"
            ) from commit_error
        raise
    finally:
        for tmp_path, _destination in outputs:
            tmp_path.unlink(missing_ok=True)
        for rollback_path in owned_rollback_paths:
            if rollback_path not in retained_rollback_paths:
                rollback_path.unlink(missing_ok=True)


# Aspect Ratios for cropping
INSTAGRAM_RATIOS = {
    "Freeform": None,
    "1:1 (Square)": (1, 1),
    "4:5 (Portrait)": (4, 5),
    "1.91:1 (Landscape)": (191, 100),
    "16:9 (Wide)": (16, 9),
    "9:16 (Story)": (9, 16),
}


def sanitize_exif_orientation(exif_bytes: bytes | None) -> bytes | None:
    """
    Parses EXIF bytes and resets Orientation to 1 (Normal).
    Returns cleaned bytes or None if parsing/sanitizing fails.
    """
    if not exif_bytes:
        return None
    try:
        exif = Image.Exif()
        exif.load(exif_bytes)
        # Pillow 9.1.0+ has ExifTags.Base.Orientation, fallback to 0x0112 if needed
        orientation_tag = getattr(ExifTags.Base, "Orientation", 0x0112)
        exif[orientation_tag] = 1
        return exif.tobytes()
    except Exception:
        # If we can't parse/sanitize, safest is to drop EXIF to avoid rotation bugs
        return None


_JPEG_SUFFIXES = (".jpg", ".jpeg", ".jpe")
# A JPEG's XMP: the main packet, and the parts of one too big for a segment.
_XMP_HEADERS = (
    b"http://ns.adobe.com/xap/1.0/\x00",
    b"http://ns.adobe.com/xmp/extension/\x00",
)
# An extended part: header, MD5 of the whole packet, its length, this offset.
_XMP_PART_HEAD = len(_XMP_HEADERS[1]) + 32 + 4 + 4
_XML_MARKUP = re.compile(
    rb"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<(?:"[^"]*"|'[^']*'|[^<>"'])*>""",
    re.DOTALL,
)
_XML_ELEMENT = re.compile(rb"<([^\s/>!?]+)")
_XML_ATTRIBUTE = re.compile(rb"""\s([^\s=<]+)\s*=\s*(["'])(.*?)\2""", re.DOTALL)
_XMP_TIFF_PREFIX = re.compile(
    rb"""xmlns(:[^\s=:]+)?\s*=\s*["']http://ns\.adobe\.com/tiff/1\.0/["']"""
)
_XMP_TURNED = re.compile(rb"\s*([2-8])\s*(?:<|$)")


def _upright_xmp(packet: bytes) -> bytes:
    """An XMP packet with its TIFF orientation set to 1; the length stays.

    Only the property itself changes, not a caption that quotes it.
    """
    names = {
        prefix[1:] + b":Orientation" if prefix else b"Orientation"
        for prefix in _XMP_TIFF_PREFIX.findall(packet)
    }
    if not any(name in packet for name in names):
        return packet
    result = bytearray(packet)
    for tag in _XML_MARKUP.finditer(packet):
        element = _XML_ELEMENT.match(tag[0])
        if element is None:
            continue
        if element[1] in names:
            value = _XMP_TURNED.match(packet, tag.end())
            if value:
                result[value.start(1)] = ord("1")
        for attribute in _XML_ATTRIBUTE.finditer(packet, tag.start(), tag.end()):
            # A default namespace is for elements only.
            in_tiff = b":" in attribute[1] and attribute[1] in names
            value = in_tiff and _XMP_TURNED.match(attribute[3])
            if value:
                result[attribute.start(3) + value.start(1)] = ord("1")
    return bytes(result)


def _upright_xmp_segments(segments: List[bytes]) -> List[bytes]:
    """The XMP segments of a JPEG, for a copy whose pixels are upright."""
    main_header = _XMP_HEADERS[0]
    result = list(segments)
    parts: Dict[bytes, List[int]] = {}
    for i, data in enumerate(segments):
        if data.startswith(main_header):
            result[i] = main_header + _upright_xmp(data[len(main_header) :])
        else:
            parts.setdefault(data[35:67], []).append(i)
    for digest, indices in parts.items():
        # The parts are cut anywhere, so look at the packet as a whole.
        indices.sort(key=lambda i: segments[i][71:_XMP_PART_HEAD])
        packet = b"".join(segments[i][_XMP_PART_HEAD:] for i in indices)
        upright = _upright_xmp(packet)
        if upright == packet:
            continue
        # The main packet names the extended one by its MD5.
        new_digest = hashlib.md5(upright, usedforsecurity=False).hexdigest().upper()
        reference = (
            rb"""(HasExtendedXMP(?:\s*=\s*["']|(?:\s[^<>]{0,500})?>\s*))"""
            + re.escape(digest)
        )
        start = 0
        for i in indices:
            end = start + len(segments[i]) - _XMP_PART_HEAD
            head = segments[i][:_XMP_PART_HEAD]
            result[i] = head.replace(digest, new_digest.encode()) + upright[start:end]
            start = end
        for i, data in enumerate(result):
            if data.startswith(main_header):
                result[i] = re.sub(reference, rb"\g<1>" + new_digest.encode(), data)
    return result


def _read_jpeg_header(path: Path) -> Tuple[List[bytes], Optional[int], bool]:
    """(XMP segments, chroma subsampling, stored sideways) of a JPEG.

    The subsampling is Pillow's number (0: 4:4:4, 1: 4:2:2, 2: 4:2:0, -1: some
    other layout), or None for a photo that is not three-channel.
    """
    with Image.open(path) as header:  # reads the header, decodes nothing
        if not isinstance(header, JpegImagePlugin.JpegImageFile):
            return [], None, False
        segments = [
            data
            for name, data in header.applist
            if name == "APP1" and data.startswith(_XMP_HEADERS)
        ]
        sampling = (
            JpegImagePlugin.get_sampling(header) if header.layers == 3 else None
        )
        sideways = get_exif_orientation(path, exif=header.getexif()) >= 5
    return segments, sampling, sideways


def _jpeg_save_options(
    target: Path, source: Optional[Path], *, rotation: int = 0
) -> Dict[str, Any]:
    """Pillow options for saving the edited version of a photo at ``target``.

    source: the file the edited pixels were loaded from. After an earlier save
    that is the backup, and ``target`` the previous result.

    A JPEG keeps the color resolution of ``source`` and its XMP (ratings,
    keywords, captions). The XMP comes from ``target`` when that has any: a tag
    may have been added since the backup was made.
    """
    options: Dict[str, Any] = {"quality": 95}
    if target.suffix.lower() not in _JPEG_SUFFIXES:
        return options

    segments: List[bytes] = []
    for path in dict.fromkeys((target, source)):
        if path is None or path.suffix.lower() not in _JPEG_SUFFIXES:
            continue
        try:
            xmp, sampling, sideways = _read_jpeg_header(path)
        except FileNotFoundError:
            continue
        except Exception as e:
            log.warning("Saving without the XMP of %s: %s", path, e)
            continue
        segments = segments or xmp
        if path == source and sampling is not None:
            if sampling == 1 and sideways != (rotation % 180 != 0):
                # 4:2:2 halves the color across only. Turned a quarter, it
                # would be halved the other way too.
                sampling = 0
            # -1: a layout Pillow cannot write, so keep all of the color.
            options["subsampling"] = max(0, sampling)

    if segments:
        # Whole segments rather than Pillow's ``xmp``, which only takes the
        # main packet. The pixels are upright, as sanitize_exif_orientation
        # says in the EXIF.
        options["extra"] = b"".join(
            b"\xff\xe1" + (len(data) + 2).to_bytes(2, "big") + data
            for data in _upright_xmp_segments(segments)
        )
    return options


def create_backup_file(
    original_path: Path, *, source: Optional[Path] = None
) -> Optional[Path]:
    """
    Creates a backup of the original file with naming pattern:
    filename-backup.jpg, filename-backup2.jpg, etc.

    source: an earlier copy of the file to back up in its place.

    Returns:
        Path to the backup file on success, None on failure.
    """
    if source is None:
        source = original_path
    if not source.exists():
        return None

    # Extract base name without any existing -backup suffix
    stem = original_path.stem
    # Remove any existing -backup, -backup2, -backup-1, etc. (handles both old
    # and new formats, and -BACKUP from case-insensitive filesystems).
    base_stem = re.sub(r"-backup(-?\d+)?$", "", stem, flags=re.IGNORECASE)

    # Try filename-backup.jpg first, then filename-backup2.jpg, -backup3, ...
    # The name is claimed with an exclusive create so a concurrent writer (or
    # a file appearing between the check and the copy) is never overwritten.
    i = 1
    while True:
        suffix = "" if i == 1 else str(i)
        backup_path = (
            original_path.parent / f"{base_stem}-backup{suffix}{original_path.suffix}"
        )
        i += 1
        try:
            dst = open(backup_path, "xb")
        except FileExistsError:
            continue
        except OSError as e:
            log.exception("Failed to create backup: %s", e)
            return None
        break

    try:
        with dst, open(source, "rb") as src:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        shutil.copystat(source, backup_path)
        fsync_directory(backup_path.parent)
        return backup_path
    except OSError as e:
        log.exception("Failed to create backup: %s", e)
        try:
            backup_path.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def _gaussian_blur_float(arr: np.ndarray, radius: float) -> np.ndarray:
    """Apply Gaussian Blur to a float32 array using OpenCV.

    Preserves values outside [0, 1] range.
    """
    if radius <= 0:
        return arr

    cv2 = _get_cv2()
    if cv2 is None:
        # Fallback (only used when OpenCV is unavailable): Pillow's GaussianBlur
        # doesn't support float32 ('F' mode isn't supported by its filters), so we
        # rescale each channel's actual [min, max] span (including any headroom
        # above 1.0) into 8-bit, blur, then rescale back. This keeps values
        # outside [0, 1] in range, but it is an 8-bit-quantized approximation of
        # the true float blur, not a lossless one.
        try:
            c = arr.shape[2]
            blurred_channels = []

            # Process each channel independently
            for i in range(c):
                ch_data = arr[:, :, i]
                # Scale float range to uint8 to allow Pillow filters (they don't support 'F' mode)
                # We scale the actual range [min, max] (but at least [0, 1]) to [0, 255]
                mx = max(1.0, float(ch_data.max()))
                mn = min(0.0, float(ch_data.min()))
                scale = mx - mn

                if scale > 0:
                    ch_u8 = ((ch_data - mn) / scale * 255).astype(np.uint8)
                    ch_img = Image.fromarray(ch_u8, mode="L")
                    # Pillow's GaussianBlur radius is roughly comparable to OpenCV sigma
                    blurred_ch_img = ch_img.filter(
                        ImageFilter.GaussianBlur(radius=radius)
                    )
                    # Scale back to original float range
                    blurred_ch = (
                        np.array(blurred_ch_img).astype(np.float32) / 255.0 * scale + mn
                    )
                    blurred_channels.append(blurred_ch)
                else:
                    blurred_channels.append(ch_data.copy())

            # Stack back into (H, W, C)
            return np.stack(blurred_channels, axis=-1)

        except Exception as e:
            log.warning("Fallback blur failed: %s", e)
            return arr

    # Sigma calculation matching Pillow's radius-to-sigma
    # Radius in Pillow is the radius of the kernel, sigma is approx radius / 2
    # OpenCV's GaussianBlur takes sigma.
    sigma = radius / 2.0

    # We use (0, 0) for ksize to let OpenCV calculate it based on sigma
    return cv2.GaussianBlur(
        arr, (0, 0), sigmaX=sigma, sigmaY=sigma, borderType=cv2.BORDER_REFLECT
    )


# ----------------------------
# Rotate + Autocrop helper
# ----------------------------


def _rotated_rect_with_max_area(w: int, h: int, angle_rad: float) -> tuple[int, int]:
    """
    Largest axis-aligned rectangle within a w x h rectangle rotated by angle_rad.
    Returns (crop_w, crop_h) in pixels.
    """
    if w <= 0 or h <= 0:
        return 0, 0

    # fold angle into [0, pi/2)
    angle_rad = abs(angle_rad) % (math.pi / 2)
    if angle_rad > math.pi / 4:
        angle_rad = (math.pi / 2) - angle_rad

    sin_a = abs(math.sin(angle_rad))
    cos_a = abs(math.cos(angle_rad))

    # if basically unrotated
    if sin_a < 1e-12:
        return w, h

    width_is_longer = w >= h
    side_long = w if width_is_longer else h
    side_short = h if width_is_longer else w

    # "half constrained" case
    if side_short <= 2.0 * sin_a * cos_a * side_long or abs(sin_a - cos_a) < 1e-12:
        x = 0.5 * side_short
        if width_is_longer:
            wr = x / sin_a
            hr = x / cos_a
        else:
            wr = x / cos_a
            hr = x / sin_a
    else:
        cos_2a = cos_a * cos_a - sin_a * sin_a
        wr = (w * cos_a - h * sin_a) / cos_2a
        hr = (h * cos_a - w * sin_a) / cos_2a

    cw = math.floor(abs(wr))
    ch = math.floor(abs(hr))
    cw = max(1, min(w, cw))
    ch = max(1, min(h, ch))
    return cw, ch


def _expanded_canvas_size(
    src_w: int, src_h: int, straighten_angle: float
) -> tuple[int, int]:
    """Canvas size produced by PIL ``rotate(expand=True)`` for a src_w x src_h image.

    Mirrors PIL's expand computation (corner extents with ceil/floor) so
    geometry can be reasoned about without rotating pixels first.
    """
    # PIL special-cases right angles to exact transposes; the corner-extent
    # math below would inflate them by 1-2px of float epsilon.
    remainder = abs(straighten_angle) % 90.0
    if remainder < 0.01 or remainder > 89.99:
        if round(straighten_angle / 90.0) % 2:
            return src_h, src_w
        return src_w, src_h
    angle_rad = math.radians(straighten_angle)
    cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)
    xs, ys = [], []
    for px, py in ((0, 0), (src_w, 0), (src_w, src_h), (0, src_h)):
        dx, dy = px - src_w / 2.0, py - src_h / 2.0
        xs.append(dx * cos_a - dy * sin_a)
        ys.append(dx * sin_a + dy * cos_a)
    return (
        int(math.ceil(max(xs)) - math.floor(min(xs))),
        int(math.ceil(max(ys)) - math.floor(min(ys))),
    )


def _rotated_content_point(
    px: float,
    py: float,
    src_w: float,
    src_h: float,
    canvas_w: float,
    canvas_h: float,
    cos_a: float,
    sin_a: float,
) -> tuple[float, float]:
    """Where a source pixel lands on the expanded canvas after straightening.

    The image is rotated with PIL ``rotate(-straighten_angle, expand=True)``;
    a content point at offset d from the source center maps to
    ``R(+straighten_angle) @ d`` in this y-down formula (verified against a
    rotated-marker ground truth). ``cos_a``/``sin_a`` are of
    ``+straighten_angle``.
    """
    dx, dy = px - src_w / 2.0, py - src_h / 2.0
    return (
        dx * cos_a - dy * sin_a + canvas_w / 2.0,
        dx * sin_a + dy * cos_a + canvas_h / 2.0,
    )


def geometry_affine(
    edits: Dict[str, Any], base_shape: Tuple[int, int]
) -> Tuple[np.ndarray, Tuple[int, int]]:
    """Exact pixel geometry of ``_apply_edits`` steps 1-3 as an affine map.

    Returns ``(A, (out_h, out_w))`` where the 3x3 matrix ``A`` maps
    continuous pixel coordinates (pixel centres at ``i + 0.5``) of an
    oriented base image of *base_shape* to those of the post-geometry
    (rotated, straightened, cropped) image of size ``(out_h, out_w)``.
    Built from the same helpers as the renderer, so unlike the stroke
    model in ``mask_engine`` it is exact for straighten and its autocrop.
    Keep in step with the geometry block of ``_apply_edits``.
    """
    h, w = int(base_shape[0]), int(base_shape[1])
    a = np.eye(3)

    def then(m: np.ndarray) -> None:
        nonlocal a
        a = m @ a

    k = (int(edits.get("rotation", 0) or 0) // 90) % 4
    if k == 1:  # np.rot90 once (CCW): (x, y) -> (y, W - x)
        then(np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, w], [0.0, 0.0, 1.0]]))
        w, h = h, w
    elif k == 2:
        then(np.array([[-1.0, 0.0, w], [0.0, -1.0, h], [0.0, 0.0, 1.0]]))
    elif k == 3:  # (x, y) -> (H - y, x)
        then(np.array([[0.0, -1.0, h], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]))
        w, h = h, w

    straighten = float(edits.get("straighten_angle", 0.0) or 0.0)
    crop_vals: Optional[tuple] = None
    crop_edit = edits.get("crop_box")
    if crop_edit:
        try:
            if len(crop_edit) == 4:
                crop_vals = tuple(float(v) for v in crop_edit)
        except (TypeError, ValueError):
            crop_vals = None
        if crop_vals == (0.0, 0.0, 1000.0, 1000.0):
            crop_vals = None

    orig_w, orig_h = w, h
    if abs(straighten) > 0.001:
        angle = -straighten  # _apply_edits rotates by -straighten_angle
        if abs(angle) >= 0.01:  # _rotate_float_image no-op threshold
            new_w, new_h = _expanded_canvas_size(w, h, angle)
            rad = math.radians(angle)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
            # cv2.getRotationMatrix2D(center, angle, 1) in index coords.
            rot = np.array(
                [
                    [cos_a, sin_a, (1 - cos_a) * cx - sin_a * cy + (new_w - w) / 2.0],
                    [-sin_a, cos_a, sin_a * cx + (1 - cos_a) * cy + (new_h - h) / 2.0],
                    [0.0, 0.0, 1.0],
                ]
            )
            to_idx = np.array([[1.0, 0, -0.5], [0, 1.0, -0.5], [0, 0, 1.0]])
            from_idx = np.array([[1.0, 0, 0.5], [0, 1.0, 0.5], [0, 0, 1.0]])
            then(from_idx @ rot @ to_idx)
            w, h = new_w, new_h
        if crop_vals is None:
            cw, ch = _rotated_rect_with_max_area(
                orig_w, orig_h, math.radians(straighten)
            )
            left, top, right, bottom = _autocrop_canvas_rect(cw, ch, w, h, straighten)
            then(np.array([[1.0, 0, -left], [0, 1.0, -top], [0, 0, 1.0]]))
            w, h = right - left, bottom - top

    if crop_vals is not None:
        if abs(straighten) > 0.001:
            left, top, right, bottom = _crop_box_canvas_rect(
                crop_vals, orig_w, orig_h, straighten, w, h
            )
        else:
            left = max(0, int(round(crop_vals[0] * w / 1000)))
            top = max(0, int(round(crop_vals[1] * h / 1000)))
            right = min(w, int(round(crop_vals[2] * w / 1000)))
            bottom = min(h, int(round(crop_vals[3] * h / 1000)))
        if right > left and bottom > top:
            then(np.array([[1.0, 0, -left], [0, 1.0, -top], [0, 0, 1.0]]))
            w, h = right - left, bottom - top

    return a, (h, w)


def geometry_normalized_affine(
    edits: Dict[str, Any], base_shape: Tuple[int, int]
) -> np.ndarray:
    """``geometry_affine`` between normalised [0, 1] coordinates: oriented
    base image -> displayed (post-geometry) image."""
    a, (out_h, out_w) = geometry_affine(edits, base_shape)
    bh, bw = base_shape
    return np.diag([1.0 / out_w, 1.0 / out_h, 1.0]) @ a @ np.diag([bw, bh, 1.0])


def _autocrop_canvas_rect(
    cw: int, ch: int, canvas_w: int, canvas_h: int, straighten_angle: float
) -> tuple[int, int, int, int]:
    """Center the max-area autocrop rect on the expanded canvas, applying the
    legacy 2px inset (skipped for exact 90-degree angles) and clamps."""
    cx, cy = canvas_w / 2.0, canvas_h / 2.0
    left = round(cx - cw / 2.0)
    top = round(cy - ch / 2.0)
    right = left + cw
    bottom = top + ch

    # Apply inset (2px) to match legacy behavior and avoid edge artifacts.
    # Skip for exact 90-degree increments to preserve full dimensions.
    is_exact_90 = abs(straighten_angle % 90.0) < 0.01
    inset = 0 if is_exact_90 else 2
    if (right - left) > 2 * inset and (bottom - top) > 2 * inset:
        left += inset
        top += inset
        right -= inset
        bottom -= inset

    left = max(0, min(canvas_w - 1, left))
    top = max(0, min(canvas_h - 1, top))
    right = max(left + 1, min(canvas_w, right))
    bottom = max(top + 1, min(canvas_h, bottom))
    return left, top, right, bottom


def _crop_box_canvas_rect(
    crop_box: tuple[float, float, float, float],
    src_w: int,
    src_h: int,
    straighten_angle: float,
    canvas_w: int,
    canvas_h: int,
) -> tuple[int, int, int, int]:
    """Map a 0-1000 source-space crop box onto the expanded rotated canvas.

    Returns the int canvas rect to slice: an upright rect with the drawn
    box's own dimensions (swapped when the rotation lands at an odd
    90-degree multiple), centered where the framed content lands after
    rotation. Manual crops intentionally preserve that rectangle even when
    part of it crosses the rotated source footprint, so the resulting image
    can include the black fill produced by rotation instead of silently
    shrinking the user's crop.
    """
    angle_rad = math.radians(straighten_angle)
    cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)

    c_left = crop_box[0] * src_w / 1000.0
    c_top = crop_box[1] * src_h / 1000.0
    c_right = crop_box[2] * src_w / 1000.0
    c_bottom = crop_box[3] * src_h / 1000.0

    ccx, ccy = _rotated_content_point(
        (c_left + c_right) / 2.0,
        (c_top + c_bottom) / 2.0,
        src_w,
        src_h,
        canvas_w,
        canvas_h,
        cos_a,
        sin_a,
    )
    box_w = c_right - c_left
    box_h = c_bottom - c_top
    if round(straighten_angle / 90.0) % 2:
        box_w, box_h = box_h, box_w
    left = ccx - box_w / 2.0
    top = ccy - box_h / 2.0

    width_i = max(1, int(round(box_w)))
    height_i = max(1, int(round(box_h)))
    left_i = int(round(left))
    top_i = int(round(top))

    if width_i >= canvas_w:
        left_i = 0
        right_i = canvas_w
    else:
        left_i = max(0, min(canvas_w - width_i, left_i))
        right_i = left_i + width_i

    if height_i >= canvas_h:
        top_i = 0
        bottom_i = canvas_h
    else:
        top_i = max(0, min(canvas_h - height_i, top_i))
        bottom_i = top_i + height_i

    return left_i, top_i, right_i, bottom_i


class ImageEditor:
    """Handles core image manipulation using PIL."""

    _COLOR_MIX_BANDS = _COLOR_MIX_BANDS
    _COLOR_MIX_KEYS = _COLOR_MIX_KEYS

    def __init__(self):
        # Stores the currently loaded PIL Image object (original)
        self.original_image: Optional[Image.Image] = None
        # Float32 normalized master image (H, W, 3) range 0.0-1.0
        self.float_image: Optional[np.ndarray] = None
        # Float32 normalized preview image
        self.float_preview: Optional[np.ndarray] = None
        # Box float_preview is fitted into. Set by AppController from the
        # window size so quick previews can match what the screen shows.
        self.preview_master_box: Tuple[int, int] = DEFAULT_PREVIEW_MASTER_BOX
        self._preview_master_generation = 0

        # The tone curve new white balance on the loaded photo goes through
        # (see wb_curve.py); None for a scene develop. Set by load_image.
        self.photo_curve: Optional[Knots] = DEFAULT_CURVE

        # Stores the currently applied edits (used for preview)
        self.current_edits: Dict[str, Any] = self._initial_edits()
        self.current_filepath: Optional[Path] = None
        self.source_filepath: Optional[Path] = None
        self.session_id: Optional[str] = None

        # Caching support for smooth updates
        self._lock = threading.RLock()
        self._edits_rev = 0
        self._cached_rev = -1
        self._cached_preview = None
        self._render_cache_generation = 0

        # Bit depth of the loaded image (8 or 16)
        self.bit_depth: int = 8

        # Cached EXIF bytes from original source (e.g., paired JPEG for RAW mode)
        # Used to preserve camera metadata when saving developed JPGs
        self._source_exif_bytes: Optional[bytes] = None

        # Last computed highlight state for UI display (thread-safe read via property)
        self._last_highlight_state: Optional[Dict[str, float]] = None

        # Timestamp of the currently loaded file (for cache invalidation)
        self.current_mtime: float = 0.0

        # Clipping/headroom telemetry for the editor's indicators, keyed on
        # _get_upstream_edits_hash() (geometry/WB/exposure plus file/mtime) so
        # moving tone sliders does not recompute it.
        self._cached_highlight_analysis: Optional[Dict[str, Any]] = None

        # Cache for luma detail bands (pyramid blur decomposition)
        # Stores hash/frozen upstream edits, effective detail scale, exposure
        # gain, and the Y20/Y3/Y1 arrays. Scale is part of cache validity so a
        # same-shaped buffer rendered against different source geometry cannot
        # reuse spatial-frequency bands from another preview tier.
        self._cached_detail_bands: Optional[Dict[str, Any]] = None

        # Cached 768-entry LUT list for save_image_uint8_levels (R+G+B tables),
        # keyed on (round(blacks, 3), round(whites, 3), soft_knee).
        self._cached_u8_lut: Optional[Tuple[Tuple[float, float, bool], List[int]]] = (
            None
        )
        self._cached_u8_wb_lut: Optional[Tuple[tuple, List[int]]] = None

        # Dodge & burn: stroke masks keyed by local layer id (the recipes
        # live in current_edits["local_layers"]) and the preview thread's
        # raster cache for them.
        self._mask_assets: Dict[str, MaskData] = {}
        self._local_density_cache = LayerDensityCache()
        # Stack paint: decoded + registered focus-stack inputs keyed by file
        # name (StackSource is immutable; the dict is only rebound/cleared on
        # the GUI thread), and the load session they were registered against.
        self._stack_sources: Dict[str, StackSource] = {}
        self._stack_sources_session_id: Optional[str] = None
        # Halo removal: corrected pixels per halo layer id, computed by the
        # controller on a worker for this load session (HaloResult is
        # immutable; the dict is only rebound on the GUI thread).
        self._halo_results: Dict[str, HaloResult] = {}
        # Background selection: the photo's estimated depth, computed by the
        # controller's worker (faststack/controller/depth_select.py) or the
        # save worker. Replaced wholesale, never mutated, so the render and
        # save workers read it without locking.
        self._depth_map: Optional[DepthMap] = None
        # RAW mode: the loaded file is a scene develop (linear light, see
        # faststack/imaging/raw_scene.py) and this is the look that renders
        # it. None for every other source. Rebound only by load_image().
        self._scene_look: Optional[RawLook] = None

        # Rendering preferences pushed in from AppController config:
        # soft shoulder/toe on the levels ramp, and TPDF dither on 8-bit
        # export when a strong levels stretch would band the source.
        self.levels_soft_knee: bool = True
        self.export_dither: bool = True

        # Statistics from the most recent analyze_auto_levels() call
        # (median luma etc.), read by the auto-adjust midtone recommendation.
        self.last_auto_levels_stats: Dict[str, float] = {}

    def clear(self):
        """Clear all editor state so the next edit starts from a clean slate."""
        with self._lock:
            # Called on every navigation keypress (even when idle), so skip
            # the reset entirely if we're already in the cleared state.
            if (
                self.original_image is None
                and self.current_filepath is None
                and self.source_filepath is None
                and self.session_id is None
                and self.float_image is None
                and self.float_preview is None
                and self._cached_preview is None
                and self._cached_rev == -1
                and self.bit_depth == 8
                and self._scene_look is None
                and self._source_exif_bytes is None
                and self._last_highlight_state is None
                and self._cached_highlight_analysis is None
                and self._cached_detail_bands is None
                and self._cached_u8_lut is None
                and self._cached_u8_wb_lut is None
                and not self._mask_assets
                and not self._local_density_cache
                and not self._stack_sources
            ):
                return
            self.original_image = None
            self.current_filepath = None
            self.source_filepath = None
            self.session_id = None
            self.float_image = None
            self.float_preview = None
            self._edits_rev += 1
            self._cached_preview = None
            self._cached_rev = -1
            self.bit_depth = 8
            self._scene_look = None
            self._source_exif_bytes = None
            self._last_highlight_state = None  # Explicit reset
            self._cached_highlight_analysis = None
            self._cached_detail_bands = None
            self._cached_u8_lut = None
            self._cached_u8_wb_lut = None
            self._mask_assets.clear()
            self._local_density_cache.clear()
            self._stack_sources = {}
            self._halo_results = {}
            self._depth_map = None
            self._stack_sources_session_id = None

    def set_source_exif(self, exif_bytes: Optional[bytes]):
        """Store EXIF bytes from the original source (e.g., paired JPEG).

        Call this when switching to RAW mode to preserve camera metadata
        in the developed JPG output.
        """
        self._source_exif_bytes = exif_bytes

    def reset_edits(self):
        """Reset edits (including dodge & burn layers) and bump revision."""
        with self._lock:
            self.current_edits = self._initial_edits()
            self._mask_assets.clear()
            self._local_density_cache.clear()
            self._edits_rev += 1

    def _initial_edits(self) -> Dict[str, Any]:
        return {
            "tone_curve_version": _TONE_CURVE_VERSION,
            "brightness": 0.0,
            "contrast": 0.0,
            "saturation": 0.0,
            "white_balance_by": 0.0,  # Blue/Yellow (Cool/Warm)
            "white_balance_mg": 0.0,  # Magenta/Green (Tint)
            # Knots of the camera curve white balance goes through; None:
            # plain gains, as in recipes from before it existed (wb_curve.py).
            "white_balance_curve": self.photo_curve,
            # The colour chart photo the white balance came from, if any.
            "white_balance_chart": "",
            "crop_box": None,  # Normalized box after 90-degree rotation.
            "sharpness": 0.0,
            "rotation": 0,
            "exposure": 0.0,
            "highlights": 0.0,
            "shadows": 0.0,
            "vibrance": 0.0,
            "vignette": 0.0,
            "blacks": 0.0,
            "whites": 0.0,
            "clarity": 0.0,
            "texture": 0.0,
            "straighten_angle": 0.0,
            # Dodge & burn layers; see faststack.imaging.local_adjust.
            "local_layers": [],
            # Per-hue saturation bank (color mix); see _COLOR_MIX_BANDS.
            **{key: 0.0 for key in _COLOR_MIX_KEYS},
        }

    @staticmethod
    def tone_curve_version(edits: Dict[str, Any]) -> int:
        """Resolve a recipe consistently for preview, export and migration."""
        return _resolve_tone_curve_version(edits.get("tone_curve_version", 1))

    @staticmethod
    def _rotate_point_90_normalized(
        x: float, y: float, steps_ccw: int
    ) -> Tuple[float, float]:
        """Rotate a normalized 0-1000 point around image center in 90-degree steps."""
        steps = steps_ccw % 4
        if steps == 1:
            return y, 1000.0 - x
        if steps == 2:
            return 1000.0 - x, 1000.0 - y
        if steps == 3:
            return 1000.0 - y, x
        return x, y

    @classmethod
    def _rotate_crop_box_for_rotation_change(
        cls,
        crop_box: Any,
        old_rotation: int,
        new_rotation: int,
    ) -> Any:
        """Keep an existing crop visually stable when 90-degree rotation changes."""
        if crop_box is None:
            return crop_box

        try:
            if len(crop_box) != 4:
                return crop_box
            left, top, right, bottom = (float(v) for v in crop_box)
        except (TypeError, ValueError):
            return crop_box

        delta_steps = ((int(new_rotation) - int(old_rotation)) // 90) % 4
        if delta_steps == 0:
            return crop_box

        corners = (
            (left, top),
            (right, top),
            (right, bottom),
            (left, bottom),
        )
        rotated = (
            cls._rotate_point_90_normalized(x, y, delta_steps) for x, y in corners
        )
        xs, ys = zip(*rotated)

        new_left = max(0, min(1000, int(round(min(xs)))))
        new_top = max(0, min(1000, int(round(min(ys)))))
        new_right = max(0, min(1000, int(round(max(xs)))))
        new_bottom = max(0, min(1000, int(round(max(ys)))))

        if new_right <= new_left or new_bottom <= new_top:
            return crop_box
        return new_left, new_top, new_right, new_bottom

    @staticmethod
    def _edits_skip_linear(edits: Dict[str, Any]) -> bool:
        """True when no linear-space edits are active (WB, exposure, highlights,
        shadows, clarity, texture, sharpness).  When True the sRGB→Linear→sRGB
        round-trip in ``_apply_edits`` is a mathematical no-op and can be skipped."""

        def _get_f(key: str) -> float:
            try:
                return float(edits.get(key, 0.0))
            except (ValueError, TypeError):
                return 1.0  # Safe default: treat as "active" to skip optimization

        return (
            abs(_get_f("white_balance_by")) <= 0.001
            and abs(_get_f("white_balance_mg")) <= 0.001
            and abs(_get_f("exposure")) <= 0.001
            and abs(_get_f("highlights")) <= 0.001
            and abs(_get_f("shadows")) <= 0.001
            and abs(_get_f("clarity")) <= 0.001
            and abs(_get_f("texture")) <= 0.001
            and abs(_get_f("sharpness")) <= 0.001
            and not layers_use_keys(edits, LOCAL_LINEAR_KEYS)
        )

    @staticmethod
    def _edits_can_share_input(edits: Dict[str, Any]) -> bool:
        """True when ``_apply_edits(for_export=True)`` will not mutate the input
        array, meaning the caller can pass ``self.float_image`` directly without
        ``.copy()``.

        Requirements (all must hold):
        - No linear-space edits (``_edits_skip_linear``).
        - No vignette (uses in-place ``arr *=``).
        - No geometry ops — rotation, straighten, crop create views/slices; later
          in-place ops on those views would mutate the backing array.
        - No dodge & burn layers (their region is pasted back in place).

        All remaining sRGB-space ops (brightness, contrast, saturation, vibrance,
        levels) use reassignment (``arr = arr * factor``), which is safe.
        """

        def _get_f(key: str) -> float:
            try:
                return float(edits.get(key, 0.0))
            except (ValueError, TypeError):
                return 1.0  # Safe default: treat as "active" to skip optimization

        return (
            ImageEditor._edits_skip_linear(edits)
            and abs(_get_f("vignette")) <= 0.001
            and edits.get("rotation", 0) == 0
            and abs(_get_f("straighten_angle")) <= 0.001
            and not edits.get("crop_box")
            and not effective_layers(edits)
        )

    @staticmethod
    def _scene_display_original(
        scene: np.ndarray, look: RawLook, source_exif: Optional[bytes]
    ) -> Image.Image:
        """The 8-bit stand-in for original_image of a scene develop.

        The editor works on the float master; original_image of a scene
        session only supplies size, EXIF and ICC (and pixels to the few
        8-bit-only paths, which scene sessions skip). It is rendered small
        through the look and scaled up, which costs a fraction of a
        full-resolution render.
        """
        cv2 = _get_cv2()
        h, w = scene.shape[:2]
        scale = min(1.0, 1280.0 / max(h, w))
        small = scene
        if scale < 1.0 and cv2 is not None:
            small = cv2.resize(
                scene,
                (max(1, round(w * scale)), max(1, round(h * scale))),
                interpolation=cv2.INTER_AREA,
            )
        image = Image.fromarray(raw_scene.render_preview_u8(small, look), mode="RGB")
        if image.size != (w, h):
            image = image.resize((w, h), Image.Resampling.BILINEAR)
        icc = _srgb_icc_bytes()
        if icc:
            image.info["icc_profile"] = icc
        if source_exif:
            image.info["exif"] = source_exif
        return image

    @property
    def is_scene_source(self) -> bool:
        """True when the loaded file is a RAW scene develop (RAW mode)."""
        return self._scene_look is not None

    def display_rgb_for_analysis(
        self, base: np.ndarray, look: Any = _LIVE_SCENE_LOOK
    ) -> np.ndarray:
        """base as displayed with no edits, sRGB in [0, 1]: base itself for
        ordinary sources, the look's rendering for a scene develop. For tools
        that read the picture (depth) rather than edit it. look defaults to
        the live session's."""
        if look is _LIVE_SCENE_LOOK:
            look = self._scene_look
        if look is None:
            return base
        display = look.apply(base)
        compress_gamut(display)
        np.clip(display, 0.0, 1.0, out=display)
        return _linear_to_srgb_fast(display)

    def load_image(
        self,
        filepath: str,
        cached_preview: Optional[DecodedImage] = None,
        source_exif: Optional[bytes] = None,
        preview_only: bool = False,
    ):
        """Load a new image for editing.

        Args:
            filepath: Path to the image file
            cached_preview: Optional viewer buffer retained for API compatibility.
                            Viewer buffers are display-corrected, so they are not
                            used as the editor's source-space preview master.
            source_exif: Optional EXIF bytes from original source (preserve camera metadata)
            preview_only: If True and image is 8-bit, skip cv2 and float32 conversion.
                          Loads only PIL image + float_preview for histogram analysis.
                          float_image stays None.  Ignored for 16-bit TIFF/PNG files.
        """
        if not filepath or not Path(filepath).exists():
            with self._lock:
                self.original_image = None
                self.float_image = None
                self.float_preview = None
                self.current_filepath = None
                self.source_filepath = None
                self.session_id = None
                self._scene_look = None
                self._source_exif_bytes = None
                self._edits_rev += 1
                self._cached_preview = None
                self._cached_rev = -1
                # Clear mask state from previous image
                self._mask_assets.clear()
                self._local_density_cache.clear()
                self._stack_sources = {}
                self._halo_results = {}
                self._depth_map = None
                self._stack_sources_session_id = None
            log.error("Image file not found: %s", filepath)
            return False

        cv2 = _get_cv2()
        load_filepath = Path(filepath)
        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()
        try:
            new_mtime = load_filepath.stat().st_mtime
        except OSError:
            new_mtime = 0.0

        with self._lock:
            # Clear previous cached EXIF and set new one if provided
            self.current_mtime = new_mtime
            self._source_exif_bytes = source_exif
            # Clear mask state from previous image
            self._mask_assets.clear()
            self._local_density_cache.clear()
            # Registrations are tied to the pixels in this load session. A
            # same-path replacement can have different geometry, so every real
            # reload gets a fresh set rather than reusing path-keyed sources.
            self._stack_sources = {}
            self._halo_results = {}
            self._depth_map = None
            self._stack_sources_session_id = None

        _is_tiff = load_filepath.suffix.lower() in (".tif", ".tiff")
        _is_png = load_filepath.suffix.lower() == ".png"
        _is_jpeg = load_filepath.suffix.lower() in JPG_EXTENSIONS

        try:
            # --- RAW mode: a scene develop (float TIFF, linear light) ---
            # Pillow cannot open float TIFFs, so this is read before any
            # other decoder looks at the file.
            scene_loaded = None
            if _is_tiff:
                try:
                    scene_loaded = raw_scene.read_scene_tiff(load_filepath)
                except Exception as e:
                    log.warning("Could not read %s as a scene develop: %s", load_filepath, e)
                    scene_loaded = None

            # --- JPEG fast path: decode pixels with TurboJPEG ---
            # JPEGs are always 8-bit, so the OpenCV 16-bit probe is pointless
            # and Pillow's full decode (~150ms at 20MP) can be replaced by
            # TurboJPEG (~60ms; decode_jpeg_rgb falls back to Pillow itself).
            # A lazy BytesIO-backed PIL handle supplies EXIF/ICC metadata
            # without decoding pixels.
            jpeg_arr = None
            jpeg_meta_info: Optional[dict] = None
            jpeg_meta_exif = None
            if _is_jpeg:
                try:
                    file_bytes = load_filepath.read_bytes()
                    meta_image = Image.open(io.BytesIO(file_bytes))
                    jpeg_meta_info = dict(meta_image.info)
                    jpeg_meta_exif = meta_image.getexif()
                    jpeg_arr = decode_jpeg_rgb(
                        file_bytes, source_path=str(load_filepath)
                    )
                except Exception as e:
                    log.warning(
                        "JPEG fast decode failed for %s (%s); using standard path",
                        load_filepath,
                        e,
                    )
                    jpeg_arr = None
                if jpeg_arr is not None and (
                    jpeg_arr.ndim != 3
                    or jpeg_arr.shape[2] != 3
                    or jpeg_arr.dtype != np.uint8
                ):
                    jpeg_arr = None

            if jpeg_arr is None and scene_loaded is None:
                # We must load and close the original file handle immediately
                with Image.open(load_filepath) as im:
                    # Keep original PIL for EXIF/Format preservation
                    loaded_original = im.copy()
            if _debug:
                t_pil = time.perf_counter()

            loaded_bit_depth = 8
            loaded_float_image = None
            loaded_scene_look: Optional[RawLook] = None
            float_image_orientation_applied = False

            if scene_loaded is not None:
                # Developed upright, already trimmed to the camera frame.
                loaded_float_image, loaded_scene_look, _scene_meta = scene_loaded
                loaded_bit_depth = 16
                orientation = 1
                loaded_original = self._scene_display_original(
                    loaded_float_image, loaded_scene_look, source_exif
                )
                log.info("Loaded RAW scene develop: %s", load_filepath)
            elif jpeg_arr is not None:
                orientation = get_exif_orientation(load_filepath, exif=jpeg_meta_exif)
                if orientation > 1:
                    # apply_orientation_to_np may return a non-contiguous view
                    jpeg_arr = np.ascontiguousarray(
                        apply_orientation_to_np(jpeg_arr, orientation)
                    )
                    float_image_orientation_applied = True
                loaded_original = Image.fromarray(jpeg_arr)
                if float_image_orientation_applied and jpeg_meta_info.get("exif"):
                    # The pixels are already upright; reset the tag like
                    # ImageOps.exif_transpose does on the Pillow path so the
                    # image's EXIF never claims a rotation it no longer needs.
                    cleaned_exif = sanitize_exif_orientation(jpeg_meta_info["exif"])
                    if cleaned_exif is not None:
                        jpeg_meta_info["exif"] = cleaned_exif
                if jpeg_meta_info:
                    # Carry EXIF/ICC over so getexif() and info["icc_profile"]
                    # behave exactly like a Pillow-decoded image.
                    loaded_original.info.update(jpeg_meta_info)
                if not preview_only:
                    loaded_float_image = jpeg_arr.astype(np.float32)
                    loaded_float_image *= np.float32(1.0 / 255.0)
                log.info(
                    "Loaded 8-bit JPEG via %s: %s",
                    "TurboJPEG" if TURBO_AVAILABLE else "Pillow (turbo unavailable)",
                    load_filepath,
                )
            else:
                # --- Convert to Float32 (standard path) ---
                # Use OpenCV for reliable 16-bit loading as Pillow often
                # downsamples to 8-bit RGB
                if preview_only and not (_is_tiff or _is_png):
                    cv_img = None
                elif not (_is_tiff or _is_png):
                    # Only TIFF/PNG can carry >8-bit data through this path;
                    # for every other non-JPEG format (BMP, WEBP, GIF, ...)
                    # Pillow already decoded the file above, so probing with
                    # cv2.imread here would just decode the whole file a
                    # second time for nothing.
                    cv_img = None
                elif cv2 is None:
                    log.warning(
                        "OpenCV not installed, falling back to Pillow (may lose 16-bit depth)"
                    )
                    cv_img = None
                else:
                    # Use IMREAD_UNCHANGED to preserve bit depth
                    # Note: OpenCV loads as BGR by default
                    cv_img = cv2.imread(str(load_filepath), cv2.IMREAD_UNCHANGED)

                # Robust validation: cv2.imread can return None or an empty/invalid array
                cv_img_valid = (
                    cv_img is not None
                    and isinstance(cv_img, np.ndarray)
                    and cv_img.size > 0
                )

                # Read EXIF orientation early (before float conversion) so we can
                # apply it to the PIL image on the 8-bit path — rotating uint8 is
                # ~5x faster than rotating float32.
                orientation = get_exif_orientation(
                    load_filepath, exif=loaded_original.getexif()
                )

                if cv_img_valid and cv_img.dtype == np.uint16:
                    loaded_bit_depth = 16
                    # Normalize 0-65535 -> 0.0-1.0
                    arr = cv_img.astype(np.float32) / 65535.0

                    # Handle channels
                    if len(arr.shape) == 2:
                        # Grayscale -> RGB
                        arr = np.stack((arr,) * 3, axis=-1)
                    elif len(arr.shape) == 3 and arr.shape[2] == 3:
                        # BGR -> RGB (OpenCV default)
                        # Note: If IMREAD_UNCHANGED loads a TIFF, it *might* be RGB depending on backend (libtiff).
                        # But consistently OpenCV uses BGR layout for 3-channel images.
                        # Let's verify by assuming BGR and swapping.
                        arr = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
                    elif len(arr.shape) == 3 and arr.shape[2] == 4:
                        # 16-bit RGBA TIFF/PNG: keep the 16-bit color and drop
                        # alpha, as the 8-bit Pillow path's convert("RGB") does,
                        # instead of falling back and losing the bit depth.
                        arr = np.ascontiguousarray(
                            cv2.cvtColor(arr, cv2.COLOR_BGRA2RGB)
                        )
                    else:
                        # Invalid channel count, fall back to Pillow
                        cv_img_valid = False
                        loaded_bit_depth = 8
                        # For fallback 8-bit from bad CV2, orient PIL first then convert
                        if orientation > 1:
                            loaded_original = ImageOps.exif_transpose(loaded_original)
                        rgb = loaded_original.convert("RGB")
                        arr = np.array(rgb).astype(np.float32) / 255.0
                        float_image_orientation_applied = orientation > 1
                        log.warning(
                            "OpenCV loaded unexpected channel count, falling back to Pillow: %s",
                            load_filepath,
                        )

                    loaded_float_image = arr
                    if loaded_bit_depth == 16:
                        log.info("Loaded 16-bit image via OpenCV: %s", load_filepath)
                    else:
                        log.info(
                            "Loaded 8-bit image via Pillow (OpenCV fallback): %s",
                            load_filepath,
                        )
                elif (
                    cv_img_valid
                    and cv_img.dtype == np.uint8
                    and cv_img.ndim == 3
                    and cv_img.shape[2] == 3
                ):
                    # cv2 already decoded a usable 8-bit RGB image (probing
                    # for 16-bit TIFF/PNG data above) -- reuse those pixels
                    # instead of decoding the same file again via Pillow.
                    loaded_bit_depth = 8
                    # Apply EXIF orientation on PIL image so loaded_original
                    # matches the 8-bit Pillow fallback's behavior.
                    if orientation > 1:
                        loaded_original = ImageOps.exif_transpose(loaded_original)
                        float_image_orientation_applied = True
                    if not preview_only:
                        rgb_arr = cv2.cvtColor(cv_img, cv2.COLOR_BGR2RGB)
                        if orientation > 1:
                            rgb_arr = np.ascontiguousarray(
                                apply_orientation_to_np(rgb_arr, orientation)
                            )
                        loaded_float_image = rgb_arr.astype(np.float32)
                        loaded_float_image *= np.float32(1.0 / 255.0)
                    log.info("Loaded 8-bit image via OpenCV: %s", load_filepath)
                else:
                    # Fallback to Pillow logic for 8-bit or if OpenCV failed/returned unexpected channels
                    loaded_bit_depth = 8
                    # Apply EXIF orientation on PIL image BEFORE float conversion.
                    # Rotating uint8 PIL is ~5x faster than rotating float32 numpy.
                    if orientation > 1:
                        loaded_original = ImageOps.exif_transpose(loaded_original)
                        float_image_orientation_applied = True
                    if not preview_only:
                        rgb = loaded_original.convert("RGB")
                        # In-place multiply avoids a second full-size float
                        # allocation (~40% faster than astype + divide at 20MP).
                        loaded_float_image = np.asarray(rgb).astype(np.float32)
                        loaded_float_image *= np.float32(1.0 / 255.0)
                    log.info("Loaded 8-bit image via Pillow: %s", load_filepath)
            if _debug:
                t_float = time.perf_counter()

            # --- Apply EXIF Orientation ---
            # For 16-bit CV2 path, orientation was not applied during float
            # conversion, so apply it to the numpy array now.
            # For 8-bit PIL path and 8-bit CV2 path, float_image is already
            # oriented (float_image_orientation_applied is set to True).
            if orientation > 1:
                if float_image_orientation_applied:
                    log.debug(
                        "EXIF orientation %d already applied during PIL load: %s",
                        orientation,
                        load_filepath,
                    )
                else:
                    log.info(
                        "Applying EXIF orientation %d to float buffer (CV2 path): %s",
                        orientation,
                        load_filepath,
                    )
                    loaded_original = ImageOps.exif_transpose(loaded_original)
                    if loaded_float_image is not None:
                        loaded_float_image = apply_orientation_to_np(
                            loaded_float_image, orientation
                        )
            if _debug:
                t_orient = time.perf_counter()

            # --- Create Source-Space Float Preview ---
            # Prefetch buffers have already received the display-only ICC or
            # saturation transform. Applying edits to those cooked pixels would
            # make quick renders disagree with full-resolution refinement and
            # export. Always derive the editor master from the oriented source,
            # then apply display correction only after edits are rendered.
            if cached_preview is not None:
                log.debug("Ignoring display-corrected cache buffer for editor master")

            def build_loaded_float_preview(
                preview_box: Tuple[int, int],
            ) -> np.ndarray:
                if (
                    loaded_bit_depth == 16
                    and loaded_float_image is not None
                    and cv2 is not None
                ):
                    h, w = loaded_float_image.shape[:2]
                    scale = fit_scale_in_box(w, h, preview_box)
                    if scale < 1.0:
                        return np.ascontiguousarray(
                            cv2.resize(
                                loaded_float_image,
                                (max(1, round(w * scale)), max(1, round(h * scale))),
                                interpolation=cv2.INTER_AREA,
                            ),
                            dtype=np.float32,
                        )
                    return np.array(
                        loaded_float_image,
                        dtype=np.float32,
                        copy=True,
                        order="C",
                    )

                # The JPEG fast path already has oriented source pixels as an
                # array; cv2.resize avoids a second Pillow conversion.
                if jpeg_arr is not None and cv2 is not None:
                    h, w = jpeg_arr.shape[:2]
                    scale = fit_scale_in_box(w, h, preview_box)
                    if scale < 1.0:
                        # round(), not int(): truncation skews the preview
                        # master's aspect ratio relative to full-res refinement.
                        preview_u8 = cv2.resize(
                            jpeg_arr,
                            (max(1, round(w * scale)), max(1, round(h * scale))),
                            interpolation=cv2.INTER_AREA,
                        )
                    else:
                        preview_u8 = jpeg_arr
                else:
                    thumb = loaded_original.copy()
                    thumb.thumbnail(preview_box)
                    preview_u8 = np.asarray(thumb.convert("RGB"), dtype=np.uint8)

                preview = preview_u8.astype(np.float32)
                preview *= np.float32(1.0 / 255.0)
                return preview

            loaded_curve = None
            if loaded_scene_look is None:
                loaded_curve = curve_for_exif(
                    lambda: jpeg_meta_exif or loaded_original.getexif()
                )

            while True:
                with self._lock:
                    preview_box = self.preview_master_box
                    preview_generation = self._preview_master_generation
                loaded_float_preview = build_loaded_float_preview(preview_box)

                # Assign all state atomically under lock to prevent a race with
                # preview-box changes and preview workers. If the box changed
                # while the preview was built, retry against the latest box.
                with self._lock:
                    if preview_generation != self._preview_master_generation:
                        continue
                    self.photo_curve = loaded_curve
                    self.current_filepath = load_filepath
                    self.source_filepath = load_filepath
                    self.session_id = uuid.uuid4().hex
                    self._stack_sources_session_id = self.session_id
                    self.original_image = loaded_original
                    self.float_image = loaded_float_image
                    self.float_preview = loaded_float_preview
                    self.bit_depth = loaded_bit_depth
                    self._scene_look = loaded_scene_look
                    # Reset edits
                    self.current_edits = self._initial_edits()
                    self._edits_rev += 1
                    self._cached_preview = None
                    self._cached_rev = -1
                    # Pixel-derived caches are keyed on path + mtime, and a
                    # save restores the original mtime, so a same-path reload
                    # with new pixels would otherwise reuse stale blurs.
                    self._cached_detail_bands = None
                    self._cached_highlight_analysis = None
                    break

            # Preview pixels are derived after EXIF orientation was applied, so
            # they match the full-resolution source geometry.

            if _debug:
                t_preview = time.perf_counter()

            if _debug:
                t_end = time.perf_counter()
                log.debug(
                    "[LOAD_IMAGE] pil_open=%dms float_convert=%dms exif_orient=%dms preview=%dms total=%dms  %s",
                    int((t_pil - t0) * 1000),
                    int((t_float - t_pil) * 1000),
                    int((t_orient - t_float) * 1000),
                    int((t_preview - t_orient) * 1000),
                    int((t_end - t0) * 1000),
                    load_filepath.name,
                )
            return True
        except Exception as e:
            # We catch specific errors during the process if needed, but for general failure
            # we should cleanup and then RETURN FALSE so the caller (UI) knows what happened.
            # This matches the legacy contract (exceptions for programmer errors, False for runtime/IO failure)
            log.warning("Error loading image for editing: %s", e)
            with self._lock:
                self.original_image = None
                self.float_image = None
                self.float_preview = None
                self.current_filepath = None
                self.source_filepath = None
                self.session_id = None
                self._scene_look = None
                self.current_mtime = 0.0
                self._edits_rev += 1
                self._cached_preview = None
                self._cached_rev = -1
                self._cached_highlight_analysis = None
                self._cached_detail_bands = None
                self._mask_assets.clear()
                self._local_density_cache.clear()
                self._stack_sources = {}
                self._halo_results = {}
                self._depth_map = None
                self._stack_sources_session_id = None
            return False

    def _rotate_float_image(
        self, img_arr: np.ndarray, angle_deg: float, expand: bool = False
    ) -> np.ndarray:
        """Rotates a float32 RGB image, matching PIL's
        ``Image.rotate(angle_deg, resample=BICUBIC, expand=expand, fillcolor=0.0)``
        geometry (same output shape, content aligned to within a fraction of
        a pixel). Uses a single cv2.warpAffine over all channels at once when
        OpenCV is available (~3x faster than PIL's per-channel 'F' mode
        rotate + np.stack); falls back to the PIL per-channel path when
        OpenCV is not installed.
        """
        if abs(angle_deg) < 0.01:
            return img_arr

        cv2 = _get_cv2()
        h, w = img_arr.shape[:2]
        if expand:
            new_w, new_h = _expanded_canvas_size(w, h, angle_deg)
        else:
            new_w, new_h = w, h

        if cv2 is not None:
            # PIL rotates counterclockwise (for positive angle_deg) about the
            # image center in a coordinate system where pixel centers sit at
            # integer coordinates offset by 0.5; cv2.getRotationMatrix2D is
            # also counterclockwise for positive angles in image coordinates,
            # and matches PIL's geometry (empirically verified, see
            # imaging/editor.py Fix 2 rotate rewrite) when the center is
            # placed at ((w-1)/2, (h-1)/2).
            cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
            rot_matrix = cv2.getRotationMatrix2D((cx, cy), angle_deg, 1.0)
            if expand:
                rot_matrix[0, 2] += (new_w - w) / 2.0
                rot_matrix[1, 2] += (new_h - h) / 2.0
            return cv2.warpAffine(
                img_arr,
                rot_matrix,
                (new_w, new_h),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=0,
            )

        # Fallback: PIL 'F' mode per-channel rotation when OpenCV is unavailable.
        c = img_arr.shape[2]
        channels = []
        for i in range(c):
            # Convert channel to PIL Float image
            im_c = Image.fromarray(img_arr[:, :, i], mode="F")
            # Rotate
            rot_c = im_c.rotate(
                angle_deg,
                resample=Image.Resampling.BICUBIC,
                expand=expand,
                fillcolor=0.0,
            )
            channels.append(rot_c)

        # Merge back (all channels rotated to same size)
        return np.stack([np.array(ch) for ch in channels], axis=-1)

    def _apply_edits(
        self,
        img_arr: np.ndarray,
        edits: Optional[Dict[str, Any]] = None,
        *,
        for_export: bool = False,
        levels_soft_knee_override: Optional[bool] = None,
        mask_assets_override: Optional[Dict[str, "MaskData"]] = None,
        cache_override: Optional["LayerDensityCache"] = None,
        stack_sources_override: Optional[Dict[str, StackSource]] = None,
        halo_results_override: Optional[Dict[str, HaloResult]] = None,
        depth_map_override: Any = _LIVE_DEPTH_MAP,
        cache_context: Optional[dict] = None,
        update_highlight_state: bool = True,
        downscale_long_edge: Optional[int] = None,
        detail_source_scale: float = 1.0,
        protect_input: bool = False,
        cancel_check: Optional[Callable[[], bool]] = None,
        source_exact_u8: bool = False,
        scene_look: Any = _LIVE_SCENE_LOOK,
    ) -> np.ndarray:
        """Applies all current edits to the provided float32 numpy array.
        Returns float32 array (H, W, 3).

        ``update_highlight_state`` controls whether non-export renders publish
        highlight telemetry for the live clipping indicator. Analysis callers
        should disable it when rendering downsampled scratch buffers.

        ``downscale_long_edge`` resizes the array down to the given long edge
        AFTER geometry (rotation/crop) but BEFORE tonal edits. Display-only
        renders use it so a full-resolution master is not processed at 20MP
        when the screen can only show a fraction of that.

        ``detail_source_scale`` is the input buffer's pixel scale relative to
        the full-resolution source. Geometry is scale-equivariant, so combining
        this with the actual post-geometry downscale keeps detail blur radii in
        the same physical image space for crop and rotation as well as full-frame
        previews.

        ``protect_input`` lets callers pass a shared buffer (e.g.
        ``self.float_image``) without copying it first: after geometry and
        downscale, the working array is copied only if it still shares memory
        with ``img_arr``. Cropping then copies just the cropped region instead
        of the whole master, and a downscale already produced fresh memory.

        ``cancel_check`` is reserved for discardable display renders. It is
        sampled between expensive stages so idle refinement can yield when a
        newer edit revision arrives. Export callers never pass it.

        ``mask_assets_override`` / ``cache_override`` supply the dodge & burn
        stroke masks and their raster cache (export snapshots); by default the
        live ``_mask_assets`` and the preview-thread cache are used.
        ``stack_sources_override`` likewise supplies the registered stack
        inputs for stack layers (default: the live ``_stack_sources``), and
        ``halo_results_override`` the halo layers' corrected pixels (default:
        the live ``_halo_results``).  ``depth_map_override`` is the estimated
        depth for depth layers (default: the live ``_depth_map``); an explicit
        None means "no depth map", so an export whose map could not be
        computed never falls back to the live editor's, which may belong to
        another photo by then.

        ``scene_look`` (default: the live session's) marks img_arr as a RAW
        scene develop: linear light that white balance and exposure act on
        before the look renders it to display light (raw_look.py). Stack
        paint and halo layers composite display pixels, so they are skipped
        on scene data. Exports pass the look from their snapshot.
        """
        cv2 = _get_cv2()
        if edits is None:
            edits = self.current_edits
        if scene_look is _LIVE_SCENE_LOOK:
            scene_look = self._scene_look
        tone_curve_version = self.tone_curve_version(edits)
        use_levels_soft_knee = (
            self.levels_soft_knee
            if levels_soft_knee_override is None
            else bool(levels_soft_knee_override)
        )
        debug_enabled = log.isEnabledFor(logging.DEBUG)
        debug_t0 = time.perf_counter() if debug_enabled else None
        debug_stage_marks: list[tuple[str, float]] | None = (
            [] if debug_enabled else None
        )

        def _mark(stage: str) -> None:
            if debug_stage_marks is not None:
                debug_stage_marks.append((stage, time.perf_counter()))

        def _check_cancelled() -> None:
            if cancel_check is not None and cancel_check():
                raise EditRenderCancelled

        def _cancellable_rows(
            operation, source: np.ndarray, *, parallel_export: bool = False
        ) -> np.ndarray:
            if (
                parallel_export
                and for_export
                and cancel_check is None
                and source.shape[0] * source.shape[1] >= _EXPORT_PARALLEL_MIN_PIXELS
            ):
                return _apply_in_parallel_bands(operation, source)
            if (
                not for_export
                and _PREVIEW_BAND_WORKERS > 1
                and source.shape[0] * source.shape[1] >= _PREVIEW_PARALLEL_MIN_PIXELS
            ):
                return _apply_in_preview_bands(operation, source, _check_cancelled)
            if cancel_check is None or source.shape[0] < 8:
                return operation(source)
            output = np.empty_like(source)
            band_height = max(1, math.ceil(source.shape[0] / 8))
            for top in range(0, source.shape[0], band_height):
                _check_cancelled()
                bottom = min(source.shape[0], top + band_height)
                output[top:bottom] = operation(source[top:bottom])
            _check_cancelled()
            return output

        # Alias
        arr = img_arr

        # True while every value is still an exact 8-bit code (k/255): an 8-bit
        # source (``source_exact_u8`` from the caller, or a uint8/PIL input)
        # that has only been through lossless geometry. Lets the linear
        # conversion use the exact 256-entry path. Straighten and resize
        # interpolate, so they clear it.
        exact_u8 = bool(source_exact_u8) or isinstance(arr, Image.Image)
        if isinstance(arr, np.ndarray) and arr.dtype == np.uint8:
            exact_u8 = True

        # ENSURE we are working with a float32 numpy array
        if isinstance(arr, Image.Image):
            arr = np.array(arr.convert("RGB")).astype(np.float32) / 255.0
        else:
            if not isinstance(arr, np.ndarray):
                arr = np.asarray(arr)
            if arr.dtype == np.uint8:
                arr = arr.astype(np.float32) / 255.0
            elif arr.dtype == np.uint16:
                arr = arr.astype(np.float32) / 65535.0
            else:
                arr = arr.astype(np.float32, copy=False)
        mask_base_shape = arr.shape[:2]

        # 0. Stack paint: blend painted focus-stack input pixels into the base
        # image before any geometry, so they get exactly the same geometry,
        # global and local edits as the rest of the photo. Returns a fresh
        # array when it paints anything, so a shared input is never written.
        stack_ident: Optional[tuple] = None
        if stack_layers(edits) and scene_look is None:
            stack_masks = (
                mask_assets_override
                if mask_assets_override is not None
                else self._mask_assets
            )
            stack_sources = (
                stack_sources_override
                if stack_sources_override is not None
                else self._stack_sources
            )
            arr, stack_painted = composite_stack_layers(
                arr,
                edits,
                stack_masks,
                stack_sources,
                (
                    cache_override
                    if cache_override is not None
                    else self._local_density_cache
                ),
            )
            if stack_painted:
                exact_u8 = False
                stack_ident = stack_identity(edits, stack_masks, stack_sources)
            _mark("stack_paint")

        # 0b. Halo removal: blend the cached corrections the same way (base
        # space, before geometry). Computing them is the controller's job.
        if halo_layers(edits) and scene_look is None:
            halo_results = (
                halo_results_override
                if halo_results_override is not None
                else self._halo_results
            )
            arr, halo_painted = composite_halo_layers(arr, edits, halo_results)
            if halo_painted:
                exact_u8 = False
                stack_ident = (stack_ident or ()) + (
                    ("halo", halo_identity(edits, halo_results)),
                )
            _mark("halo_fix")

        # NOTE: For UI analysis, we want to capture the state AFTER White Balance and Exposure
        # but BEFORE Highlights/Shadows/ToneMapping, so the indicators reflect the
        # "available headroom" and "current clipping" accurately for the recovery tools.

        # 1. Rotation (90 degree steps)
        # np.rot90 rotates 90 degrees CCW k times.
        rotation = edits.get("rotation", 0)
        k = (rotation // 90) % 4
        if k > 0:
            # np.rot90 rotates first two axes by default (rows, cols)
            arr = np.rot90(arr, k=k)

        # 2. Straighten (Free Rotation)
        straighten_angle = float(edits.get("straighten_angle", 0.0))

        # Effective crop selection in source space (post-90, pre-straighten).
        # A full-frame box selects everything, so it gets the same fill-free
        # autocrop geometry as "no crop" — rotate-only commits must not keep
        # the whole expanded canvas with its four black wedges.
        crop_box_vals: Optional[tuple] = None
        crop_box_edit = edits.get("crop_box")
        if crop_box_edit:
            try:
                if len(crop_box_edit) == 4:
                    crop_box_vals = tuple(float(v) for v in crop_box_edit)
            except (TypeError, ValueError):
                crop_box_vals = None
            if crop_box_vals == (0.0, 0.0, 1000.0, 1000.0):
                crop_box_vals = None

        # Straighten is authoritative pixel geometry for both preview and
        # export. During an active crop drag QML rotates the deliberately
        # frozen pre-drag source for responsiveness; once that source is
        # released, QML resets to zero and this baked geometry is displayed.
        apply_rotation = abs(straighten_angle) > 0.001

        # Capture dimensions after 90-degree rotation and before free rotation.
        orig_h, orig_w = arr.shape[:2]

        if apply_rotation:
            # Use the float rotation helper
            # If we have crop box, we manually crop later.
            # If no crop box, we might auto-crop (remove wedges).
            # For floating point, standard 'expand' rotation + manual crop is best.

            # Calculate auto-crop parameters BEFORE rotation if needed
            crop_rect = None
            if crop_box_vals is None:
                h, w = arr.shape[:2]
                # Normalize angle for helper (helper expects radians, handles quadrants but ensuring positive can help)
                angle_rad = math.radians(straighten_angle)
                # Helper logic for crop size
                cw, ch = _rotated_rect_with_max_area(w, h, angle_rad)
                crop_rect = (cw, ch)

            # Perform rotation (Expanded)
            arr = self._rotate_float_image(arr, -straighten_angle, expand=True)
            exact_u8 = False

            # Apply Auto-Crop if calculated
            if crop_rect:
                cw, ch = crop_rect
                rh, rw = arr.shape[:2]
                left, top, right, bottom = _autocrop_canvas_rect(
                    cw, ch, rw, rh, straighten_angle
                )
                arr = arr[top:bottom, left:right, :]

        # 3. Crop
        if crop_box_vals is not None:
            # The crop_box is in 0-1000 normalized coordinates relative to the
            # image after 90-degree rotation, but before free straighten. If
            # straighten uses expand=True, transform that box onto the expanded
            # canvas before slicing.
            if apply_rotation and abs(straighten_angle) > 0.001:
                new_h, new_w = arr.shape[:2]
                left, t, r, b = _crop_box_canvas_rect(
                    crop_box_vals, orig_w, orig_h, straighten_angle, new_w, new_h
                )
            else:
                # No rotation - use current dimensions directly
                h, w = arr.shape[:2]
                left = int(round(crop_box_vals[0] * w / 1000))
                t = int(round(crop_box_vals[1] * h / 1000))
                r = int(round(crop_box_vals[2] * w / 1000))
                b = int(round(crop_box_vals[3] * h / 1000))

                left = max(0, left)
                t = max(0, t)
                r = min(w, r)
                b = min(h, b)

            if r > left and b > t:
                arr = arr[t:b, left:r, :]

        # Only when geometry did something: this runs for every preview
        # frame, and "src == out, no crop, angle 0" said nothing each time.
        if debug_enabled and (
            crop_box_vals is not None
            or apply_rotation
            or (arr.shape[1], arr.shape[0]) != (orig_w, orig_h)
        ):
            log.debug(
                "geometry: src=%dx%d crop_box=%s angle=%.3f for_export=%s out=%dx%d",
                orig_w,
                orig_h,
                crop_box_vals,
                straighten_angle,
                for_export,
                arr.shape[1],
                arr.shape[0],
            )

        _mark("geometry")
        _check_cancelled()

        # 4. Display-size downscale (display-only renders)
        # Tonal edits below are per-pixel, so applying them to an INTER_AREA
        # downscale of the cropped master is visually equivalent to rendering
        # at full resolution and letting the GPU scale it down — and several
        # times cheaper.
        detail_render_scale = max(0.0, min(float(detail_source_scale), 1.0))
        if downscale_long_edge and cv2 is not None:
            h, w = arr.shape[:2]
            long_edge = max(h, w)
            if long_edge > downscale_long_edge:
                scale = downscale_long_edge / long_edge
                new_w = max(1, round(w * scale))
                new_h = max(1, round(h * scale))
                arr = cv2.resize(arr, (new_w, new_h), interpolation=cv2.INTER_AREA)
                exact_u8 = False
                # Use the realized pixel ratio after rounding, not merely the
                # requested long-edge ratio.
                detail_render_scale *= min(new_w / w, new_h / h)

        _mark("downscale")
        _check_cancelled()

        # Dodge & burn: per-pixel recipe deltas at this render's resolution.
        # Each stage below renders globally first; stages a layer touches are
        # then re-rendered over the painted bounding box with per-pixel values.
        local = None
        if effective_layers(edits):
            mask_point_transform = np.diag(
                [arr.shape[1], arr.shape[0], 1.0]
            ) @ geometry_normalized_affine(edits, mask_base_shape)
            local = build_local_adjustments(
                edits,
                (
                    mask_assets_override
                    if mask_assets_override is not None
                    else self._mask_assets
                ),
                arr.shape[:2],
                (
                    cache_override
                    if cache_override is not None
                    else self._local_density_cache
                ),
                base_shape=mask_base_shape,
                point_transform=mask_point_transform,
                depth_map=(
                    self._depth_map
                    if depth_map_override is _LIVE_DEPTH_MAP
                    else depth_map_override
                ),
            )
            _mark("local_masks")

        # A scene develop always goes through the linear block: its look is
        # applied there, and its pixels are not display values.
        _skip_linear = scene_look is None and self._edits_skip_linear(edits)

        # Detach from a shared input buffer before any tonal op can touch it.
        # Everything below either reassigns or mutates `arr` in place (vignette,
        # the caller's final in-place clip), so from here on the array must be
        # private memory when the caller didn't pass a copy. may_share_memory
        # is a cheap bounds check; a false positive just costs the copy the
        # caller would otherwise have made up front. The linear path needs no
        # copy: its first step (sRGB -> linear) writes a fresh array before
        # anything is modified, so copying here would only add a full-size
        # allocation.
        if protect_input and _skip_linear and np.may_share_memory(arr, img_arr):
            arr = arr.copy()

        # 5. Conversion to Linear Light
        # Cache sRGB u8 BEFORE linearization for accurate JPEG clipping detection.
        # JPEG clipping happens in sRGB after gamma/quantization, so we need the
        # original sRGB values to detect flat-top clipping correctly.
        # MOVED to after WB/Exposure so indicators reflect current pipeline state.

        # --- Skip linear round-trip optimization ---
        # When only sRGB-space edits are active (levels, brightness, contrast,
        # saturation, vibrance, vignette), the sRGB→Linear→sRGB conversion is a
        # no-op that costs ~3.5s on large images (and ~120ms per preview
        # render). Skip it entirely. Previews still need the highlight
        # telemetry for the live clipping indicators, which the skip branch
        # computes from a 4x-strided view below. (_skip_linear is computed
        # above, before the protect_input check.)

        if _skip_linear and not for_export:
            upstream_hash, upstream_frozen = self._get_upstream_edits_hash(
                edits, stack_ident
            )
            analysis_state = None
            with self._lock:
                cached_dict = (
                    cache_context.get("highlight_analysis")
                    if cache_context is not None
                    else self._cached_highlight_analysis
                )
                if (
                    cached_dict
                    and cached_dict["hash"] == upstream_hash
                    and cached_dict["frozen"] == upstream_frozen
                ):
                    analysis_state = cached_dict["state"]

            if analysis_state is None:
                arr_stride = arr[::4, ::4, :]
                if cv2 is not None:
                    srgb_u8_stride = cv2.convertScaleAbs(arr_stride, alpha=255.0)
                else:
                    srgb_u8_stride = (np.clip(arr_stride, 0.0, 1.0) * 255).astype(
                        np.uint8
                    )
                # With no WB/exposure active (guaranteed by _edits_skip_linear)
                # the pre-exposure and current linear states are identical.
                linear_stride = _srgb_to_linear_fast(arr_stride)
                analysis_state = _analyze_highlight_state(
                    linear_stride,
                    srgb_u8=srgb_u8_stride,
                    pre_exposure_linear=linear_stride,
                )
                with self._lock:
                    entry = {
                        "hash": upstream_hash,
                        "frozen": upstream_frozen,
                        "state": analysis_state,
                        "measured_shape": arr.shape[:2],
                    }
                    if cache_context is not None:
                        cache_context["highlight_analysis"] = entry
                    else:
                        self._cached_highlight_analysis = entry

            if update_highlight_state:
                with self._lock:
                    self._last_highlight_state = analysis_state

            _mark("skip_linear")
            _check_cancelled()

        if not _skip_linear:
            # The clipping/headroom analysis only feeds the editor's UI
            # indicators, so exports skip it.
            highlights = float(edits.get("highlights", 0.0))
            shadows = float(edits.get("shadows", 0.0))
            should_analyze = not for_export

            arr_stride = None
            srgb_u8_stride = None
            analysis_state = None

            if should_analyze and scene_look is None:
                # Capture strided view for analysis (a scene develop has no
                # source clipping to detect: nothing in it is clipped)
                arr_stride = arr[::4, ::4, :]
                if cv2 is not None:
                    # cv2.convertScaleAbs is very fast for saturation casting [0,1]*255 to uint8
                    srgb_u8_stride = cv2.convertScaleAbs(arr_stride, alpha=255.0)
                else:
                    srgb_u8_stride = (np.clip(arr_stride, 0.0, 1.0) * 255).astype(
                        np.uint8
                    )

            # Base image data is always in [0, 1], so the clamped LUT version
            # is safe here; headroom (>1.0) only appears later, in linear space.
            # Exact 8-bit data takes the 256-entry path: same values, several
            # times faster on full-resolution exports.
            # The exact path is two OpenCV calls that thread themselves; only
            # the general table lookup gains from row bands on an export.
            by = edits.get("white_balance_by", 0.0) * 0.5
            mg = edits.get("white_balance_mg", 0.0) * 0.5
            wb_gains = None
            if abs(by) > 0.001 or abs(mg) > 0.001:
                wb_gains = _normalized_wb_gains(by, mg)
            # A camera JPG is balanced through the camera's tone curve, which
            # a scene develop (scene light already) does not have.
            wb_curve = curve_of(edits) if scene_look is None else None
            if scene_look is None:
                if wb_gains is not None and wb_curve is not None:
                    # Step 6 is part of this decode: both are per-channel
                    # functions of the sRGB value.
                    decode = balancing_decoder(edits, wb_gains, exact_u8=exact_u8)
                    wb_gains = None
                elif exact_u8:
                    decode = _srgb_u8_exact_to_linear
                else:
                    decode = _srgb_to_linear_fast
                arr = _cancellable_rows(decode, arr, parallel_export=not exact_u8)
            elif np.may_share_memory(arr, img_arr) and protect_input:
                # Already linear; white balance below scales it in place.
                arr = arr.copy()
            _mark("linear_convert")
            _check_cancelled()

            # 6. White Balance (Multipliers in Linear Space)
            if wb_gains is not None:
                r_gain, g_gain, b_gain = wb_gains
                arr[:, :, 0] *= r_gain
                arr[:, :, 1] *= g_gain
                arr[:, :, 2] *= b_gain

            # --- Analyzed Highlight State (Post-WB, Pre-Exposure) ---
            # Capture pre-exposure linear state for "True Headroom" calculation
            pre_exposure_linear_stride = None
            if should_analyze:
                pre_exposure_linear_stride = arr[::4, ::4, :]

            # 7. Exposure (Linear Gain for True Headroom)
            exposure = edits.get("exposure", 0.0)
            if abs(exposure) > 0.001:
                # EV units: 2^exposure
                gain = 2.0**exposure
                arr = arr * gain

            # --- Analyzed Highlight State (Post-Exposure, Pre-Recovery) ---
            # We do this UNCONDITIONALLY for display so UI indicators are live.
            # We use the current linear array 'arr' which now includes WB and Exposure.
            # We pass srgb_u8=None to force using linear thresholds on the current data (or pre-exposure data if passed).

            if should_analyze:
                # Check cache for analysis state to avoid expensive re-computation on downstream edits
                upstream_hash, upstream_frozen = self._get_upstream_edits_hash(
                    edits, stack_ident
                )

                cached_analysis = None
                cached_analysis_shape = None
                with self._lock:
                    cached_dict = (
                        cache_context.get("highlight_analysis")
                        if cache_context is not None
                        else self._cached_highlight_analysis
                    )
                    if (
                        cached_dict
                        and cached_dict["hash"] == upstream_hash
                        and cached_dict["frozen"] == upstream_frozen
                    ):
                        cached_analysis = cached_dict["state"]
                        cached_analysis_shape = cached_dict.get("measured_shape")

                if cached_analysis:
                    analysis_state = cached_analysis
                else:
                    # Use strided views for speed (re-stride linear if it changed, but usually we just want current)
                    arr_linear_stride = arr[::4, ::4, :]
                    if scene_look is not None:
                        # Measure in display light, where the look puts
                        # display white at 1.0 and keeps what is above it.
                        arr_linear_stride = compress_gamut(
                            scene_look.apply(arr_linear_stride)
                        )
                        pre_exposure_linear_stride = compress_gamut(
                            scene_look.apply(pre_exposure_linear_stride)
                        )
                    # Pass the srgb_u8_stride captured BEFORE linearization for true JPEG clipping detection
                    # Pass pre_exposure_linear_stride to measure "True Headroom" before exposure boost
                    # arr_linear_stride is "Current State" (Post-WB, Post-Exposure)
                    analysis_state = _analyze_highlight_state(
                        arr_linear_stride,
                        srgb_u8=srgb_u8_stride,  # Source (Pre-Edit) State
                        pre_exposure_linear=pre_exposure_linear_stride,
                    )
                    if scene_look is not None:
                        # Light above display white in a scene develop is
                        # headroom the RAW kept, not source clipping.
                        analysis_state = {
                            **analysis_state,
                            "clipped_pct": 0.0,
                            "source_clipped_pct": 0.0,
                        }

                    cached_analysis_shape = arr.shape[:2]
                    with self._lock:
                        entry = {
                            "hash": upstream_hash,
                            "frozen": upstream_frozen,
                            "state": analysis_state,
                            "measured_shape": cached_analysis_shape,
                        }
                        if cache_context is not None:
                            cache_context["highlight_analysis"] = entry
                        else:
                            self._cached_highlight_analysis = entry

            if not for_export and update_highlight_state:
                with self._lock:
                    self._last_highlight_state = analysis_state

            # 6-7 (local). WB and exposure are pure gains, so painted pixels
            # just take the ratio to the global gain (WB in scene light, as
            # above). Applied after the highlight analysis so its cache stays
            # valid across strokes.
            if local is not None and local.has_any(LOCAL_GAIN_KEYS):
                apply_local_gains(arr, edits, local, wb_curve)

            shadows_slider = shadows  # before the RAW boost below
            # 7b. RAW scene develop: the look turns scene light into display
            # light like the camera JPG, keeping what is above display white
            # for Highlights. Colours outside sRGB (a negative channel) are
            # pulled toward their own luminance, keeping hue and brightness.
            if scene_look is not None:
                arr = _cancellable_rows(
                    lambda band: compress_gamut(scene_look.apply(band)),
                    arr,
                    parallel_export=True,
                )
                _mark("scene_look")
                if shadows > 0.0:
                    shadows *= _SCENE_SHADOWS_BOOST

            # 8. Shadows, then Highlights (edge-aware local tone mapping).
            #
            # Both depend on each pixel's own brightness, so painted layers
            # re-render their region per pixel: keep the ROI's input from
            # before the first stage the layers touch.
            local_shadows = local is not None and "shadows" in local.maps
            local_highlights = local is not None and "highlights" in local.maps
            local_tone_in = arr[local.roi].copy() if local_shadows else None

            arr = self._apply_shadows_linear(arr, shadows)
            if local_highlights and local_tone_in is None:
                local_tone_in = arr[local.roi].copy()

            highlights_active = abs(highlights) > 0.001 or local_highlights
            if highlights_active:
                # The base layer is solved over the whole frame, so a painted
                # region sees the same regions (and no seam at its edge).
                if scene_look is not None:
                    hl_scene = raw_highlights.analyze(arr, scene_look)
                    arr = raw_highlights.apply(arr, highlights, hl_scene)
                else:
                    hl_p, hl_base, hl_headroom = compute_highlight_base(arr)
                    if abs(highlights) > 0.001:
                        arr = apply_highlight_tone(
                            arr, highlights, hl_base, hl_headroom, p=hl_p
                        )
                    del hl_p

            if local_tone_in is not None:
                region = local_tone_in
                if local_shadows:
                    painted_shadows = local.value("shadows", shadows_slider)
                    if scene_look is not None:
                        # Same boost as the global slider for values that lift.
                        painted_shadows = np.where(
                            painted_shadows > 0.0,
                            painted_shadows * _SCENE_SHADOWS_BOOST,
                            painted_shadows,
                        )
                    region = apply_local_shadows(region, painted_shadows)
                if highlights_active and scene_look is not None:
                    region = raw_highlights.apply(
                        region,
                        local.value("highlights", highlights),
                        hl_scene,
                        hl_scene.base[local.roi],
                    )
                elif highlights_active:
                    region = apply_highlight_tone(
                        region,
                        local.value("highlights", highlights),
                        hl_base[local.roi],
                        hl_headroom,
                    )
                arr[local.roi] = region

            _mark("linear_tone")
            _check_cancelled()

            # 9-11. Clarity / Texture / Sharpness (Unified Pyramid Detail Bands)
            #
            # Uses a hierarchical luma-only pyramid decomposition to avoid:
            # - Triple-amplifying the same edges (halo stacking)
            # - Chroma artifacts from RGB high-pass
            # - Incorrect midtone mask on HDR/linear values >1.0
            #
            # Bands:
            #   D_clarity = Y - Y20    (coarse local contrast)
            #   D_texture = Y3 - Y20   (mid-frequency detail)
            #   D_sharp   = Y1 - Y3    (fine detail)
            #
            clarity = edits.get("clarity", 0.0)
            texture = edits.get("texture", 0.0)
            sharpness = edits.get("sharpness", 0.0)

            if abs(clarity) > 0.001 or abs(texture) > 0.001 or abs(sharpness) > 0.001:
                # Ensure float32 to avoid memory bloat from float64 upcast
                arr = arr.astype(np.float32, copy=False)

                # Current exposure gain (for scaling cached blurs)
                current_exp_gain = 2.0 ** edits.get("exposure", 0.0)

                # Compute linear luminance (Rec.709 coefficients)
                Y = arr @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

                # Determine which blurs we need based on active sliders
                need_Y20 = abs(clarity) > 0.001 or abs(texture) > 0.001
                need_Y3 = abs(texture) > 0.001 or abs(sharpness) > 0.001
                need_Y1 = abs(sharpness) > 0.001

                # Check cache for detail bands (hash + frozen tuple verification)
                detail_hash, detail_frozen = self._get_detail_upstream_hash(edits)
                if local is not None and local.linear_identity:
                    # Painted WB/exposure/shadows change the detail input.
                    detail_frozen = detail_frozen + (local.linear_identity,)
                    detail_hash = hash(detail_frozen)
                if stack_ident:
                    # Painted stack-input pixels change the detail input.
                    detail_frozen = detail_frozen + (("stack", stack_ident),)
                    detail_hash = hash(detail_frozen)
                if scene_look is not None:
                    # The look sits between exposure and the detail bands and
                    # is not linear, so scaling cached blurs by the exposure
                    # gain would be wrong: blurs are kept per exposure.
                    detail_frozen = detail_frozen + (
                        ("scene", round(float(edits.get("exposure", 0.0)), 4)),
                        scene_look.identity_key(),
                    )
                    detail_hash = hash(detail_frozen)
                detail_scale_key = round(detail_render_scale, 8)
                Y20_cached = Y3_cached = Y1_cached = None
                cache_hit = False
                cached_exp_gain = 1.0
                # Identity of each cached band: the conditions it was blurred
                # under. The cache key (detail_frozen) deliberately excludes
                # exposure, highlights and shadows so blurs survive a drag, so
                # those are what a band's identity has to carry.
                cached_band_ids: Dict[str, Any] = {}
                blur_id = (
                    detail_scale_key,
                    round(float(current_exp_gain), 9),
                    round(float(edits.get("highlights", 0.0)), 6),
                    round(float(edits.get("shadows", 0.0)), 6),
                )

                with self._lock:
                    cached = (
                        cache_context.get("detail_bands")
                        if cache_context is not None
                        else self._cached_detail_bands
                    )
                    # Verify both hash AND frozen values to avoid collisions
                    if (
                        cached
                        and cached.get("hash") == detail_hash
                        and cached.get("frozen") == detail_frozen
                        and cached.get("detail_scale") == detail_scale_key
                    ):
                        Y20_cached = cached.get("Y20")
                        Y3_cached = cached.get("Y3")
                        Y1_cached = cached.get("Y1")
                        cached_exp_gain = cached.get("exp_gain", 1.0)
                        cached_band_ids = dict(cached.get("band_ids") or {})
                        cache_hit = True

                        # Validate cached array shapes match current Y dimensions
                        # This prevents reusing preview-resolution blurs during export
                        y_shape = Y.shape
                        for cached_arr in (Y20_cached, Y3_cached, Y1_cached):
                            if cached_arr is not None and cached_arr.shape != y_shape:
                                # Shape mismatch - invalidate cache
                                Y20_cached = Y3_cached = Y1_cached = None
                                cached_band_ids = {}
                                cache_hit = False
                                break

                # Compute exposure scale factor for reusing cached blurs
                # blur(k*Y) = k*blur(Y) is exact only if Y scales linearly with exposure.
                # Since highlights/shadows recovery (step 8) is non-linear and sits between
                # exposure and detail bands, this scaling is APPROXIMATE when h/s is active.
                # The approximation is good enough for smooth 60fps dragging; exact render
                # happens when upstream params (WB/crop/rotate) change and cache invalidates.
                exp_scale = (
                    current_exp_gain / cached_exp_gain
                    if cache_hit and abs(cached_exp_gain) > 1e-9
                    else 1.0
                )

                # Safe extraction: use [..., 0] if 3D, else keep as-is (avoids squeeze() collapsing H/W)
                def _extract_2d(blur_result):
                    return blur_result[..., 0] if blur_result.ndim == 3 else blur_result

                # Get or compute each blur, tracking what we freshly computed
                Y_3d = Y[..., None]  # (H, W, 1) for blur function
                Y20 = Y3 = Y1 = None
                newly_computed = {"Y20": None, "Y3": None, "Y1": None}
                radius_scale = max(detail_render_scale, 0.001)

                if need_Y20:
                    if Y20_cached is not None:
                        Y20 = Y20_cached * exp_scale
                    else:
                        Y20 = _extract_2d(
                            _gaussian_blur_float(Y_3d, radius=20.0 * radius_scale)
                        )
                        newly_computed["Y20"] = Y20

                if need_Y3:
                    if Y3_cached is not None:
                        Y3 = Y3_cached * exp_scale
                    else:
                        Y3 = _extract_2d(
                            _gaussian_blur_float(Y_3d, radius=3.0 * radius_scale)
                        )
                        newly_computed["Y3"] = Y3

                if need_Y1:
                    if Y1_cached is not None:
                        Y1 = Y1_cached * exp_scale
                    else:
                        Y1 = _extract_2d(
                            _gaussian_blur_float(Y_3d, radius=1.0 * radius_scale)
                        )
                        newly_computed["Y1"] = Y1

                # Update cache if we computed any new blurs
                # Merge newly computed blurs with existing cached blurs (unscaled)
                if any(v is not None for v in newly_computed.values()):
                    with self._lock:
                        # Start with existing cached values (unscaled) or empty
                        if cache_hit:
                            new_cache = {
                                "hash": detail_hash,
                                "frozen": detail_frozen,
                                "detail_scale": detail_scale_key,
                                "exp_gain": cached_exp_gain,  # Keep original exp_gain for existing blurs
                                "band_ids": dict(cached_band_ids),
                                "Y20": Y20_cached,
                                "Y3": Y3_cached,
                                "Y1": Y1_cached,
                            }
                            # Add newly computed blurs (they're at current_exp_gain, need to rescale to cached_exp_gain)
                            rescale_to_cached = (
                                cached_exp_gain / current_exp_gain
                                if abs(current_exp_gain) > 1e-9
                                else 1.0
                            )
                            for key, val in newly_computed.items():
                                if val is not None:
                                    new_cache[key] = val * rescale_to_cached
                                    new_cache["band_ids"][key] = blur_id
                        else:
                            # Fresh cache at current exposure
                            new_cache = {
                                "hash": detail_hash,
                                "frozen": detail_frozen,
                                "detail_scale": detail_scale_key,
                                "exp_gain": current_exp_gain,
                                "band_ids": {
                                    key: blur_id
                                    for key, val in newly_computed.items()
                                    if val is not None
                                },
                                "Y20": newly_computed["Y20"],
                                "Y3": newly_computed["Y3"],
                                "Y1": newly_computed["Y1"],
                            }
                        if cache_context is not None:
                            cache_context["detail_bands"] = new_cache
                        else:
                            self._cached_detail_bands = new_cache
                        cached_band_ids = new_cache["band_ids"]

                # Build hierarchical pyramid bands (non-overlapping frequency ranges)
                detail = np.zeros_like(Y)

                if abs(clarity) > 0.001:
                    # D_clarity = Y - Y20 (coarse local contrast)
                    D_clarity = Y - Y20
                    detail += clarity * D_clarity

                if abs(texture) > 0.001:
                    # D_texture = Y3 - Y20 (mid-frequency detail)
                    # Y3 has more high-frequency than Y20, so this isolates mid-band
                    D_texture = Y3 - Y20
                    detail += texture * D_texture

                if abs(sharpness) > 0.001:
                    # D_sharp = Y1 - Y3 (fine detail)
                    # Scale factor to match perceived strength of old Y - Y1 unsharp mask
                    k_sharp = 2.0
                    D_sharp = Y1 - Y3
                    detail += sharpness * k_sharp * D_sharp

                # Compute bounded midtone mask from perceptual luminance
                # Use sqrt for perceptual curve (approximates gamma)
                Y_mask = np.clip(Y, 0.0, 1.0)
                Y_mask = np.sqrt(Y_mask)
                midtone_mask = np.clip(1.0 - np.abs(Y_mask - 0.5) * 2.0, 0.0, 1.0)

                # Apply detail via luma-ratio gain (preserves hue/saturation)
                # Only apply ratio where Y > eps; leave gain at 1.0 for dark/negative regions
                eps = 1e-7
                valid_mask = Y > eps
                den = np.where(valid_mask, Y, 1.0)
                gain = 1.0 + midtone_mask * detail / den
                gain = np.where(valid_mask, gain, 1.0)
                # Soft clamp to prevent extreme values (hard clamp for v1, can soften later)
                gain = np.clip(gain, 0.5, 2.0)
                arr *= gain[..., None]

            _mark("detail_bands")
            _check_cancelled()

            # 12. Global Headroom Shoulder (safety net for values > 1.0)
            # This ONLY affects values above 1.0, compressing headroom smoothly.
            # It does NOT interfere with normal highlight slider work below 1.0.
            # Applied here in linear space before gamma conversion.
            # Use small max_overshoot (0.05) to keep values very close to 1.0
            def _shoulder(band: np.ndarray) -> np.ndarray:
                rolled = _apply_headroom_shoulder(band, max_overshoot=0.05)
                if scene_look is None:
                    return rolled
                return raw_highlights.roll_off_saturated(rolled, band)

            arr = _cancellable_rows(_shoulder, arr, parallel_export=True)

            # 13. Conversion back to sRGB
            # The headroom shoulder above caps values at 1.05, inside the LUT
            # domain, so the fast version is exact here (within quantization).
            arr = _cancellable_rows(_linear_to_srgb_fast, arr, parallel_export=True)
            _mark("linear_exit")
            _check_cancelled()

        # --- sRGB Space Operations ---
        # NOTE: All operations below must be non-mutating (use reassignment) when
        # _skip_linear=True and for_export=True to avoid corrupting self.float_image.
        # Vignette is excluded from the no-copy path because it uses in-place math.

        # 14-19 (local). Keep the painted region's input; the whole sRGB block
        # is re-rendered for it with per-pixel values after step 19.
        local_srgb_in = (
            arr[local.roi].copy()
            if local is not None and local.has_any(LOCAL_SRGB_KEYS)
            else None
        )

        # 14-17. Common scalar sRGB adjustments. Export processes independent
        # row bands on a small scoped daemon pool; the save worker waits for
        # every future here, so no Qt handoff or staleness token is involved.
        b_val = edits.get("brightness", 0.0)
        c_val = edits.get("contrast", 0.0)
        sat_val = edits.get("saturation", 0.0)
        vibrance = edits.get("vibrance", 0.0)
        blacks = edits.get("blacks", 0.0)
        whites = edits.get("whites", 0.0)
        levels_active = abs(blacks) > 0.001 or abs(whites) > 0.001
        # Let Levels bring recoverable WB/exposure headroom into range BEFORE
        # the bounded positive tone curves. Otherwise distinct highlights can
        # collapse to white before a lowered Whites setting can recover them.
        # With neutral Levels the approved standalone curves are unchanged.
        # Negative-only adjustments retain the old ordering.
        levels_before_tones = b_val > 0.001 or c_val > 0.001
        if levels_active and levels_before_tones:
            arr = _cancellable_rows(
                lambda band: _apply_levels_ramp(band, blacks, whites), arr
            )
        basic_srgb_active = any(
            abs(value) > 0.001 for value in (b_val, c_val, sat_val, vibrance)
        )
        if basic_srgb_active and (cancel_check is not None or not for_export):
            arr = _cancellable_rows(
                lambda band: _apply_basic_srgb_adjustments(
                    band, b_val, c_val, sat_val, vibrance, tone_curve_version
                ),
                arr,
            )
        elif (
            basic_srgb_active
            and for_export
            and arr.shape[0] * arr.shape[1] >= 4_000_000
        ):
            output = np.empty_like(arr)
            band_height = math.ceil(arr.shape[0] / 2)
            executor = create_daemon_threadpool_executor(
                max_workers=2,
                thread_name_prefix="ExportPixels",
            )
            try:
                futures = []
                for top in range(0, arr.shape[0], band_height):
                    bottom = min(arr.shape[0], top + band_height)
                    future = executor.submit(
                        _apply_basic_srgb_adjustments,
                        arr[top:bottom],
                        b_val,
                        c_val,
                        sat_val,
                        vibrance,
                        tone_curve_version,
                    )
                    futures.append((top, bottom, future))
                for top, bottom, future in futures:
                    output[top:bottom] = future.result()
                arr = output
            finally:
                executor.shutdown(wait=True, cancel_futures=True)
        elif basic_srgb_active:
            arr = _apply_basic_srgb_adjustments(
                arr, b_val, c_val, sat_val, vibrance, tone_curve_version
            )

        _check_cancelled()

        # 18. Per-hue saturation (color mix bank)
        # Eight hue bands each scale chroma toward Rec.601 gray, hue-targeted via
        # a raised-cosine weight on the pixel's HSV hue. All active bands are
        # accumulated into a single per-pixel factor and applied in one
        # gray-blend pass; the whole block is skipped when every band is ~0 so
        # default images pay nothing.
        color_mix_vals = [
            (center, float(edits.get(key, 0.0)))
            for key, (_name, center) in zip(_COLOR_MIX_KEYS, _COLOR_MIX_BANDS)
        ]
        if any(abs(v) > 0.001 for _c, v in color_mix_vals):
            hue = _hsv_hue_degrees(arr)

            factor = np.zeros(arr.shape[:2], dtype=np.float32)
            for center, value in color_mix_vals:
                if abs(value) <= 0.001:
                    continue
                # Smallest angular distance to the band center (wrap-aware).
                dist = np.abs(((hue - center + 180.0) % 360.0) - 180.0)
                near = dist < _COLOR_MIX_HALF_WIDTH
                if not np.any(near):
                    continue
                weight = np.zeros_like(factor)
                weight[near] = 0.5 * (
                    1.0 + np.cos(np.pi * dist[near] / _COLOR_MIX_HALF_WIDTH)
                )
                factor += np.float32(value * _COLOR_MIX_GAIN) * weight

            gray = _rec601_gray(arr)[..., None]
            arr = gray + (arr - gray) * (1.0 + factor)[..., None]

        _check_cancelled()

        # 19. Levels (Blacks/Whites)
        if levels_active:
            if not levels_before_tones:
                arr = _cancellable_rows(
                    lambda band: _apply_levels_ramp(band, blacks, whites), arr
                )
            if use_levels_soft_knee:
                # Either ramp placement allocates, so in-place soft clip is safe.
                arr = _cancellable_rows(_apply_levels_soft_clip, arr)

        _check_cancelled()

        if local_srgb_in is not None:
            if (
                for_export
                and cancel_check is None
                and local_srgb_in.shape[0] * local_srgb_in.shape[1]
                >= _EXPORT_PARALLEL_MIN_PIXELS
            ):
                region = _apply_local_srgb_in_bands(
                    local_srgb_in,
                    edits,
                    local,
                    levels_soft_knee=use_levels_soft_knee,
                )
            else:
                region = apply_local_srgb_block(
                    local_srgb_in,
                    edits,
                    local,
                    levels_soft_knee=use_levels_soft_knee,
                )
            if np.may_share_memory(arr, img_arr):
                arr = arr.copy()  # never write into a shared input buffer
            arr[local.roi] = region

        _check_cancelled()

        _mark("srgb_ops")

        # 20. Vignette
        vignette = edits.get("vignette", 0.0)
        if abs(vignette) > 0.001:
            h, w = arr.shape[:2]
            y, x = np.ogrid[:h, :w]
            cx = (x - w / 2) / (w / 2)
            cy = (y - h / 2) / (h / 2)
            dist_sq = cx**2 + cy**2

            if vignette > 0:
                gain = 1.0 - np.clip(dist_sq * vignette, 0.0, 1.0)
                arr *= np.expand_dims(gain, axis=2)
            else:
                gain = 1.0 + dist_sq * (-vignette)
                arr *= np.expand_dims(gain, axis=2)

        _mark("vignette")
        _check_cancelled()

        # Export contract: return in [0,1] sRGB when skip_linear (no tone mapping
        # was applied, just sRGB-space ops). save_image also clips, but this
        # ensures callers always get valid data. Non-export callers need the
        # unclipped overshoot (e.g. analyze_auto_vibrance measures clipping).
        if _skip_linear and for_export:
            arr = np.clip(arr, 0.0, 1.0)

        if debug_enabled and debug_t0 is not None and debug_stage_marks is not None:
            total_ms = (time.perf_counter() - debug_t0) * 1000.0
            if total_ms >= 500.0:
                prev_time = debug_t0
                breakdown = []
                for name, mark_time in debug_stage_marks:
                    breakdown.append(
                        f"{name}={((mark_time - prev_time) * 1000.0):.0f}ms"
                    )
                    prev_time = mark_time
                breakdown.append(
                    f"final={((time.perf_counter() - prev_time) * 1000.0):.0f}ms"
                )
                log.debug(
                    "[APPLY_EDITS_SLOW] total=%.0fms export=%s skip_linear=%s size=%dx%d stages=%s",
                    total_ms,
                    for_export,
                    _skip_linear,
                    arr.shape[1],
                    arr.shape[0],
                    ", ".join(breakdown),
                )

        return (
            arr  # May exceed 1.0 in preview/non-export; clipped for skip_linear export.
        )

    def auto_levels(
        self,
        threshold_percent: float = 0.1,
        channel_budget: float = 3.0,
        black_threshold_percent: Optional[float] = None,
    ) -> Tuple[float, float, float, float]:
        """
        Returns (blacks, whites, p_low, p_high).
        p_low/p_high are luma-driven with a per-channel clip budget so a single
        saturated channel cannot veto the stretch (see analyze_auto_levels).
        """
        blacks, whites, p_low, p_high = self.analyze_auto_levels(
            threshold_percent,
            reset_levels=True,
            channel_budget=channel_budget,
            black_threshold_percent=black_threshold_percent,
        )

        with self._lock:
            self.current_edits["blacks"] = blacks
            self.current_edits["whites"] = whites
            self._edits_rev += 1
        return blacks, whites, float(p_low), float(p_high)

    def analyze_auto_levels(
        self,
        threshold_percent: float = 0.1,
        *,
        edits: Optional[Dict[str, Any]] = None,
        reset_levels: bool = True,
        channel_budget: float = 3.0,
        black_threshold_percent: Optional[float] = None,
        white_threshold_percent: Optional[float] = None,
    ) -> Tuple[float, float, float, float]:
        """Analyze auto-levels on the current edited baseline without mutating edits.

        ``white_threshold_percent`` is the highlight-end counterpart: the
        share of pixels the white point may clip (luma, with each channel
        allowed ``channel_budget`` times that). Lower it to brighten less and
        keep highlights; None keeps it tied to ``threshold_percent``. It never
        touches the shadow end: when it would put the white point on the
        black point (in a frame that is not flat at ``threshold_percent``),
        only the white stretch is dropped, and p_high comes back as 255. A
        frame flat at ``threshold_percent`` gets no stretch whatever it is.

        ``black_threshold_percent`` clips the shadow end independently of
        ``threshold_percent``. The black point can never sit above this
        percentile of luma, so it is the only control that deepens blacks —
        ``channel_budget`` can loosen the per-channel cap but never raise that
        ceiling. Pass None to keep the shadow end tied to ``threshold_percent``.
        """
        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()

        threshold_percent = max(0.0, min(10.0, threshold_percent))
        black_threshold_explicit = black_threshold_percent is not None
        if black_threshold_percent is None:
            black_threshold_percent = threshold_percent
        else:
            black_threshold_percent = max(0.0, min(50.0, black_threshold_percent))
        if white_threshold_percent is None:
            white_threshold_percent = threshold_percent
        else:
            white_threshold_percent = max(0.0, min(10.0, white_threshold_percent))

        # Auto-levels is an aggregate percentile estimate: sample the source
        # down before rendering so analysis follows source pixels without
        # rendering a 20MP+ buffer. Final saves still apply the scalar edits
        # to the full-resolution master.
        img_arr, _stride, source_label = self._sample_source_for_analysis(
            lambda h, w: math.ceil(max(h, w) / _AUTO_LEVELS_ANALYSIS_MAX_EDGE)
        )
        if img_arr is None:
            return 0.0, 0.0, 0.0, 255.0
        with self._lock:
            edits_snapshot = dict(self.current_edits) if edits is None else dict(edits)

        if reset_levels:
            edits_snapshot["blacks"] = 0.0
            edits_snapshot["whites"] = 0.0

        # Render the current edited baseline first so auto-levels sees any
        # already-active adjustments such as WB, crop, rotation, or tone edits.
        # This renders a downsampled scratch buffer, so it must not publish
        # live highlight telemetry or pollute the shared preview cache.
        if _debug:
            t_arr = time.perf_counter()
        edited_arr = self._apply_edits(
            img_arr,
            edits=edits_snapshot,
            for_export=False,
            cache_context={},
            update_highlight_state=False,
        )

        # Quantize the float render to 10-bit bins for percentile analysis.
        # 1024 bins resolve the endpoints ~4x finer than the legacy uint8
        # histogram, which keeps black/white placement stable between the
        # preview-sized analysis and the full-resolution export.
        nbins = 1024
        scaled = np.clip(edited_arr, 0.0, 1.0)
        quantized = (scaled * (nbins - 1)).astype(np.uint16)
        if _debug:
            t_u8 = time.perf_counter()

        bin_to_255 = 255.0 / (nbins - 1)

        # Per-channel clip budget: the luma percentiles drive the stretch,
        # while each individual channel is allowed to clip up to
        # channel_budget x threshold. A budget of 1.0 reproduces the old
        # conservative min/max-channel anchors; larger budgets stop a single
        # saturated channel (blue sky, red flower) from vetoing the whole
        # stretch.
        channel_budget = max(1.0, min(10.0, float(channel_budget)))
        chan_t = min(50.0, threshold_percent * channel_budget)

        # No explicit pre-clip pinning is needed: percentile ranks already
        # count clipped pixels, so stretching to the q-th percentile keeps the
        # *total* clipped fraction (pre-existing plus new) within the
        # threshold rather than disabling the stretch outright the moment a
        # few specular pixels sit at 255.
        chan_lows = []
        chan_hists = []
        for c in range(3):
            hist = np.bincount(quantized[:, :, c].reshape(-1), minlength=nbins)
            chan_lows.append(self._percentile_from_hist(hist, chan_t, method="lower"))
            chan_hists.append(hist)

        luma_q = (_rec601_gray(scaled) * (nbins - 1)).astype(np.uint16)
        luma_hist = np.bincount(luma_q.reshape(-1), minlength=nbins)
        luma_low = self._percentile_from_hist(
            luma_hist, black_threshold_percent, method="lower"
        )

        def white_point(white_t: float) -> float:
            """0-255 white point clipping *white_t* percent: luma-driven,
            floored by the per-channel budgets."""
            chan_t_high = min(50.0, white_t * channel_budget)
            luma_high = self._percentile_from_hist(
                luma_hist, 100.0 - white_t, method="higher"
            )
            chan_highs = [
                self._percentile_from_hist(h, 100.0 - chan_t_high, method="higher")
                for h in chan_hists
            ]
            return max(0.0, min(255.0, max(luma_high, max(chan_highs)) * bin_to_255))

        median_luma = self._percentile_from_hist(luma_hist, 50.0, method="lower") / (
            nbins - 1
        )

        # Subject midtone: the median over non-background pixels. Whole-frame
        # median is a bad exposure signal for the dark-background macro shots
        # this app is used for — with 60% of the frame black, the median tracks
        # the backdrop, not the subject, and any midtone correction driven by it
        # lifts the backdrop into grey haze while the subject was already fine.
        # Fall back to the plain median when too little of the frame clears the
        # floor to be a reliable sample (a genuinely dark photo, where the
        # endpoint stretch is the right tool anyway).
        floor_bin = int(_AUTO_MIDTONE_BG_FLOOR * (nbins - 1))
        subject_hist = luma_hist.copy()
        subject_hist[:floor_bin] = 0
        total_px = int(luma_hist.sum())
        if int(subject_hist.sum()) >= max(
            64, int(_AUTO_MIDTONE_MIN_SUBJECT_FRAC * total_px)
        ):
            subject_luma = self._percentile_from_hist(
                subject_hist, 50.0, method="lower"
            ) / (nbins - 1)
        else:
            subject_luma = median_luma

        # Black point: luma-driven target, capped by the per-channel budgets.
        # An explicitly configured black threshold drops that per-channel cap.
        # It exists to stop one clipped channel from shifting hue, which is a
        # real risk in bright saturated areas but not in deep shadow — down
        # there a clipped channel just reads blacker. Leaving the cap in place
        # made the setting inert on exactly the dark-background shots it is
        # for: one dark channel spread over the backdrop pinned p_low near 0
        # no matter how high the threshold went.
        if black_threshold_explicit:
            p_low = luma_low * bin_to_255
        else:
            p_low = min(luma_low, min(chan_lows)) * bin_to_255
        p_low = max(0.0, min(255.0, p_low))

        # Whether the frame is flat is decided at the shared threshold, never
        # by the Whites clip: a tiny one reaches a few stray bright pixels in
        # a flat frame, and the black point would then land on the whole
        # frame and turn it black. A flat frame keeps the shared white point,
        # so the range check below leaves it alone.
        p_high = white_point(threshold_percent)
        if (p_high - p_low) >= 1.0:
            p_high = white_point(white_threshold_percent)
            # A white point on the black point would stretch without limit.
            # The frame is not flat, so only a wider Whites clip took it
            # there: drop the white stretch alone (white point back at 255)
            # and keep the black point, which the Whites clip has no say in.
            # Resetting both would let the Whites clip undo the blacks.
            if (p_high - p_low) < 1.0:
                p_high = 255.0

        # Check for degenerate range (e.g. flat image) to prevent extreme stretching
        if (p_high - p_low) < 1.0:
            blacks = 0.0
            whites = 0.0
        else:
            blacks = -p_low / 40.0
            whites = (255.0 - p_high) / 40.0

        with self._lock:
            self.last_auto_levels_stats = {
                "median_luma": float(median_luma),
                "subject_luma": float(subject_luma),
                "p_low": float(p_low),
                "p_high": float(p_high),
            }

        if _debug:
            t_end = time.perf_counter()
            h, w = scaled.shape[:2]
            log.debug(
                "[AUTO_LEVEL] get_array=%dms render=%dms hist+clip=%dms total=%dms  "
                "(%dx%d, %s, median_luma=%.3f, subject_luma=%.3f)",
                int((t_arr - t0) * 1000),
                int((t_u8 - t_arr) * 1000),
                int((t_end - t_u8) * 1000),
                int((t_end - t0) * 1000),
                w,
                h,
                source_label,
                median_luma,
                subject_luma,
            )

        return blacks, whites, float(p_low), float(p_high)

    def analyze_auto_vibrance(
        self,
        *,
        blacks: float,
        whites: float,
    ) -> float:
        """Recommend a conservative vibrance boost for low-color auto-adjusts."""
        # Unedited source pixels, so this analysis cannot double-apply edits
        # if preview rendering semantics change; sampled down so a
        # full-resolution master stays cheap while _apply_edits still
        # receives a private mutable array.
        img_arr, _stride, _source_label = self._sample_source_for_analysis(
            lambda h, w: math.ceil(max(h, w) / _AUTO_VIBRANCE_ANALYSIS_MAX_EDGE)
        )
        if img_arr is None:
            return 0.0
        with self._lock:
            edits_snapshot = dict(self.current_edits)

        try:
            current_vibrance = float(edits_snapshot.get("vibrance", 0.0))
            current_saturation = float(edits_snapshot.get("saturation", 0.0))
        except (TypeError, ValueError):
            return 0.0
        if abs(current_vibrance) > 0.001 or abs(current_saturation) > 0.001:
            return 0.0

        baseline_edits = dict(edits_snapshot)
        baseline_edits["blacks"] = float(blacks)
        baseline_edits["whites"] = float(whites)
        baseline_edits["vibrance"] = current_vibrance

        # The baseline and every candidate share identical edits upstream of
        # vibrance, so an isolated cache lets _apply_edits reuse the highlight
        # analysis instead of recomputing it per pass (and avoids touching the
        # live preview cache or live clipping telemetry).
        analysis_cache: dict = {}

        baseline = self._apply_edits(
            img_arr.copy(),
            edits=baseline_edits,
            for_export=False,
            cache_context=analysis_cache,
            update_highlight_state=False,
        )
        rgb = np.clip(baseline, 0.0, 1.0)
        cmax = rgb.max(axis=2)
        cmin = rgb.min(axis=2)
        delta = cmax - cmin
        luma = _rec601_gray(rgb)
        useful = (luma > 0.08) & (luma < 0.92) & (cmax > 0.04)
        if int(np.count_nonzero(useful)) < 100:
            return 0.0

        sat = np.zeros_like(cmax)
        np.divide(delta, cmax, out=sat, where=cmax > 0.0001)
        useful_sat = sat[useful]
        useful_delta = delta[useful]
        median_sat = float(np.percentile(useful_sat, 50))
        high_color_delta = float(np.percentile(useful_delta, 95))
        if (
            median_sat >= _AUTO_VIBRANCE_SAT_CEILING
            or high_color_delta < _AUTO_VIBRANCE_MIN_COLOR_DELTA
        ):
            return 0.0

        recommended = min(
            _AUTO_VIBRANCE_MAX,
            (_AUTO_VIBRANCE_TARGET_SAT - median_sat) * 0.9,
        )

        # Colorful-subject guard: a gray-dominant scene with one vivid subject
        # has a low *median* saturation, but boosting it pushes that subject
        # toward garish. Fade the boost as the 90th-percentile saturation
        # approaches full saturation.
        p90_sat = float(np.percentile(useful_sat, 90))
        if p90_sat > _AUTO_VIBRANCE_P90_SOFT:
            guard = (_AUTO_VIBRANCE_P90_HARD - p90_sat) / (
                _AUTO_VIBRANCE_P90_HARD - _AUTO_VIBRANCE_P90_SOFT
            )
            recommended *= max(0.0, min(1.0, guard))

        # Skin protection: vibrance is hue-blind, and skin tolerates extra
        # saturation poorly. When a meaningful share of the analyzed pixels
        # sits in the skin-tone envelope (orange hue band, moderate
        # saturation, mid luma), halve the boost.
        r = rgb[:, :, 0]
        g = rgb[:, :, 1]
        b = rgb[:, :, 2]
        hue_ratio = (g - b) / np.maximum(delta, 1e-6)
        skin = (
            useful
            & (r >= g)
            & (g > b)
            & (delta > 0.02)
            & (hue_ratio > 0.15)
            & (hue_ratio < 0.8)
            & (sat > 0.1)
            & (sat < 0.65)
        )
        useful_count = max(1, int(np.count_nonzero(useful)))
        skin_fraction = float(np.count_nonzero(skin)) / useful_count
        if skin_fraction > _AUTO_VIBRANCE_SKIN_FRACTION:
            recommended *= _AUTO_VIBRANCE_SKIN_FACTOR

        if recommended < _AUTO_VIBRANCE_MIN:
            return 0.0

        baseline_clip = self._channel_overshoot_fraction(baseline)
        for candidate in (
            recommended,
            recommended * 0.75,
            recommended * 0.5,
            recommended * 0.25,
        ):
            candidate_edits = dict(baseline_edits)
            candidate_edits["vibrance"] = current_vibrance + candidate
            candidate_arr = self._apply_edits(
                img_arr.copy(),
                edits=candidate_edits,
                for_export=False,
                cache_context=analysis_cache,
                update_highlight_state=False,
            )
            candidate_clip = self._channel_overshoot_fraction(candidate_arr)
            if candidate_clip <= baseline_clip + _AUTO_VIBRANCE_CLIP_TOLERANCE:
                return float(candidate)

        return 0.0

    @staticmethod
    def _channel_overshoot_fraction(arr: np.ndarray) -> float:
        """Return fraction of pixels with any channel effectively clipped.

        With the levels soft knee active, values that would have hard-clipped
        are compressed to just inside [0, 1]; the marks correspond to a
        pre-soft-clip value of exactly 0.0 / 1.0, so this measures "would have
        clipped" in both soft and hard modes. Comparisons using this are
        differential (candidate vs. baseline), so legitimately near-black or
        near-white content cancels out.
        """
        if arr.size == 0:
            return 0.0
        overshoot = np.any(
            (arr < _SOFT_CLIP_LO_MARK) | (arr > _SOFT_CLIP_HI_MARK), axis=2
        )
        total = arr.shape[0] * arr.shape[1]
        return float(np.count_nonzero(overshoot)) / float(total)

    @staticmethod
    def _percentile_from_hist(
        hist: np.ndarray, percentile: float, method: str = "lower"
    ) -> float:
        """Return a discrete percentile (bin index) from histogram counts."""
        total = int(hist.sum())
        if total <= 0:
            return 0.0

        q = max(0.0, min(100.0, float(percentile))) / 100.0
        rank = (total - 1) * q
        if method == "higher":
            target_index = math.ceil(rank)
        else:
            target_index = math.floor(rank)

        cdf = np.cumsum(hist)
        value = int(np.searchsorted(cdf, target_index + 1, side="left"))
        return float(max(0, min(len(hist) - 1, value)))

    def _crop_view_for_analysis(self, img_arr: np.ndarray) -> np.ndarray:
        """Return a view of ``img_arr`` restricted to the active crop box.

        Color statistics should describe the pixels the user is keeping, so
        cropped-away borders/backgrounds cannot skew the estimate. The crop
        box is defined after 90-degree rotation (a cheap numpy view that does
        not change the pixel population); straighten is ignored because the
        corner wedges are negligible for aggregate statistics.
        """
        with self._lock:
            edits = dict(self.current_edits)
        crop_box = edits.get("crop_box")
        if not crop_box:
            return img_arr
        try:
            if len(crop_box) != 4:
                return img_arr
            left_n, top_n, right_n, bottom_n = (float(v) for v in crop_box)
        except (TypeError, ValueError):
            return img_arr
        if (left_n, top_n, right_n, bottom_n) == (0.0, 0.0, 1000.0, 1000.0):
            return img_arr

        try:
            k = (int(edits.get("rotation", 0) or 0) % 360) // 90
        except (TypeError, ValueError):
            k = 0
        view = np.rot90(img_arr, k=k) if k else img_arr
        h, w = view.shape[:2]
        left = max(0, min(w, int(left_n * w / 1000.0)))
        top = max(0, min(h, int(top_n * h / 1000.0)))
        right = max(0, min(w, int(right_n * w / 1000.0)))
        bottom = max(0, min(h, int(bottom_n * h / 1000.0)))
        if right - left < 32 or bottom - top < 32:
            return img_arr
        return view[top:bottom, left:right]

    def _sample_source_for_analysis(
        self,
        stride_for: Callable[[int, int], int],
        *,
        crop_to_edits: bool = False,
    ) -> Tuple[Optional[np.ndarray], int, str]:
        """Every ``stride``-th source pixel, as a private float32 RGB array.

        ``stride_for(height, width)`` picks the stride from the size of the
        region being sampled. Returns ``(sample, stride, label)``; ``sample``
        is None when no image is loaded.

        The float master is read when it exists. When it does not (a
        preview-only load whose master is still being built in the
        background) the same pixels are read from the 8-bit original, so an
        analysis gives the same answer whether or not the master happened to
        be ready. The analyses used to fall back to the display-sized preview
        instead, and the first auto adjust on an image could differ from a
        repeat of it, and from one window size to another.
        """
        with self._lock:
            master = self.float_image
            original = self.original_image
            preview = self.float_preview
            eight_bit = self.bit_depth == 8

        # A 16-bit source always has its master (preview-only loads are for
        # 8-bit files), and its PIL image may not hold the full depth anyway.
        if master is None and original is not None and eight_bit:
            width, height = original.size
            # A zero-channel array costs nothing and tells us whether a crop
            # is in play without repeating _crop_view_for_analysis's rules.
            probe = np.empty((height, width, 0), dtype=np.uint8)
            cropped = crop_to_edits and self._crop_view_for_analysis(probe) is not probe
            if cropped:
                # Rare (a crop, then auto white balance, all before the master
                # is ready): convert the whole frame and take the usual view.
                rgb = original if original.mode == "RGB" else original.convert("RGB")
                view = self._crop_view_for_analysis(np.asarray(rgb))
                stride = max(1, int(stride_for(*view.shape[:2])))
                sample = view[::stride, ::stride].astype(np.float32)
            else:
                stride = max(1, int(stride_for(height, width)))
                small = original
                if stride > 1:
                    # Nearest-neighbour affine with the pixel centre moved
                    # back by half a stride reads exactly arr[::stride,
                    # ::stride] without first converting the whole frame.
                    offset = 0.5 - stride / 2.0
                    small = original.transform(
                        (math.ceil(width / stride), math.ceil(height / stride)),
                        Image.Transform.AFFINE,
                        (stride, 0, offset, 0, stride, offset),
                        resample=Image.Resampling.NEAREST,
                    )
                if small.mode != "RGB":
                    small = small.convert("RGB")
                sample = np.asarray(small).astype(np.float32)
            # Same arithmetic as the master (see _ensure_float_image), so the
            # values match it bit for bit.
            sample *= np.float32(1.0 / 255.0)
            label = "original" if stride == 1 else f"original/{stride}x"
            return np.ascontiguousarray(sample), stride, label

        source = master if master is not None else preview
        if source is None:
            return None, 1, "none"
        view = self._crop_view_for_analysis(source) if crop_to_edits else source
        stride = max(1, int(stride_for(*view.shape[:2])))
        name = "full" if master is not None else "preview"
        label = name if stride == 1 else f"{name}/{stride}x"
        sample = np.array(
            view[::stride, ::stride], dtype=np.float32, copy=True, order="C"
        )
        return sample, stride, label

    def read_base_disc(
        self, u: float, v: float, radius: float
    ) -> Optional[np.ndarray]:
        """sRGB pixels, (N, 3) in [0, 1], of a disc on the unedited image.

        ``(u, v)`` is in the oriented base image's [0, 1] coordinates (what
        the brushes map a click to) and ``radius`` a fraction of its diagonal.
        These are the pixels white balance works on: every edit that changes
        colour comes after it. Reads the float master, else the 8-bit original
        (the same pixels; see _sample_source_for_analysis), else the preview.
        None when no image is loaded or the centre is off the image.
        """
        with self._lock:
            master = self.float_image
            original = self.original_image
            preview = self.float_preview
            eight_bit = self.bit_depth == 8
        if master is not None:
            source = master
        elif original is not None and eight_bit:
            source = original
        elif preview is not None:
            source = preview
        else:
            return None
        pixels = read_disc(source, u, v, radius)
        if pixels is not None and self._scene_look is not None:
            # Scene develop: its linear light, sRGB-encoded (white balance
            # acts on that light, before the look). Light above 1.0 is
            # highlight detail the RAW kept, not clipping: scale the spot down
            # (white balance uses only its colour ratios), to 0.9: sRGB 243,
            # under the picker's clipping cut (250).
            finite = pixels[np.isfinite(pixels).all(axis=1)]
            # A high percentile, not the maximum: one specular pixel must not
            # push the rest towards black (it is left out as clipped instead).
            peak = (
                float(np.percentile(finite.max(axis=1), 98)) if finite.size else 0.0
            )
            if peak > 0.9:
                pixels = pixels * np.float32(0.9 / peak)
            pixels = srgb_encode_extended(np.clip(pixels, 0.0, 1.0))
        return pixels

    def estimate_auto_white_balance(
        self,
        *,
        strength: float = 0.7,
        warm_bias: int = 6,
        tint_bias: int = 0,
        tint_damp: float = 0.6,
        luma_lower_bound: int = 30,
        luma_upper_bound: int = 220,
        rgb_lower_bound: int = 5,
        rgb_upper_bound: int = 250,
        target_pixels: int = 150_000,
    ) -> Optional[Dict[str, float]]:
        """Estimate white-balance sliders from a robust preview-sized sample.

        Combines a neutral-pixel weighted gray-world estimate with a
        Shades-of-Gray (Minkowski) estimate, scales the applied strength by
        confidence (neutral sample size and estimator agreement), and damps
        the magenta/green axis since real illuminants vary mostly along
        blue/yellow.
        """
        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()

        # The estimate is a set of means and one percentile over the frame,
        # and every stage below is linear in the sample count. Against the
        # 600 thousand samples used before, 150 thousand moved the sliders by
        # 0.002 at most (a fifth of one slider step) on ordinary photos, and
        # by 0.02 on one whose cast was strong enough to pin a slider.
        srgb, stride, _source_label = self._sample_source_for_analysis(
            lambda h, w: int(math.sqrt(max(1, h * w) / max(1, target_pixels))),
            crop_to_edits=True,
        )
        if srgb is None:
            return None
        if self._scene_look is not None:
            # Scene develop: white balance acts on its linear light, so the
            # estimate reads that light (sRGB-encoded, as below expects).
            np.clip(srgb, 0.0, 1.0, out=srgb)
            srgb = srgb_encode_extended(srgb)
        np.clip(srgb, 0.0, 1.0, out=srgb)

        rgb_low = max(0.0, min(255.0, float(rgb_lower_bound))) / 255.0
        rgb_high = max(0.0, min(255.0, float(rgb_upper_bound))) / 255.0
        luma_low = max(0.0, min(255.0, float(luma_lower_bound))) / 255.0
        luma_high = max(0.0, min(255.0, float(luma_upper_bound))) / 255.0

        # Per-pixel channel extremes, taken channel by channel: the same
        # values as np.min/np.max(axis=2), which reduce over a length-3 axis
        # one pixel at a time and cost over ten times as much.
        red, green, blue = srgb[:, :, 0], srgb[:, :, 1], srgb[:, :, 2]
        channel_min = np.minimum(np.minimum(red, green), blue)
        channel_max = np.maximum(np.maximum(red, green), blue)

        mask = (channel_min > rgb_low) & (channel_max < rgb_high)
        luma = 0.2126 * red + 0.7152 * green + 0.0722 * blue
        mask &= (luma > luma_low) & (luma < luma_high)

        if not np.any(mask):
            return None

        # Exposure-valid population before neutral narrowing; used by the
        # secondary Shades-of-Gray estimator below.
        broad_mask = mask

        spread = channel_max - channel_min
        chroma_ratio = spread / np.maximum(luma, 1.0 / 255.0)
        valid_ratio = chroma_ratio[mask]

        neutrality_limit = 0.18
        if valid_ratio.size >= 128:
            try:
                neutrality_limit = float(
                    np.percentile(valid_ratio, 35.0, method="linear")
                )
            except TypeError:
                neutrality_limit = float(
                    np.percentile(valid_ratio, 35.0, interpolation="linear")
                )
            neutrality_limit = float(np.clip(neutrality_limit, 0.03, 0.18))

            neutral_mask = mask & (chroma_ratio <= neutrality_limit)
            if np.count_nonzero(neutral_mask) >= 128:
                mask = neutral_mask

        midtone_weight = 1.0 - np.abs(luma - 0.5) / 0.5
        midtone_weight = np.clip(midtone_weight, 0.1, 1.0)
        weights = midtone_weight / np.maximum(chroma_ratio + 0.02, 0.02)
        weights = np.clip(weights, 0.0, 20.0)

        selected = mask & np.isfinite(weights)
        selected_count = int(np.count_nonzero(selected))
        if selected_count == 0:
            return None

        sample_srgb = srgb[selected]
        sample_weights = weights[selected].astype(np.float32, copy=False)
        sample_linear = _srgb_to_linear(sample_srgb).astype(np.float32, copy=False)
        # Measured in the light white balance is applied to.
        curve = get_curve(self.photo_curve) if self.photo_curve else None
        if curve is not None:
            sample_linear = curve.image_to_scene(sample_linear)
        if not np.isfinite(sample_linear).all():
            return None

        r_mean = float(np.average(sample_linear[:, 0], weights=sample_weights))
        g_mean = float(np.average(sample_linear[:, 1], weights=sample_weights))
        b_mean = float(np.average(sample_linear[:, 2], weights=sample_weights))

        eps = 1e-6
        ratio_rb = b_mean / max(r_mean, eps)
        by_raw = 2.0 * (ratio_rb - 1.0) / max(ratio_rb + 1.0, eps)

        rb_target = 2.0 * r_mean * b_mean / max(r_mean + b_mean, eps)
        g_gain_target = rb_target / max(g_mean, eps)
        mg_raw = 2.0 * (1.0 - g_gain_target)

        # Secondary estimator: Shades-of-Gray (Minkowski p=6 mean) over the
        # broad exposure-valid population. Its failure modes differ from the
        # neutral-pixel estimate (it weights bright regions more), so
        # agreement between the two is a confidence signal and blending
        # tempers each one's biases.
        by_sog: Optional[float] = None
        mg_sog: Optional[float] = None
        broad_linear = _srgb_to_linear(srgb[broad_mask]).astype(np.float32, copy=False)
        if curve is not None:
            broad_linear = curve.image_to_scene(broad_linear)
        if broad_linear.shape[0] >= 128 and np.isfinite(broad_linear).all():
            p_norm = 6.0
            sog = np.power(
                np.mean(np.power(broad_linear, p_norm), axis=0), 1.0 / p_norm
            )
            sog_r, sog_g, sog_b = (float(v) for v in sog)
            if min(sog_r, sog_g, sog_b) > eps:
                ratio_rb_sog = sog_b / sog_r
                by_sog = 2.0 * (ratio_rb_sog - 1.0) / max(ratio_rb_sog + 1.0, eps)
                rb_target_sog = 2.0 * sog_r * sog_b / max(sog_r + sog_b, eps)
                mg_sog = 2.0 * (1.0 - rb_target_sog / sog_g)

        confidence = 1.0
        if by_sog is not None and mg_sog is not None:
            disagreement = max(abs(by_raw - by_sog), abs(mg_raw - mg_sog))
            confidence = float(np.clip(1.25 - 2.5 * disagreement, 0.4, 1.0))
            by_raw = 0.7 * by_raw + 0.3 * by_sog
            mg_raw = 0.7 * mg_raw + 0.3 * mg_sog

        # Few usable neutral pixels means an unreliable estimate; fade the
        # correction toward identity instead of failing or over-correcting.
        # The 64..2064 ramp was set for a 600 thousand pixel sample; it scales
        # with the sample so the same share of the frame earns the same trust.
        count_scale = max(1, target_pixels) / 600_000.0
        confidence *= float(
            np.clip(
                (selected_count - 64.0 * count_scale) / (2000.0 * count_scale),
                0.0,
                1.0,
            )
        )
        if confidence <= 0.0:
            return None

        # Real illuminants vary mostly along the blue/yellow (Planckian)
        # axis; a large magenta/green component is more often subject color
        # than color cast, so damp the tint axis.
        mg_raw *= float(np.clip(tint_damp, 0.0, 1.0))

        effective_strength = float(strength) * confidence
        by_value = (by_raw + (float(warm_bias) / 128.0)) * effective_strength
        mg_value = (mg_raw + (float(tint_bias) / 128.0)) * effective_strength

        by_value = float(np.clip(by_value, -1.0, 1.0))
        mg_value = float(np.clip(mg_value, -1.0, 1.0))

        if _debug:
            t_end = time.perf_counter()
            log.debug(
                "[AUTO_WB_EST] total=%dms sample=%dx%d stride=%d selected=%d "
                "neutral<=%.3f means=(%.4f, %.4f, %.4f) sog=(%s, %s) "
                "confidence=%.2f wb=(%.4f, %.4f)",
                int((t_end - t0) * 1000),
                srgb.shape[1],
                srgb.shape[0],
                stride,
                selected_count,
                neutrality_limit,
                r_mean,
                g_mean,
                b_mean,
                f"{by_sog:.4f}" if by_sog is not None else "n/a",
                f"{mg_sog:.4f}" if mg_sog is not None else "n/a",
                confidence,
                by_value,
                mg_value,
            )

        return {
            "by_value": by_value,
            "mg_value": mg_value,
            "r_mean": r_mean,
            "g_mean": g_mean,
            "b_mean": b_mean,
            "selected_pixels": float(selected_count),
            "stride": float(stride),
            "neutrality_limit": neutrality_limit,
            "confidence": confidence,
        }

    def _get_upstream_edits_hash(
        self, edits: Dict[str, Any], stack_ident: Optional[tuple] = None
    ) -> tuple:
        """Returns (hash, frozen_values) of edit parameters that affect the
        input to highlight recovery.

        Mirrors ``_get_detail_upstream_hash``: callers must verify both the
        hash AND the frozen tuple before trusting a cache hit, since a bare
        hash has no collision protection.
        """
        # Parameters that affect the image BEFORE highlight recovery:
        # bit_depth (implicit), crop_box, rotation, straighten_angle,
        # white_balance_by, white_balance_mg, white_balance_curve, exposure.
        # Note: 'highlights' and 'shadows' are applied IN this step, so they don't affect input.
        keys = [
            "crop_box",
            "rotation",
            "straighten_angle",
            "white_balance_by",
            "white_balance_mg",
            "white_balance_curve",
            "exposure",
        ]

        def _freeze(v):
            if isinstance(v, list):
                return tuple(v)
            if isinstance(v, dict):
                return tuple(sorted(v.items()))
            if isinstance(v, np.ndarray):
                return v.tobytes()
            return v

        values = [_freeze(edits.get(k)) for k in keys]
        # Also include file path to distinguish different images
        values.append(str(self.current_filepath))
        # Include float_image ID to catch reload-in-place or content changes (e.g. forced reload)
        values.append(self.current_mtime)
        if stack_ident:
            values.append(("stack", stack_ident))
        frozen = tuple(values)
        return (hash(frozen), frozen)

    def _get_detail_upstream_hash(self, edits: Dict[str, Any]) -> tuple:
        """Returns a frozen tuple of edit parameters that affect the input to detail bands.

        NOTE: We intentionally EXCLUDE exposure, highlights, and shadows from this hash.

        Rationale for exclusions (performance vs accuracy tradeoff):
        - Exposure: We scale cached blurs by exp_gain ratio. This is exact only when
          highlights/shadows recovery is inactive (step 7 is non-linear).
        - Highlights/Shadows: Non-linear, so cached blurs are approximate after changes.

        The approximation is acceptable for smooth 60fps dragging. Exact blurs are
        recomputed when geometry (crop/rotate) or WB changes, which invalidates cache.

        Returns a tuple (hash, frozen_values) for collision-safe verification.
        """
        keys = [
            "crop_box",
            "rotation",
            "straighten_angle",
            "white_balance_by",
            "white_balance_mg",
            "white_balance_curve",
        ]

        def _freeze(v):
            # Recursively freeze and quantize floats
            if isinstance(v, (list, tuple)):
                return tuple(_freeze(x) for x in v)
            if isinstance(v, dict):
                return tuple(sorted((_freeze(k), _freeze(val)) for k, val in v.items()))
            if isinstance(v, np.ndarray):
                return v.tobytes()
            # Quantize floats to avoid hash churn from tiny slider noise
            if isinstance(v, float):
                return round(v, 4)
            return v

        frozen = tuple(_freeze(edits.get(k)) for k in keys)
        frozen += (str(self.current_filepath), self.current_mtime)
        return (hash(frozen), frozen)

    def get_preview_data_cached(
        self,
        allow_compute: bool = True,
        edits_override: Optional[Dict[str, Any]] = None,
        output_size: Optional[Tuple[int, int]] = None,
        downscale_long_edge: Optional[int] = None,
    ) -> Optional[DecodedImage]:
        """Return cached preview if available, otherwise compute and cache.

        Args:
            allow_compute: If False, returns None immediately if cache is stale (avoids blocking).
            output_size: Optional (width, height) the returned frame is resized
                to (aspect-guarded). Keeps live-preview dimensions stable across
                the full-resolution refinement swap so it cannot nudge the
                fitted image. The unresized render is what gets cached.
            downscale_long_edge: Optional cap applied before tonal edits for a
                discardable reduced-resolution drag render.
        """
        cached: Optional[DecodedImage] = None
        detail_source_scale = 1.0
        with self._lock:
            # Check cache validity
            if (
                edits_override is None
                and self._cached_preview is not None
                and self._cached_rev == self._edits_rev
            ):
                cached = self._cached_preview
            elif not allow_compute:
                return None
            else:
                # Prepare for computation - snapshot data under lock. float_preview
                # is only ever reassigned, never mutated in place, so the render
                # can share it; protect_input copies only the post-crop region.
                base = self.float_preview
                if base is not None:
                    if self.float_image is not None:
                        full_h, full_w = self.float_image.shape[:2]
                    elif self.original_image is not None:
                        full_w, full_h = self.original_image.size
                    else:
                        full_w = full_h = 0
                    if full_w > 0 and full_h > 0:
                        base_h, base_w = base.shape[:2]
                        detail_source_scale = min(
                            base_w / full_w,
                            base_h / full_h,
                            1.0,
                        )
                edits = (
                    dict(self.current_edits)
                    if edits_override is None
                    else dict(edits_override)
                )
                icc_bytes = (
                    self.original_image.info.get("icc_profile")
                    if self.original_image is not None
                    else None
                )
                rev = self._edits_rev
                cache_generation = self._render_cache_generation

        if cached is not None:
            return self._resize_decoded_for_display(cached, output_size)

        if base is None:
            return None

        decoded = self._render_decoded_from_float(
            base,
            edits=edits,
            for_export=False,
            apply_loupe_color=True,
            icc_bytes=icc_bytes,
            downscale_long_edge=downscale_long_edge,
            detail_source_scale=detail_source_scale,
            protect_input=True,
        )

        with self._lock:
            # Only canonical quick renders may populate the revision cache.
            # Drag renders are intentionally degraded; caching one under only
            # _edits_rev would let the final soft frame poison consumers when
            # refinement is suppressed (for example while zoomed/cropping).
            if (
                edits_override is None
                and downscale_long_edge is None
                and self._edits_rev == rev
                and self._render_cache_generation == cache_generation
            ):
                self._cached_preview = decoded
                self._cached_rev = rev

        return self._resize_decoded_for_display(decoded, output_size)

    @staticmethod
    def _resize_decoded_for_display(
        decoded: Optional[DecodedImage],
        output_size: Optional[Tuple[int, int]],
    ) -> Optional[DecodedImage]:
        """Resize a packaged RGB888 frame to ``output_size`` when safe.

        Skips when cv2 is unavailable or the aspect ratios diverge (a stale
        target recorded before a geometry edit must not distort the frame);
        the unresized frame is always correct, just at other dimensions.
        """
        cv2 = _get_cv2()
        if decoded is None or output_size is None or cv2 is None:
            return decoded
        if QImage is None or decoded.format != QImage.Format.Format_RGB888:
            return decoded
        target_w, target_h = int(output_size[0]), int(output_size[1])
        if target_w <= 0 or target_h <= 0 or decoded.width <= 0 or decoded.height <= 0:
            return decoded
        if target_w == decoded.width and target_h == decoded.height:
            return decoded
        target_aspect = target_w / target_h
        if abs(decoded.width / decoded.height - target_aspect) > 0.005 * target_aspect:
            return decoded
        arr = (
            np.frombuffer(decoded.buffer, dtype=np.uint8)
            .reshape(decoded.height, decoded.bytes_per_line)[:, : decoded.width * 3]
            .reshape(decoded.height, decoded.width, 3)
        )
        interpolation = cv2.INTER_AREA if target_w < decoded.width else cv2.INTER_LINEAR
        resized = np.ascontiguousarray(
            cv2.resize(arr, (target_w, target_h), interpolation=interpolation)
        )
        return DecodedImage(
            buffer=memoryview(resized.tobytes()),
            width=target_w,
            height=target_h,
            bytes_per_line=resized.strides[0],
            format=decoded.format,
        )

    def _render_decoded_from_float(
        self,
        base: np.ndarray,
        *,
        edits: Dict[str, Any],
        for_export: bool,
        apply_loupe_color: bool = False,
        icc_bytes: Optional[bytes] = None,
        cache_context: Optional[dict] = None,
        downscale_long_edge: Optional[int] = None,
        detail_source_scale: float = 1.0,
        protect_input: bool = False,
        cancel_check: Optional[Callable[[], bool]] = None,
        apply_overrides: Optional[Dict[str, Any]] = None,
    ) -> DecodedImage:
        """Render edits against a float RGB array and package it for Qt display.

        ``apply_overrides`` adds keyword arguments to the ``_apply_edits`` call.
        """
        cv2 = _get_cv2()
        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()
        arr = self._apply_edits(
            base,
            edits=edits,
            for_export=for_export,
            cache_context=cache_context,
            downscale_long_edge=downscale_long_edge,
            detail_source_scale=detail_source_scale,
            protect_input=protect_input,
            cancel_check=cancel_check,
            **(apply_overrides or {}),
        )
        if cancel_check is not None and cancel_check():
            raise EditRenderCancelled
        if _debug:
            t_apply = time.perf_counter()
        # _apply_edits returns either a fresh array or a view of `base`; every
        # caller passes a private copy or sets protect_input=True, so clipping
        # in place cannot corrupt editor state. cv2.convertScaleAbs fuses
        # scale+round+saturate into one multithreaded pass (~5x faster than
        # clip + mul + astype).
        if cv2 is not None:
            np.clip(arr, 0.0, 1.0, out=arr)
            arr_u8 = cv2.convertScaleAbs(arr, alpha=255.0)
        else:
            arr = np.clip(arr, 0.0, 1.0)
            arr_u8 = (arr * 255).astype(np.uint8)
        if _debug:
            t_u8 = time.perf_counter()
        if apply_loupe_color:
            arr_u8 = apply_loupe_color_correction(arr_u8, icc_bytes=icc_bytes)
        if cancel_check is not None and cancel_check():
            raise EditRenderCancelled
        if _debug:
            t_color = time.perf_counter()
            log.debug(
                "[RENDER_DECODED] apply=%dms u8=%dms color=%dms total=%dms  (%dx%d, %s)",
                int((t_apply - t0) * 1000),
                int((t_u8 - t_apply) * 1000),
                int((t_color - t_u8) * 1000),
                int((t_color - t0) * 1000),
                arr_u8.shape[1],
                arr_u8.shape[0],
                "export" if for_export else "preview",
            )

        if QImage is None:
            raise ImportError(
                "PySide6.QtGui.QImage is required for rendering decoded image data"
            )

        # tobytes() always serializes in C-contiguous (row-major) order, so
        # bytes_per_line must reflect that layout. Operations like np.rot90
        # (90-degree rotation) leave arr_u8 as a non-contiguous view whose
        # strides[0] is NOT width*channels; force contiguity so the stride and
        # the serialized buffer agree, otherwise QImage decodes to a null image.
        arr_u8 = np.ascontiguousarray(arr_u8)
        img_buffer = arr_u8.tobytes()
        return DecodedImage(
            buffer=memoryview(img_buffer),
            width=arr_u8.shape[1],
            height=arr_u8.shape[0],
            bytes_per_line=arr_u8.strides[0],
            format=QImage.Format.Format_RGB888,
        )

    def render_stack_hover_preview(
        self, source: Optional[StackSource], long_edge: int = 2560
    ) -> Optional[DecodedImage]:
        """Render the photo as if *source* were painted everywhere.

        ``source=None`` means the stack output itself (the photo without any
        stack layers).

        Same geometry, global edits, dodge & burn layers and display colour
        handling as the live preview, so the loupe can show it inside the
        brush circle as a preview of what a stack paint stroke would do.
        Safe on a worker thread: it uses private caches and snapshots.
        """
        with self._lock:
            base = self.float_preview
            if base is None:
                base = self.float_image
            edits = dict(self.current_edits)
            masks = dict(self._mask_assets)
            icc_bytes = (
                self.original_image.info.get("icc_profile")
                if self.original_image is not None
                else None
            )
            full = self.float_image if self.float_image is not None else base
        if base is None:
            return None
        edits["local_layers"] = [
            layer
            for layer in edits.get("local_layers") or ()
            if not is_stack_layer(layer)
        ]
        # Sharper than the preview master when the full image allows: the
        # loupe may be zoomed in on the brush.
        fh, fw = full.shape[:2]
        target = max(max(base.shape[:2]), min(long_edge, max(fh, fw)))
        scale = target / max(fh, fw)
        shape = (max(1, round(fh * scale)), max(1, round(fw * scale)))
        if source is not None:
            src_arr = warp_source_to_base(source, shape)
        elif full.shape[:2] == shape:
            src_arr = full
        else:
            src_arr = _get_cv2().resize(
                full, (shape[1], shape[0]), interpolation=_get_cv2().INTER_AREA
            )
        return self._render_decoded_from_float(
            src_arr,
            edits=edits,
            for_export=False,
            apply_loupe_color=True,
            icc_bytes=icc_bytes,
            cache_context={},
            detail_source_scale=min(shape[1] / fw, 1.0),
            protect_input=True,
            apply_overrides={
                "mask_assets_override": masks,
                "cache_override": LayerDensityCache(),
                "stack_sources_override": {},
                "update_highlight_state": False,
            },
        )

    def get_full_resolution_preview_data(
        self,
        max_long_edge: Optional[int] = None,
        edits_override: Optional[Dict[str, Any]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Optional[DecodedImage]:
        """Apply current edits to the full-resolution master for live display.

        ``max_long_edge`` caps the rendered output (applied after crop, before
        tonal edits) so display-only renders do not process a 20MP master when
        the screen can only show a fraction of it. Pass None for true full
        resolution.
        """
        try:
            self._ensure_float_image()
        except RuntimeError:
            return None

        with self._lock:
            if self.float_image is None:
                return None
            # Share the master instead of copying ~3 bytes/pixel of float32 up
            # front; protect_input defers the copy until after crop/downscale,
            # so only the (much smaller) displayed region is ever duplicated.
            # float_image is only ever reassigned, never mutated in place, so
            # rendering from the shared reference outside the lock is safe.
            base = self.float_image
            edits = (
                dict(self.current_edits)
                if edits_override is None
                else dict(edits_override)
            )
            icc_bytes = (
                self.original_image.info.get("icc_profile")
                if self.original_image is not None
                else None
            )

        return self._render_decoded_from_float(
            base,
            edits=edits,
            for_export=True,
            apply_loupe_color=True,
            icc_bytes=icc_bytes,
            cache_context={},
            downscale_long_edge=max_long_edge,
            protect_input=True,
            cancel_check=cancel_check,
        )

    def _crop_only_edits(self, edits: Dict[str, Any]) -> Dict[str, Any]:
        """Return edits for before/after comparison while preserving crop framing."""
        crop_only = self._initial_edits()
        for key in ("crop_box", "rotation", "straighten_angle"):
            crop_only[key] = edits.get(key, crop_only[key])
        return crop_only

    def _float_preview_from_master(self) -> Optional[np.ndarray]:
        """Build a display-sized source-space preview from the unedited master."""
        with self._lock:
            if self.float_preview is not None:
                return self.float_preview.copy()
        return self._build_preview_master_from_source()

    def _build_preview_master_from_source(self) -> Optional[np.ndarray]:
        """Fit the loaded source into ``preview_master_box``, ignoring float_preview.

        The rebuild path for a preview master that is the wrong size (window
        resized, resolution setting changed); ``_float_preview_from_master``
        wraps it with the "reuse the existing master" shortcut.
        """
        cv2 = _get_cv2()
        with self._lock:
            box = self.preview_master_box
            source = self.float_image
            original = (
                self.original_image.copy() if self.original_image is not None else None
            )

        if source is not None:
            h, w = source.shape[:2]
            scale = fit_scale_in_box(w, h, box)
            if scale < 1.0 and cv2 is not None:
                return np.ascontiguousarray(
                    cv2.resize(
                        source,
                        (max(1, round(w * scale)), max(1, round(h * scale))),
                        interpolation=cv2.INTER_AREA,
                    ),
                    dtype=np.float32,
                )
            if scale >= 1.0:
                return np.array(source, dtype=np.float32, copy=True, order="C")
            arr_u8 = _float01_to_u8(source)
            thumb = Image.fromarray(arr_u8, mode="RGB")
        elif original is not None:
            thumb = original.convert("RGB")
        else:
            return None

        thumb.thumbnail(box)
        preview_u8 = np.asarray(thumb.convert("RGB"), dtype=np.uint8)
        preview = preview_u8.astype(np.float32)
        preview *= np.float32(1.0 / 255.0)
        return preview

    def set_preview_master_box(self, box: Tuple[int, int]) -> bool:
        """Resize the preview master, rebuilding a loaded one to the new box.

        Returns True when the master of the currently loaded image was
        rebuilt, so the caller can re-render the live preview. The rebuild is
        built before the swap and guarded on ``session_id`` so a concurrent
        load always wins and preview workers never observe a missing master.
        """
        new_box = (max(1, int(box[0])), max(1, int(box[1])))
        with self._lock:
            if new_box == self.preview_master_box:
                return False
            self.preview_master_box = new_box
            self._preview_master_generation += 1
            if self.float_preview is None:
                # Nothing loaded (or preview-less session): the next load
                # picks up the new box on its own.
                return False
            session = self.session_id

        rebuilt = self._build_preview_master_from_source()
        if rebuilt is None:
            return False

        with self._lock:
            if self.session_id != session or self.preview_master_box != new_box:
                return False
            self.float_preview = rebuilt
            # Drop the cached quick frame; it was rendered at the old size.
            # _edits_rev is deliberately left alone: it feeds the live edit
            # session's dirty check, and resizing a buffer is not an edit.
            self._cached_preview = None
            self._cached_rev = -1
        return True

    def get_original_compare_preview_data(
        self,
        *,
        full_resolution: bool = False,
        max_long_edge: Optional[int] = None,
        output_size: Optional[Tuple[int, int]] = None,
    ) -> Optional[DecodedImage]:
        """Render the source image with only crop framing applied.

        ``max_long_edge`` caps the full-resolution render at display size,
        and ``output_size`` resizes the preview-sized render (aspect-guarded),
        so the compare frame matches the live preview's dimensions and
        toggling compare cannot nudge the fitted image.
        """
        if full_resolution:
            try:
                self._ensure_float_image()
            except RuntimeError:
                return None

        with self._lock:
            if full_resolution and self.float_image is None:
                return None
            # Share the master (never mutated in place) and let protect_input
            # copy only the cropped region; the preview branch builds its own
            # private array outside the lock, so it needs no protection.
            # Only cheap references are snapshotted here -- the actual preview
            # render happens after the lock is released (see below), since it
            # does a full thumbnail resize + color correction and must not
            # block other threads that need self._lock.
            base = self.float_image if full_resolution else None
            edits = self._crop_only_edits(dict(self.current_edits))
            icc_bytes = (
                self.original_image.info.get("icc_profile")
                if self.original_image is not None
                else None
            )

        if not full_resolution:
            base = self._float_preview_from_master()

        if base is None:
            return None

        decoded = self._render_decoded_from_float(
            base,
            edits=edits,
            for_export=full_resolution,
            apply_loupe_color=True,
            icc_bytes=icc_bytes,
            cache_context={},
            downscale_long_edge=max_long_edge if full_resolution else None,
            protect_input=full_resolution,
        )
        return self._resize_decoded_for_display(decoded, output_size)

    def get_preview_data(self) -> Optional[DecodedImage]:
        """Apply current edits and return the data as a DecodedImage."""
        return self.get_preview_data_cached()

    def geometry_base_shape(self) -> Optional[Tuple[int, int]]:
        """Full-resolution oriented base shape for ``geometry_affine``."""
        with self._lock:
            for arr in (self.float_image, self.float_preview):
                if arr is not None:
                    return arr.shape[:2]
        return None

    def get_edit_value(self, key: str, default: Any = None) -> Any:
        """Thread-safe retrieval of an edit parameter."""
        with self._lock:
            return self.current_edits.get(key, default)

    def set_local_layers(self, layers: List[Dict[str, Any]]) -> None:
        """Replace the dodge & burn layer list.

        The list and its dicts are never mutated after this call (callers
        build new ones), so shallow edit snapshots stay consistent.
        """
        with self._lock:
            self.current_edits["local_layers"] = layers
            self._edits_rev += 1

    def touch_local_masks(self) -> None:
        """Invalidate renders after a stroke change in ``_mask_assets``."""
        with self._lock:
            self._edits_rev += 1

    def invalidate_render_cache(self) -> None:
        """Discard rendered pixels without recording a user edit."""
        with self._lock:
            self._render_cache_generation += 1
            self._cached_preview = None
            self._cached_rev = -1

    def set_white_balance(
        self,
        by: float,
        mg: float,
        *,
        curve: Optional[Knots] = None,
        chart: str = "",
        plain: bool = False,
    ) -> bool:
        """Set a Temp and Tint measured on this photo, as one edit.

        They fit the light behind the photo's own tone curve, so the recipe
        takes that curve too (Temp / Tint moved by hand keep the recipe's).
        ``curve`` replaces the photo's curve, when a chart just measured it;
        ``chart`` names the chart photo; without one the recipe says that no
        chart was used. ``plain`` leaves the curve out.
        """
        with self._lock:
            self.tone_curve_version(self.current_edits)
            if curve is not None and self._scene_look is None:
                self.photo_curve = curve
            new = {
                "white_balance_by": float(by),
                "white_balance_mg": float(mg),
                "white_balance_curve": None if plain else self.photo_curve,
                "white_balance_chart": chart or NO_COLOR_CHART,
            }
            if all(self.current_edits.get(key) == value for key, value in new.items()):
                return False
            self.current_edits.update(new)
            self._edits_rev += 1
            return True

    def set_edit_param(self, key: str, value: Any) -> bool:
        """Update a single edit parameter."""
        with self._lock:
            self.tone_curve_version(self.current_edits)
            if key == "tone_curve_version":
                value = _resolve_tone_curve_version(value)
            if key == "rotation":
                # Guard against arbitrary angles in 'rotation'. It expects 90-degree steps.
                # For arbitrary rotation (drag to rotate), use 'straighten_angle'.
                try:
                    current_val = int(self.current_edits.get(key, 0)) % 360
                    # Round to nearest 90 degrees
                    val_deg = float(value)
                    rounded_deg = round(val_deg / 90.0) * 90
                    final_val = int(rounded_deg) % 360

                    # Called on every navigation keypress (even when idle),
                    # so bail out before touching crop_box/_edits_rev if the
                    # rotation isn't actually changing.
                    if final_val == current_val:
                        return False

                    if abs(val_deg - rounded_deg) > 1.0:
                        log.warning(
                            "'rotation' received %s. Rounding to %d. Use 'straighten_angle' for free rotation.",
                            value,
                            final_val,
                        )

                    crop_box = self.current_edits.get("crop_box")
                    self.current_edits["crop_box"] = (
                        self._rotate_crop_box_for_rotation_change(
                            crop_box,
                            current_val,
                            final_val,
                        )
                    )
                    self.current_edits[key] = final_val
                    self._edits_rev += 1
                    return True
                except (ValueError, TypeError) as e:
                    log.warning("Invalid value for rotation %r: %s", value, e)
                    return False

            if key == "crop_box":
                # The crop box has its own normalization (a full-frame box
                # becomes None); route it there instead of silently ignoring.
                return self.set_crop_box(value)

            if key in self.current_edits:
                # Check for floating point equality to prevent cache thrashing
                new_val = value
                current_val = self.current_edits.get(key)

                # Try to compare as floats if possible
                try:
                    vf = float(new_val)
                    cf = float(current_val)
                    if math.isclose(vf, cf, rel_tol=1e-5, abs_tol=1e-7):
                        return False
                except (ValueError, TypeError):
                    # Fallback to direct equality
                    if current_val == new_val:
                        return False

                self.current_edits[key] = value
                if key in ("white_balance_by", "white_balance_mg") and not (
                    self.current_edits["white_balance_by"]
                    or self.current_edits["white_balance_mg"]
                ):
                    self.current_edits["white_balance_chart"] = ""
                self._edits_rev += 1
                return True
            return False

    @staticmethod
    def _apply_shadows_linear(arr: np.ndarray, shadows: float) -> np.ndarray:
        """Shadows slider in linear light: gain below mid-gray luminance."""
        if abs(shadows) <= 0.001:
            return arr
        lum = arr[:, :, 0] * 0.2126 + arr[:, :, 1] * 0.7152 + arr[:, :, 2] * 0.0722
        lum = np.clip(lum, 1e-10, None)
        shadow_mask = _smoothstep01(1.0 - lum / 0.18)  # 0.18 = linear mid-gray
        shadow_factor = 1.0 + (shadows * 0.5) * shadow_mask
        return arr * np.expand_dims(shadow_factor, axis=2)

    def _apply_highlights_shadows(
        self,
        linear: np.ndarray,
        highlights: float,
        shadows: float,
    ) -> np.ndarray:
        """Apply Shadows, then Highlights, to a linear-light RGB array.

        Highlights is an edge-aware local tone operator (see
        ``math_utils.compute_highlight_base``): negative values darken bright
        regions while keeping -- and mildly boosting -- the texture inside
        them; positive values brighten them.

        Args:
            linear: Float32 RGB array (H, W, 3) in linear light, may exceed 1.0
            highlights: -1.0 to 1.0, negative recovers highlights, positive boosts
            shadows: -1.0 to 1.0, positive lifts shadows, negative crushes

        Returns:
            Adjusted float32 RGB array (linear)
        """
        arr = self._apply_shadows_linear(linear, shadows)
        if abs(highlights) > 0.001:
            p, base, headroom = compute_highlight_base(arr)
            arr = apply_highlight_tone(arr, highlights, base, headroom, p=p)
        return arr

    def set_crop_box(self, crop_box: Tuple[int, int, int, int]):
        """Set the normalized crop box (left, top, right, bottom) from 0-1000.

        A full-frame box (0, 0, 1000, 1000) is normalized to ``None`` here so
        every caller sees the same "no crop" representation that
        ``_apply_edits`` treats as fill-free autocrop geometry.
        """
        normalized: Optional[Tuple[int, int, int, int]] = crop_box
        if crop_box is not None:
            try:
                if tuple(float(v) for v in crop_box) == (0.0, 0.0, 1000.0, 1000.0):
                    normalized = None
            except (TypeError, ValueError):
                pass
        with self._lock:
            if self.current_edits.get("crop_box") == normalized:
                return False
            self.current_edits["crop_box"] = normalized
            self._edits_rev += 1
            return True

    def map_crop_draft_to_source(
        self,
        draft_box: Tuple[int, int, int, int],
        base_crop_box: Optional[Tuple[int, int, int, int]],
        base_straighten_angle: float,
    ) -> Optional[Tuple[int, int, int, int]]:
        """Map a crop box drawn on the displayed render back into source space.

        ``draft_box`` is normalized 0-1000 against the image shown when crop
        mode was entered: the render produced by ``base_crop_box`` +
        ``base_straighten_angle``. The result is normalized to source space
        (post 90-degree rotation, pre-straighten) — the space
        ``current_edits["crop_box"]`` uses. With a committed straighten the
        display is a rotated, fill-trimmed window onto the source, so a
        linear composition into the committed box selects the wrong region;
        this replicates the render geometry and inverts it.
        """
        if draft_box is None:
            return None
        try:
            draft = tuple(float(v) for v in draft_box)
        except (TypeError, ValueError):
            return None
        if len(draft) != 4:
            return None
        if base_crop_box is not None and tuple(base_crop_box) == (0, 0, 1000, 1000):
            base_crop_box = None

        def _finalize(values: tuple) -> Tuple[int, int, int, int]:
            left, top, right, bottom = (int(round(v)) for v in values)
            left, right = min(left, right), max(left, right)
            top, bottom = min(top, bottom), max(top, bottom)
            left = max(0, min(1000, left))
            top = max(0, min(1000, top))
            right = max(0, min(1000, right))
            bottom = max(0, min(1000, bottom))
            if right <= left:
                right = min(1000, left + 1)
            if bottom <= top:
                bottom = min(1000, top + 1)
            return left, top, right, bottom

        with self._lock:
            original = self.original_image
            try:
                rotation = int(self.current_edits.get("rotation", 0) or 0) % 360
            except (TypeError, ValueError):
                rotation = 0

        if abs(base_straighten_angle) <= 0.001 or original is None:
            # The display is an unrotated window: plain linear composition.
            if base_crop_box is None:
                return _finalize(draft)
            base_left, base_top, base_right, base_bottom = (
                float(v) for v in base_crop_box
            )
            base_w = base_right - base_left
            base_h = base_bottom - base_top
            if base_w <= 0 or base_h <= 0:
                return _finalize(draft)
            return _finalize(
                (
                    base_left + base_w * draft[0] / 1000.0,
                    base_top + base_h * draft[1] / 1000.0,
                    base_left + base_w * draft[2] / 1000.0,
                    base_top + base_h * draft[3] / 1000.0,
                )
            )

        src_w, src_h = original.size
        if rotation in (90, 270):
            src_w, src_h = src_h, src_w
        if src_w <= 0 or src_h <= 0:
            return _finalize(draft)

        canvas_w, canvas_h = _expanded_canvas_size(src_w, src_h, base_straighten_angle)

        # The rect of the expanded canvas that was displayed (same geometry
        # the renderer uses in _apply_edits).
        if base_crop_box is None:
            angle_rad = math.radians(base_straighten_angle)
            cw, ch = _rotated_rect_with_max_area(src_w, src_h, angle_rad)
            d_left, d_top, d_right, d_bottom = _autocrop_canvas_rect(
                cw, ch, canvas_w, canvas_h, base_straighten_angle
            )
        else:
            d_left, d_top, d_right, d_bottom = _crop_box_canvas_rect(
                tuple(float(v) for v in base_crop_box),
                src_w,
                src_h,
                base_straighten_angle,
                canvas_w,
                canvas_h,
            )

        disp_w = d_right - d_left
        disp_h = d_bottom - d_top
        if disp_w <= 0 or disp_h <= 0:
            return _finalize(draft)

        # Draft rect in canvas pixels.
        c_left = d_left + disp_w * draft[0] / 1000.0
        c_top = d_top + disp_h * draft[1] / 1000.0
        c_right = d_left + disp_w * draft[2] / 1000.0
        c_bottom = d_top + disp_h * draft[3] / 1000.0

        angle_rad = math.radians(base_straighten_angle)

        # Exact inverse of the renderer's geometry: a source box renders as
        # an upright rect of the box's dimensions (swapped at odd 90-degree
        # multiples) centered where the box center lands. So the source box
        # takes the drawn rect's dimensions (swapped back) and is centered at
        # the drawn rect's center inverse-rotated into source space — which
        # makes repeated crop sessions compose exactly.
        target_w = c_right - c_left
        target_h = c_bottom - c_top
        if round(base_straighten_angle / 90.0) % 2:
            target_w, target_h = target_h, target_w

        dx = (c_left + c_right) / 2.0 - canvas_w / 2.0
        dy = (c_top + c_bottom) / 2.0 - canvas_h / 2.0
        inv_cos, inv_sin = math.cos(-angle_rad), math.sin(-angle_rad)
        scx = dx * inv_cos - dy * inv_sin + src_w / 2.0
        scy = dx * inv_sin + dy * inv_cos + src_h / 2.0
        left = max(0.0, scx - target_w / 2.0)
        top = max(0.0, scy - target_h / 2.0)
        right = min(float(src_w), scx + target_w / 2.0)
        bottom = min(float(src_h), scy + target_h / 2.0)

        return _finalize(
            (
                left * 1000.0 / src_w,
                top * 1000.0 / src_h,
                right * 1000.0 / src_w,
                bottom * 1000.0 / src_h,
            )
        )

    @staticmethod
    def _tiff_metadata_tags(
        exif_bytes: Optional[bytes], icc_bytes: Optional[bytes]
    ) -> list[tuple]:
        """Build safe TIFF tags, excluding pixel-layout and geometry metadata."""
        tags: list[tuple] = []
        if icc_bytes:
            tags.append((34675, "B", len(icc_bytes), icc_bytes, False))

        # These descriptive/capture tags remain meaningful after crop/rotation.
        # Geometry, thumbnail, strip, dimension, and resolution tags are
        # deliberately regenerated by tifffile instead of copied from source.
        safe_ascii_tags = {
            270,  # ImageDescription
            271,  # Make
            272,  # Model
            305,  # Software
            306,  # DateTime
            315,  # Artist
            33432,  # Copyright
            36867,  # DateTimeOriginal
            36868,  # DateTimeDigitized
            42036,  # LensModel
        }
        safe_unsigned_rational_tags = {
            33434,  # ExposureTime
            33437,  # FNumber
            37378,  # ApertureValue
            37381,  # MaxApertureValue
            37382,  # SubjectDistance
            37386,  # FocalLength
            41988,  # DigitalZoomRatio
        }
        safe_signed_rational_tags = {
            37377,  # ShutterSpeedValue
            37379,  # BrightnessValue
            37380,  # ExposureBiasValue
        }
        safe_integer_tags = {
            34850,  # ExposureProgram
            34855,  # PhotographicSensitivity / ISO
            34864,  # SensitivityType
            37383,  # MeteringMode
            37384,  # LightSource
            37385,  # Flash
            41495,  # SensingMethod
            41986,  # ExposureMode
            41987,  # WhiteBalance
            41989,  # FocalLengthIn35mmFilm
            41990,  # SceneCaptureType
            41991,  # GainControl
            41992,  # Contrast
            41993,  # Saturation
            41994,  # Sharpness
        }
        safe_byte_tags = {
            36864,  # ExifVersion
            40960,  # FlashpixVersion
        }

        def _rational_pair(value: Any, *, signed: bool) -> tuple[int, int]:
            numerator = getattr(value, "numerator", None)
            denominator = getattr(value, "denominator", None)
            if numerator is None or denominator is None:
                if isinstance(value, (tuple, list)) and len(value) == 2:
                    numerator, denominator = value
                else:
                    fraction = Fraction(float(value)).limit_denominator(1_000_000)
                    numerator, denominator = fraction.numerator, fraction.denominator
            numerator = int(numerator)
            denominator = int(denominator)
            if denominator == 0:
                raise ValueError("EXIF rational denominator is zero")
            if not signed and numerator < 0:
                raise ValueError("unsigned EXIF rational is negative")
            return numerator, denominator

        if exif_bytes:
            values = {}
            try:
                exif = Image.Exif()
                exif.load(exif_bytes)
                values.update(exif.items())
            except Exception:
                log.debug("Could not read TIFF EXIF metadata", exc_info=True)
            else:
                try:
                    exif_ifd = exif.get_ifd(0x8769)
                    if exif_ifd:
                        values.update(exif_ifd)
                except Exception:
                    log.debug("Could not read TIFF ExifIFD metadata", exc_info=True)

            for tag_id in safe_ascii_tags:
                value = values.get(tag_id)
                if value is not None:
                    try:
                        ascii_value = str(value).encode("ascii", "replace").decode()
                        tags.append((tag_id, "s", 0, ascii_value, False))
                    except (TypeError, ValueError, OverflowError):
                        log.debug(
                            "Skipping malformed EXIF tag %d", tag_id, exc_info=True
                        )
            for tag_id in safe_unsigned_rational_tags:
                value = values.get(tag_id)
                if value is not None:
                    try:
                        tags.append(
                            (
                                tag_id,
                                "2I",
                                1,
                                _rational_pair(value, signed=False),
                                False,
                            )
                        )
                    except (TypeError, ValueError, OverflowError):
                        log.debug(
                            "Skipping malformed EXIF tag %d", tag_id, exc_info=True
                        )
            for tag_id in safe_signed_rational_tags:
                value = values.get(tag_id)
                if value is not None:
                    try:
                        tags.append(
                            (
                                tag_id,
                                "2i",
                                1,
                                _rational_pair(value, signed=True),
                                False,
                            )
                        )
                    except (TypeError, ValueError, OverflowError):
                        log.debug(
                            "Skipping malformed EXIF tag %d", tag_id, exc_info=True
                        )
            for tag_id in safe_integer_tags:
                value = values.get(tag_id)
                if value is not None:
                    try:
                        integer = int(value)
                        if not 0 <= integer <= 0xFFFFFFFF:
                            raise ValueError("EXIF integer is outside TIFF range")
                        dtype = "H" if 0 <= integer <= 0xFFFF else "I"
                        tags.append((tag_id, dtype, 1, integer, False))
                    except (TypeError, ValueError, OverflowError):
                        log.debug(
                            "Skipping malformed EXIF tag %d", tag_id, exc_info=True
                        )
            for tag_id in safe_byte_tags:
                value = values.get(tag_id)
                if value is not None:
                    try:
                        byte_value = bytes(value)
                        tags.append((tag_id, "B", len(byte_value), byte_value, False))
                    except (TypeError, ValueError, OverflowError):
                        log.debug(
                            "Skipping malformed EXIF tag %d", tag_id, exc_info=True
                        )

        # Orientation is always normalized because export bakes geometry into pixels.
        tags.append((274, "H", 1, 1, False))
        return tags

    def _write_tiff_16bit(
        self,
        path: Path,
        arr_float: np.ndarray,
        *,
        exif_bytes: Optional[bytes] = None,
        icc_bytes: Optional[bytes] = None,
    ) -> None:
        """Write 16-bit RGB TIFF pixels plus sanitized ICC/EXIF metadata."""
        if arr_float.ndim != 3 or arr_float.shape[2] != 3:
            raise ValueError("Only RGB supported for TIFF writer")

        try:
            import tifffile
        except ImportError as exc:
            raise RuntimeError(
                "Saving metadata-preserving TIFF requires tifffile"
            ) from exc

        arr = np.rint(np.clip(arr_float, 0.0, 1.0) * 65535).astype(np.uint16)
        tifffile.imwrite(
            path,
            arr,
            photometric="rgb",
            compression=None,
            metadata=None,
            extratags=self._tiff_metadata_tags(exif_bytes, icc_bytes),
        )

    def _get_sanitized_exif_bytes(self) -> Optional[bytes]:
        """
        Returns EXIF bytes with Orientation reset to 1 (Normal).
        Used when we've baked rotation/straightening into the pixels.

        Prefers cached source EXIF (from paired JPEG) if available,
        otherwise falls back to the current original_image's EXIF.

        If sanitization or serialization fails, returns None (drops EXIF)
        to prevent incorrect "double rotation" in viewers.

        Returns:
            bytes object of EXIF data, or None if sanitization/serialization failed.
        """
        try:
            exif = None

            # 1. Try to build an Exif object from raw bytes (best: preserves all tags)
            if self._source_exif_bytes and hasattr(Image, "Exif"):
                try:
                    ex = Image.Exif()
                    if hasattr(ex, "load"):
                        ex.load(self._source_exif_bytes)
                        exif = ex
                except Exception:
                    exif = None

            # 2. Fallback: pull EXIF from the loaded image (may be partial, but usually ok)
            if exif is None and self.original_image is not None:
                try:
                    exif = self.original_image.getexif()
                except Exception:
                    exif = None

            if exif is None:
                return None

            # 3. Orientation tag (0x0112)
            orientation_tag = 0x0112
            try:
                # Pillow 9.1.0+ has ExifTags.Base.Orientation
                orientation_tag = ExifTags.Base.Orientation
            except Exception:
                pass

            # 4. Reset Orientation to 1 (Normal)
            exif[orientation_tag] = 1

            # 5. Guard for tobytes()
            if not hasattr(exif, "tobytes"):
                log.warning(
                    "EXIF object has no tobytes() method, dropping EXIF to prevent rotation issues."
                )
                return None

            try:
                return exif.tobytes()
            except Exception as e:
                log.warning(
                    "Failed to serialize sanitized EXIF: %s. Dropping EXIF to prevent rotation issues.",
                    e,
                )
                return None
        except Exception as e:
            log.warning("Failed to sanitize EXIF orientation: %s. Dropping EXIF.", e)
            return None

    def _ensure_float_image(self) -> None:
        """Ensure self.float_image exists. Needed when load_image(preview_only=True)."""
        # 1. Quick check under lock
        with self._lock:
            if self.float_image is not None:
                return
            if self.original_image is None:
                raise RuntimeError("No image loaded")
            # Snapshot original image to convert outside lock
            original_ref = self.original_image

        # 2. Expensive conversion outside lock
        rgb = original_ref.convert("RGB")
        float_arr = np.asarray(rgb).astype(np.float32)
        float_arr *= np.float32(1.0 / 255.0)

        # 3. Store result under lock (checking if someone beat us to it, or if image changed)
        with self._lock:
            # Only assign if original_image hasn't changed
            if self.original_image is original_ref:
                if self.float_image is None:
                    self.float_image = float_arr

    def snapshot_for_export(
        self,
        write_developed_jpg: bool = False,
        developed_path: Optional[Path] = None,
        save_target_path: Optional[Path] = None,
        no_backup: bool = False,
    ) -> Dict[str, Any]:
        """Capture an immutable export snapshot on the calling thread.

        no_backup: write the target without keeping a -backup copy of it
        (RAW mode: the target is the developed JPG, re-rendered from the
        unchanged scene develop whenever the edits are replayed).

        Must be called on the main thread BEFORE submitting to a background
        executor.  The returned dict contains everything needed to produce the
        final output — no live ``ImageEditor`` state is required afterwards.

        Returns:
            A dict with all export-critical data.

        Raises:
            RuntimeError: If preconditions are not met (no path, no image).
        """
        if self.current_filepath is None:
            raise RuntimeError("No file path set")
        if self.original_image is None:
            raise RuntimeError("No image loaded")

        # Refuse unknown recipes before allocating or preparing save metadata.
        with self._lock:
            self.tone_curve_version(self.current_edits)

        # Ensure float master exists (preview_only loads may not have it)
        self._ensure_float_image()

        with self._lock:
            if self.float_image is None:
                raise RuntimeError("snapshot_for_export called with no float_image")

            # --- Source image ---
            # Always shared, never copied here: this runs on the UI thread
            # (navigation flush, save), and a full-resolution float copy is
            # ~240 MB, which stalls for seconds under memory pressure.
            # float_image is only ever reassigned, never mutated in place, and
            # save_from_snapshot renders with protect_input=True, so any copy
            # the edits need happens on the save worker instead.
            source_arr = self.float_image

            source_shape = self.float_image.shape[:2]  # for debug logging

            # --- Edits (shallow dict copy) ---
            edits_snapshot = self.current_edits.copy()

            # --- Dodge & burn stroke masks ---
            # Deep copies, minus any half-painted stroke, so the save worker
            # never reads MaskData the GUI thread is still painting into.
            mask_assets_snapshot = {}
            for key, mask in self._mask_assets.items():
                if mask is None:
                    continue
                mask_copy = copy.deepcopy(mask)
                mask_copy.live_stroke = None
                mask_assets_snapshot[key] = mask_copy

            # --- Stack paint inputs (immutable objects; copy the dict) ---
            stack_sources_snapshot = dict(self._stack_sources)
            halo_results_snapshot = dict(self._halo_results)
            depth_map_snapshot = self._depth_map

            # --- Paths ---
            filepath_snapshot = self.current_filepath
            source_filepath_snapshot = self.source_filepath or self.current_filepath

            # --- EXIF (may read original_image and _source_exif_bytes) ---
            main_exif = self._get_sanitized_exif_bytes()
            source_exif = self._source_exif_bytes
            source_icc_bytes = self.original_image.info.get("icc_profile")
            levels_soft_knee = bool(self.levels_soft_knee)
            export_dither = bool(self.export_dither)
            scene_look = self._scene_look

        # Always an explicit dict, so the export never falls back to the live
        # self._mask_assets; a fresh raster cache keeps it off the preview's.
        mask_override = mask_assets_snapshot
        export_cache = LayerDensityCache()

        original_path = save_target_path if save_target_path else filepath_snapshot

        return {
            "source_arr": source_arr,
            "source_shape": source_shape,
            "edits": edits_snapshot,
            "mask_override": mask_override,
            "export_cache": export_cache,
            "original_path": original_path,
            "filepath_snapshot": filepath_snapshot,
            "source_filepath": source_filepath_snapshot,
            "current_mtime": self.current_mtime,
            "bit_depth": self.bit_depth,
            "main_exif": main_exif,
            "source_exif": source_exif,
            "source_icc_bytes": source_icc_bytes,
            "levels_soft_knee": levels_soft_knee,
            "export_dither": export_dither,
            "write_developed_jpg": write_developed_jpg,
            "developed_path": developed_path,
            "mask_assets": mask_assets_snapshot,
            "stack_sources": stack_sources_snapshot,
            "halo_results": halo_results_snapshot,
            "depth_map": depth_map_snapshot,
            "scene_look": scene_look,
            "no_backup": bool(no_backup),
            # Optional callable(name) -> Path the controller may add so the
            # save worker can load stack inputs that were not loaded yet.
            "stack_source_resolver": None,
        }

    def _dither_for_export(
        self,
        final_float: np.ndarray,
        edits: Dict[str, Any],
        *,
        enabled: Optional[bool] = None,
    ) -> np.ndarray:
        """Add ±1 LSB TPDF dither before 8-bit quantization when warranted.

        A strong blacks/whites stretch amplifies the source's 8-bit
        quantization steps into visible banding (skies, gradients). Triangular
        noise decorrelates the quantization error and hides the bands. The
        noise plane is shared across channels (luminance-only, no chroma
        speckle) and the RNG is seeded so identical edits export identical
        bytes. Returns a new array; the input snapshot buffer is not mutated.
        """
        use_dither = self.export_dither if enabled is None else bool(enabled)
        if not use_dither:
            return final_float
        try:
            blacks = float(edits.get("blacks", 0.0))
            whites = float(edits.get("whites", 0.0))
        except (TypeError, ValueError):
            return final_float
        bp, wp = _levels_endpoints(blacks, whites)
        gain = 1.0 / (wp - bp)
        if gain < _EXPORT_DITHER_MIN_GAIN:
            return final_float

        h, w = final_float.shape[:2]
        rng = np.random.default_rng(0x5EED)
        noise = rng.random((h, w), dtype=np.float32)
        noise -= rng.random((h, w), dtype=np.float32)
        noise *= 1.0 / 255.0
        log.debug(
            "[EXPORT_DITHER] applied TPDF dither (levels gain %.2f)",
            gain,
        )
        return final_float + noise[..., None]

    def save_from_snapshot(
        self, snapshot: Dict[str, Any]
    ) -> Tuple[Path, Optional[Path]]:
        """Run the full-resolution export from a pre-captured snapshot.

        This method is safe to call from a background thread — it does NOT
        read any live ``ImageEditor`` state for export-critical data.
        All mutable state comes from the *snapshot* dict produced by
        ``snapshot_for_export()``.

        Returns:
            A tuple of (saved_path, backup_path) on success.

        Raises:
            RuntimeError: If saving fails.
        """
        source_arr = snapshot["source_arr"]
        edits_snapshot = snapshot["edits"]
        mask_override = snapshot["mask_override"]
        export_cache = snapshot["export_cache"]
        original_path = snapshot["original_path"]
        main_exif = snapshot["main_exif"]
        source_exif = snapshot["source_exif"]
        source_icc_bytes = snapshot.get("source_icc_bytes")
        levels_soft_knee = bool(snapshot.get("levels_soft_knee", True))
        export_dither = bool(snapshot.get("export_dither", True))
        write_developed_jpg = snapshot["write_developed_jpg"]
        developed_path = snapshot["developed_path"]
        source_shape = snapshot["source_shape"]

        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()

        # 0. Stack inputs a painted layer needs but the preview never loaded
        # (e.g. a save right after reopening the photo) load here.
        stack_sources = self._stack_sources_for_export(
            edits_snapshot,
            mask_override,
            dict(snapshot.get("stack_sources") or {}),
            snapshot.get("stack_source_resolver"),
            source_arr,
        )
        # Halo corrections a layer needs but the preview has not finished
        # (or that are stale) are computed here.
        halo_results = self._halo_results_for_export(
            edits_snapshot,
            mask_override,
            dict(snapshot.get("halo_results") or {}),
            source_arr,
            stack_sources,
        )
        # The depth map a background selection needs but the preview has
        # not finished is computed here too.
        depth_map = self._depth_map_for_export(
            edits_snapshot,
            snapshot.get("depth_map"),
            source_arr,
            display=lambda arr: self.display_rgb_for_analysis(
                arr, snapshot.get("scene_look")
            ),
        )

        # 1. Apply edits to full resolution — uses only snapshot data
        # Use isolated snapshot context so background export doesn't pollute self._cached_*
        export_cache_context = {}
        final_float = self._apply_edits(
            source_arr,
            edits=edits_snapshot,
            for_export=True,
            levels_soft_knee_override=levels_soft_knee,
            mask_assets_override=mask_override,
            cache_override=export_cache,
            stack_sources_override=stack_sources,
            halo_results_override=halo_results,
            depth_map_override=depth_map,
            cache_context=export_cache_context,
            update_highlight_state=False,
            # The snapshot shares the live editor's float_image (see
            # snapshot_for_export); never write into it.
            protect_input=True,
            # 8-bit masters are built as u8/255 on every load/restore path.
            source_exact_u8=snapshot.get("bit_depth") == 8,
            # Explicit, so an export never picks up the live session's look.
            scene_look=snapshot.get("scene_look"),
        )  # (H,W,3) float32

        if _debug:
            t_edits = time.perf_counter()

        try:
            original_stat = original_path.stat()
        except FileNotFoundError:
            # A first save to a new file (RAW mode's developed JPG)
            original_stat = None
        except OSError as e:
            log.warning("Unable to read timestamps for %s: %s", original_path, e)
            original_stat = None

        temp_outputs: list[tuple[Path, Path]] = []
        try:
            # Encode every required output before creating the user backup or
            # replacing any live destination.
            is_tiff = original_path.suffix.lower() in [".tif", ".tiff"]

            # 8-bit outputs (main JPEG and/or developed JPG) share one
            # dithered buffer; the 16-bit TIFF path stays undithered.
            if not is_tiff or write_developed_jpg:
                dithered_float = self._dither_for_export(
                    final_float,
                    edits_snapshot,
                    enabled=export_dither,
                )
            else:
                dithered_float = final_float

            if is_tiff:
                tmp_path = original_path.with_name(
                    f".{original_path.stem}_{uuid.uuid4().hex[:8]}{original_path.suffix}"
                )
                temp_outputs.append((tmp_path, original_path))
                self._write_tiff_16bit(
                    tmp_path,
                    final_float,
                    exif_bytes=main_exif,
                    icc_bytes=source_icc_bytes,
                )
            else:
                arr_u8 = _float01_to_u8(dithered_float)
                img_u8 = Image.fromarray(arr_u8, mode="RGB")

                base_kwargs = _jpeg_save_options(
                    original_path,
                    snapshot.get("source_filepath"),
                    rotation=int(edits_snapshot.get("rotation", 0) or 0),
                )
                save_kwargs = dict(base_kwargs)
                if main_exif:
                    save_kwargs["exif"] = main_exif
                if source_icc_bytes:
                    save_kwargs["icc_profile"] = source_icc_bytes

                tmp_path = original_path.with_name(
                    f".{original_path.stem}_{uuid.uuid4().hex[:8]}{original_path.suffix}"
                )
                temp_outputs.append((tmp_path, original_path))
                try:
                    img_u8.save(tmp_path, **save_kwargs)
                except Exception as metadata_error:
                    # Invalid legacy EXIF should not prevent saving, but the
                    # source ICC profile must remain attached to source-space
                    # pixels or other applications will misinterpret color.
                    log.warning(
                        "JPEG metadata save failed for %s (%s); retrying without EXIF",
                        original_path,
                        metadata_error,
                    )
                    fallback_kwargs = dict(base_kwargs)
                    if source_icc_bytes:
                        fallback_kwargs["icc_profile"] = source_icc_bytes
                    img_u8.save(tmp_path, **fallback_kwargs)

            # 4. Save Sidecar JPG (-developed.jpg) — only when explicitly requested
            if write_developed_jpg:
                if developed_path is None:
                    stem = original_path.stem
                    if stem.lower().endswith("-working"):
                        stem = stem[:-8]
                    developed_path = original_path.with_name(f"{stem}-developed.jpg")

                rotation = edits_snapshot.get("rotation", 0)
                straighten_angle = float(edits_snapshot.get("straighten_angle", 0.0))
                transforms_applied = (rotation != 0) or (abs(straighten_angle) > 0.001)

                exif_bytes = None
                if transforms_applied:
                    exif_bytes = main_exif
                elif source_exif:
                    exif_bytes = sanitize_exif_orientation(source_exif)

                arr_u8 = _float01_to_u8(dithered_float)
                img_u8 = Image.fromarray(arr_u8)

                dev_kwargs = {"quality": 95}
                if exif_bytes:
                    dev_kwargs["exif"] = exif_bytes
                if source_icc_bytes:
                    dev_kwargs["icc_profile"] = source_icc_bytes

                tmp_dev = developed_path.with_name(
                    f".{developed_path.stem}_{uuid.uuid4().hex[:8]}{developed_path.suffix}"
                )
                temp_outputs.append((tmp_dev, developed_path))
                try:
                    img_u8.save(tmp_dev, **dev_kwargs)
                except Exception as metadata_error:
                    log.warning(
                        "Developed JPEG metadata save failed for %s (%s); "
                        "retrying without EXIF",
                        developed_path,
                        metadata_error,
                    )
                    fallback_kwargs = {"quality": 95}
                    if source_icc_bytes:
                        fallback_kwargs["icc_profile"] = source_icc_bytes
                    img_u8.save(tmp_dev, **fallback_kwargs)

            for tmp_output, _destination in temp_outputs:
                _validate_temp_output(tmp_output)
            if _debug:
                t_encode = time.perf_counter()

            # Preserve the existing user-visible undo backup semantics, but
            # create it only after all encoders have succeeded.
            if snapshot.get("no_backup"):
                backup_path = None
            else:
                backup_path = create_backup_file(original_path)
                if backup_path is None:
                    raise RuntimeError(f"Unable to create backup for {original_path}")
            if _debug:
                t_backup = time.perf_counter()

            _commit_temp_outputs(
                temp_outputs,
                rollback_sources=(
                    {original_path: backup_path} if backup_path is not None else None
                ),
            )

            if original_stat is not None:
                self._restore_file_times(original_path, original_stat)

            if _debug:
                t_write = time.perf_counter()
                h, w = source_shape
                # encode = JPEG encode + temp-file write + validation;
                # commit = atomic rename(s) + restoring the original mtime.
                log.debug(
                    "[SAVE_IMAGE] apply_edits=%dms encode=%dms backup=%dms "
                    "commit=%dms total=%dms  (%dx%d, %s)",
                    int((t_edits - t0) * 1000),
                    int((t_encode - t_edits) * 1000),
                    int((t_backup - t_encode) * 1000),
                    int((t_write - t_backup) * 1000),
                    int((t_write - t0) * 1000),
                    w,
                    h,
                    original_path.name,
                )
            return original_path, backup_path

        except Exception as e:
            log.exception("Failed to save %s: %s", original_path, e)
            raise RuntimeError(f"Save failed: {e}") from e
        finally:
            for tmp_output, _destination in temp_outputs:
                tmp_output.unlink(missing_ok=True)

    @staticmethod
    def _depth_map_for_export(
        edits: Dict[str, Any],
        depth_map: Optional[DepthMap],
        source_arr: np.ndarray,
        display: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    ) -> Optional[DepthMap]:
        """The depth map the export needs; runs on the save worker.

        Computes it when the preview's is missing (a save right after
        selecting the background, or of a restored edit).  When it cannot be
        computed here (the model is not installed on this machine), depth
        layers apply only where they were painted, as the preview shows them,
        rather than failing the save.
        """
        if not edits_need_depth_map(edits):
            return None
        shape = tuple(source_arr.shape[:2])
        if depth_map is not None and depth_map.base_shape == shape:
            return depth_map
        from faststack.ai import depth as ai_depth
        from faststack.imaging.depth_select import compute_depth_map

        try:
            picture = display(source_arr) if display is not None else source_arr
            return compute_depth_map(picture, ai_depth.get_estimator().estimate)
        except ai_depth.DepthUnavailable as exc:
            log.warning(
                "Background selection left out of the saved photo: %s", exc
            )
        except Exception:  # pylint: disable=broad-exception-caught
            # ONNX Runtime, OpenCV or numpy failing on this photo: leave the
            # selection out rather than fail every save of it.
            log.exception("Background selection left out of the saved photo")
        return None

    @staticmethod
    def _halo_results_for_export(
        edits: Dict[str, Any],
        masks: Dict[str, MaskData],
        results: Dict[str, HaloResult],
        source_arr: np.ndarray,
        stack_sources: Dict[str, StackSource],
    ) -> Dict[str, HaloResult]:
        """Compute halo corrections the export needs; runs on the save worker.

        A layer whose correction cannot be computed here (the model is not
        installed on this machine, or its strokes cannot be analysed) is left
        out, as the preview leaves it out, rather than failing the save.
        """
        from faststack.imaging.halo_fix import (
            HaloFixError,
            compute_halo_fix,
            halo_base,
            halo_signature,
        )

        base: Optional[np.ndarray] = None
        for layer in halo_layers(edits):
            layer_id = layer["id"]
            signature = halo_signature(
                masks.get(layer_id), edits, masks, stack_sources
            )
            if signature is None:
                results.pop(layer_id, None)
                continue
            have = results.get(layer_id)
            if (
                have is not None
                and have.signature == signature
                and have.base_shape == tuple(source_arr.shape[:2])
            ):
                continue
            from faststack.ai.inpaint import InpaintUnavailable, get_inpainter

            try:
                inpainter = get_inpainter()
                if base is None:
                    base = halo_base(source_arr, edits, masks, stack_sources)
                result = compute_halo_fix(
                    base, masks[layer_id], signature, inpainter.inpaint
                )
            except (InpaintUnavailable, HaloFixError) as exc:
                log.warning(
                    "Halo removal layer %s left out of the saved photo: %s",
                    layer_id,
                    exc,
                )
                result = None
            except Exception:  # pylint: disable=broad-exception-caught
                # ONNX Runtime, OpenCV or numpy failing on these strokes: as
                # the preview does, leave the layer out rather than fail
                # every save of this photo.
                log.exception(
                    "Halo removal layer %s left out of the saved photo", layer_id
                )
                result = None
            if result is None:
                results.pop(layer_id, None)
            else:
                results[layer_id] = result
        return results

    @staticmethod
    def _stack_sources_for_export(
        edits: Dict[str, Any],
        masks: Dict[str, MaskData],
        sources: Dict[str, StackSource],
        resolver: Optional[Callable[[str], Optional[Path]]],
        source_arr: np.ndarray,
    ) -> Dict[str, StackSource]:
        """Fill in stack inputs the export needs; runs on the save worker."""
        for layer in stack_layers(edits):
            name = layer["source"]
            mask = masks.get(layer["id"])
            if (
                name == STACK_OUTPUT_SOURCE
                or name in sources
                or mask is None
                or not mask.has_strokes()
            ):
                continue
            path = resolver(name) if resolver is not None else None
            if path is None:
                raise RuntimeError(
                    f"Stack input {name} is unavailable; the painted layer was not saved"
                )
            try:
                sources[name] = load_stack_source(path, source_arr)
            except (OSError, StackAlignError) as exc:
                raise RuntimeError(
                    f"Stack input {name} could not be rendered; "
                    "the painted layer was not saved"
                ) from exc
        return sources

    def save_image(
        self,
        write_developed_jpg: bool = False,
        developed_path: Optional[Path] = None,
        save_target_path: Optional[Path] = None,
    ) -> Tuple[Path, Path]:
        """Saves the edited image, backing up the original.

        Convenience wrapper that calls ``snapshot_for_export()`` then
        ``save_from_snapshot()`` in sequence.  Kept for backward compatibility
        and direct (non-background) save paths.

        Args:
            write_developed_jpg: If True, also create a `-developed.jpg` sidecar file.
            developed_path: Optional explicit path for the developed JPG.
            save_target_path: Optional override for the output path.

        Returns:
            A tuple of (saved_path, backup_path) on success.

        Raises:
            RuntimeError: If preconditions are not met or saving fails.
        """
        snapshot = self.snapshot_for_export(
            write_developed_jpg=write_developed_jpg,
            developed_path=developed_path,
            save_target_path=save_target_path,
        )
        return self.save_from_snapshot(snapshot)

    def _save_u8_pil_image(
        self, img_u8: Image.Image, original_path: Path, log_prefix: str
    ) -> Tuple[Path, Path]:
        """Save a prepared uint8 RGB image with backup and atomic replacement."""
        try:
            original_stat = original_path.stat()
        except OSError:
            original_stat = None

        exif_bytes = self._get_sanitized_exif_bytes()
        icc_bytes = (
            self.original_image.info.get("icc_profile")
            if self.original_image is not None
            else None
        )
        # The fast paths never rotate, so the source's layout fits as it is.
        base_kwargs = _jpeg_save_options(
            original_path, self.source_filepath or self.current_filepath
        )
        save_kwargs = dict(base_kwargs)
        if exif_bytes:
            save_kwargs["exif"] = exif_bytes
        if icc_bytes:
            save_kwargs["icc_profile"] = icc_bytes

        tmp_path = original_path.with_name(
            f"{original_path.stem}.__faststack_tmp__{uuid.uuid4().hex}{original_path.suffix}"
        )
        try:
            try:
                img_u8.save(tmp_path, **save_kwargs)
            except Exception as metadata_error:
                log.warning(
                    "%s metadata save failed for %s (%s); retrying without EXIF",
                    log_prefix,
                    original_path,
                    metadata_error,
                )
                fallback_kwargs = dict(base_kwargs)
                if icc_bytes:
                    fallback_kwargs["icc_profile"] = icc_bytes
                img_u8.save(tmp_path, **fallback_kwargs)
            _validate_temp_output(tmp_path)
            # Back up only once the new encode exists, so a failed encode does
            # not leave a spurious -backup file behind.
            backup_path = create_backup_file(original_path)
            if backup_path is None:
                raise RuntimeError(f"Unable to create backup for {original_path}")
            _safe_replace(tmp_path, original_path)
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

        if original_stat is not None:
            self._restore_file_times(original_path, original_stat)

        log.debug("%s saved via uint8 fast path: %s", log_prefix, original_path.name)
        return original_path, backup_path

    def save_image_uint8_levels(
        self,
        save_target_path: Optional[Path] = None,
    ) -> Optional[Tuple[Path, Path]]:
        """Fast-path save using a uint8 LUT for levels-only edits.

        Instead of float_convert -> _apply_edits -> uint8, builds a 256-entry
        lookup table from the blacks/whites levels formula and applies it
        directly to the original uint8 PIL image data.

        Args:
            save_target_path: Optional override for the output path (variant save).

        Returns:
            (saved_path, backup_path) on success, None if the fast path is not
            applicable (TIFF, missing image, non-levels edits active).
        """
        if self.original_image is None or self.current_filepath is None:
            return None
        if self._scene_look is not None or self.bit_depth != 8:
            return None  # the LUT reads 8-bit pixels

        original_path = save_target_path if save_target_path else self.current_filepath

        # TIFF needs 16-bit pipeline
        if original_path.suffix.lower() in (".tif", ".tiff"):
            return None

        # Only applicable when blacks/whites are the sole active edits
        with self._lock:
            edits = self.current_edits.copy()

        for key, default in self._initial_edits().items():
            if key in ("blacks", "whites", *_NOT_PIXEL_KEYS):
                continue
            val = edits.get(key, default)
            if isinstance(default, float):
                try:
                    if abs(float(val) - float(default)) > 0.001:
                        return None
                except (TypeError, ValueError):
                    return None
            elif val != default:
                return None

        self.tone_curve_version(edits)
        try:
            blacks = float(edits.get("blacks", 0.0))
            whites = float(edits.get("whites", 0.0))
        except (TypeError, ValueError):
            return None

        # Nothing to apply
        if abs(blacks) <= 0.001 and abs(whites) <= 0.001:
            return None

        bp, wp = _levels_endpoints(blacks, whites)

        # A LUT cannot dither (it is pointwise), so when the stretch is strong
        # enough to band 8-bit sources, decline the fast path and let the
        # float pipeline add TPDF dither during quantization.
        if self.export_dither and 1.0 / max(wp - bp, 1e-4) >= _EXPORT_DITHER_MIN_GAIN:
            return None

        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()

        # Build 768-entry LUT matching _apply_edits step 13 (cached by rounded key)
        cache_key = (round(blacks, 3), round(whites, 3), bool(self.levels_soft_knee))
        with self._lock:
            cached = self._cached_u8_lut
            if cached is not None and cached[0] == cache_key:
                lut_rgb = cached[1]
            else:
                lut_rgb = None

        if lut_rgb is None:
            lut = np.arange(256, dtype=np.float32) / 255.0
            lut = (lut - bp) / (wp - bp)
            if self.levels_soft_knee:
                lut = _apply_levels_soft_clip(lut)
            lut = np.clip(lut, 0.0, 1.0)
            # Round like the WB fast path and the float path do; truncation
            # made this path up to one level darker than the others.
            lut_rgb = np.rint(lut * 255.0).astype(np.uint8).tolist() * 3  # 768 entries
            with self._lock:
                self._cached_u8_lut = (cache_key, lut_rgb)

        # Apply LUT via Pillow .point() — single C call, no large NumPy allocation
        rgb_img = self.original_image
        if rgb_img.mode != "RGB":
            rgb_img = rgb_img.convert("RGB")
        img_u8 = rgb_img.point(lut_rgb)

        if _debug:
            t_lut = time.perf_counter()

        save_result = self._save_u8_pil_image(
            img_u8, original_path, log_prefix="[SAVE_IMAGE_U8_LEVELS]"
        )

        if _debug:
            t_write = time.perf_counter()
            w, h = img_u8.size
            log.debug(
                "[SAVE_IMAGE_U8] lut+apply=%dms save+write=%dms total=%dms  (%dx%d, %s)",
                int((t_lut - t0) * 1000),
                int((t_write - t_lut) * 1000),
                int((t_write - t0) * 1000),
                w,
                h,
                original_path.name,
            )
        return save_result

    def save_image_uint8_white_balance(
        self,
        save_target_path: Optional[Path] = None,
    ) -> Optional[Tuple[Path, Path]]:
        """Fast-path save using per-channel LUTs for white-balance-only edits."""
        if self.original_image is None or self.current_filepath is None:
            return None
        if self._scene_look is not None or self.bit_depth != 8:
            return None  # the LUTs read 8-bit pixels

        original_path = save_target_path if save_target_path else self.current_filepath
        if original_path.suffix.lower() in (".tif", ".tiff"):
            return None

        with self._lock:
            edits = self.current_edits.copy()

        for key, default in self._initial_edits().items():
            if key in ("white_balance_by", "white_balance_mg", *_NOT_PIXEL_KEYS):
                continue
            val = edits.get(key, default)
            if isinstance(default, float):
                try:
                    if abs(float(val) - float(default)) > 0.001:
                        return None
                except (TypeError, ValueError):
                    return None
            elif val != default:
                return None

        self.tone_curve_version(edits)
        try:
            by = float(edits.get("white_balance_by", 0.0))
            mg = float(edits.get("white_balance_mg", 0.0))
        except (TypeError, ValueError):
            return None

        if abs(by) <= 0.001 and abs(mg) <= 0.001:
            return None

        _debug = log.isEnabledFor(logging.DEBUG)
        if _debug:
            t0 = time.perf_counter()

        curve = curve_of(edits)
        cache_key = (
            round(by, 3),
            round(mg, 3),
            None if curve is None else tuple(edits["white_balance_curve"]),
        )
        with self._lock:
            cached = self._cached_u8_wb_lut
            if cached is not None and cached[0] == cache_key:
                lut_rgb = cached[1]
            else:
                lut_rgb = None

        if lut_rgb is None:
            # Must match _apply_edits step 5 (luma-preserving gains).
            r_gain, g_gain, b_gain = _normalized_wb_gains(by * 0.5, mg * 0.5)
            r_gain = max(0.0, r_gain)
            g_gain = max(0.0, g_gain)
            b_gain = max(0.0, b_gain)

            if curve is not None:
                balanced = balanced_code_table(edits, (r_gain, g_gain, b_gain))
                lut_r, lut_g, lut_b = np.clip(_linear_to_srgb(balanced), 0.0, 1.0).T
            else:
                lut = np.arange(256, dtype=np.float32) / 255.0
                lut_linear = _srgb_to_linear(lut)
                lut_r = np.clip(_linear_to_srgb(lut_linear * r_gain), 0.0, 1.0)
                lut_g = np.clip(_linear_to_srgb(lut_linear * g_gain), 0.0, 1.0)
                lut_b = np.clip(_linear_to_srgb(lut_linear * b_gain), 0.0, 1.0)
            lut_rgb = (
                np.rint(lut_r * 255.0).astype(np.uint8).tolist()
                + np.rint(lut_g * 255.0).astype(np.uint8).tolist()
                + np.rint(lut_b * 255.0).astype(np.uint8).tolist()
            )
            with self._lock:
                self._cached_u8_wb_lut = (cache_key, lut_rgb)

        rgb_img = self.original_image
        if rgb_img.mode != "RGB":
            rgb_img = rgb_img.convert("RGB")
        img_u8 = rgb_img.point(lut_rgb)

        if _debug:
            t_lut = time.perf_counter()

        save_result = self._save_u8_pil_image(
            img_u8, original_path, log_prefix="[SAVE_IMAGE_U8_WB]"
        )

        if _debug:
            t_write = time.perf_counter()
            w, h = img_u8.size
            log.debug(
                "[SAVE_IMAGE_U8_WB] lut+apply=%dms write=%dms total=%dms  (%dx%d, %s)",
                int((t_lut - t0) * 1000),
                int((t_write - t_lut) * 1000),
                int((t_write - t0) * 1000),
                w,
                h,
                original_path.name,
            )
        return save_result

    def _restore_file_times(self, path: Path, original_stat: os.stat_result) -> None:
        """Best-effort restoration of access/modify timestamps after saving."""
        try:
            os.utime(path, (original_stat.st_atime, original_stat.st_mtime))
        except OSError as e:
            log.warning("Unable to restore timestamps for %s: %s", path, e)

    def rotate_image_cw(self):
        """Decreases the rotation edit parameter by 90° modulo 360 (clockwise)."""
        with self._lock:
            current = int(self.current_edits.get("rotation", 0)) % 360
            new_rotation = (current - 90) % 360
            self.current_edits["crop_box"] = self._rotate_crop_box_for_rotation_change(
                self.current_edits.get("crop_box"),
                current,
                new_rotation,
            )
            self.current_edits["rotation"] = new_rotation
            self._edits_rev += 1

    def rotate_image_ccw(self):
        """Increases the rotation edit parameter by 90° modulo 360 (counter-clockwise)."""
        with self._lock:
            current = int(self.current_edits.get("rotation", 0)) % 360
            new_rotation = (current + 90) % 360
            self.current_edits["crop_box"] = self._rotate_crop_box_for_rotation_change(
                self.current_edits.get("crop_box"),
                current,
                new_rotation,
            )
            self.current_edits["rotation"] = new_rotation
            self._edits_rev += 1


# Dictionary of ratios for QML dropdown
ASPECT_RATIOS = [
    {"name": name, "ratio": ratio} for name, ratio in INSTAGRAM_RATIOS.items()
]
