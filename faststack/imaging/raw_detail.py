"""Give a RAW develop the crispness of the camera's JPG.

A camera does more to its JPG than brightness and colour: it strengthens
structures a few pixels wide and quietens the finest grain. A RAW develop
without that looks soft and a little gritty next to its JPG. This module
measures what the camera did, in the sharpest parts of the photo, and does
the same to the scene-linear develop.

The picture's log-luminance is split into bands of detail by size. The bands
the camera strengthened are strengthened by the same factor where they stand
out of the noise; the finest band is only quietened, and only where it is
nothing but noise, so real fine detail the camera smoothed away stays. The
result is one factor per pixel for all three channels: colours, greys and
highlight headroom are kept.
"""

from __future__ import annotations

import logging
from typing import Optional, Sequence

import numpy as np

log = logging.getLogger(__name__)

# The bands lie between Gaussian blurs of these widths (pixels at full size).
# Band 0 is what is finer than the first.
BAND_SIGMAS = (1.0, 2.0, 4.0, 8.0)

# What an OM-1 does at its standard settings (median of 14 photos), for a
# RAW without a full-size camera JPG to measure.
DEFAULT_STRENGTHS = (0.20, 0.27, 0.13)

_MAX_STRENGTH = 0.8
_MIN_COHERENCE = 0.7  # below this the two pictures do not show the same detail
_FLAT_GRAIN = 0.55  # what is left of the finest band where it is only noise
_LOG_FLOOR = 2.0**-10  # scene light below this is shadow noise, not detail
_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

_TILE = 512
_TILES = 6
_WINDOW = 2048  # the fit looks at a part of the photo this size: enough, and fast


def _blur(plane: np.ndarray, sigma: float) -> np.ndarray:
    import cv2

    return cv2.GaussianBlur(plane, (0, 0), sigma, borderType=cv2.BORDER_REFLECT_101)


def _bands(plane: np.ndarray) -> tuple[list[np.ndarray], np.ndarray]:
    """plane split into bands, finest first, and the blurred rest."""
    bands = []
    current = plane
    for sigma in BAND_SIGMAS:
        blurred = _blur(current if sigma == BAND_SIGMAS[0] else plane, sigma)
        bands.append(current - blurred)
        current = blurred
    return bands, current


def _above_noise(band: np.ndarray, base: np.ndarray, sigma: float) -> np.ndarray:
    """0 where a band holds only noise, toward 1 where it holds detail.

    The noise at each brightness is what the quietest places of that
    brightness show.
    """
    import cv2

    height, width = band.shape
    # A smooth map: a quarter of the size holds all of it.
    size = (max(1, width // 4), max(1, height // 4))
    energy = _blur(cv2.resize(band * band, size, interpolation=cv2.INTER_AREA), sigma / 4)
    small_base = cv2.resize(base, size, interpolation=cv2.INTER_AREA)
    levels = np.quantile(small_base[::2, ::2], np.linspace(0.0, 1.0, 13))
    centres, noise = [], []
    for low, high in zip(levels, levels[1:]):
        inside = energy[(small_base >= low) & (small_base <= high)]
        if inside.size >= 64 and high > low:
            centres.append((low + high) / 2)
            noise.append(np.quantile(inside, 0.05))
    if not centres:
        return np.ones_like(band)
    floor = np.interp(small_base, centres, noise).astype(np.float32)
    # Energy of pure noise varies from place to place: four times the
    # quietest is still mostly noise.
    keep = energy / (energy + np.float32(4.0) * floor + np.float32(1e-9))
    return cv2.resize(keep, (width, height), interpolation=cv2.INTER_LINEAR)


def detail_factor(luma: np.ndarray, strengths: Sequence[float]) -> np.ndarray:
    """The factor per pixel for scene-linear luminance."""
    plane = np.log2(np.maximum(luma, 0.0) + np.float32(_LOG_FLOOR))
    bands, base = _bands(plane)
    keep = _above_noise(bands[0], base, 3.0)
    change = bands[0] * (np.float32(_FLAT_GRAIN - 1.0) * (1.0 - keep))
    for band, sigma, strength in zip(bands[1:], BAND_SIGMAS[1:], strengths):
        if strength <= 0:
            continue
        gate = _above_noise(band, base, 3.0 * sigma)
        # Strong edges get less, so they do not grow halos.
        change += np.float32(strength) * gate * band / (1.0 + np.abs(band))
    return np.exp2(change)


def apply_detail(scene: np.ndarray, strengths: Sequence[float]) -> None:
    """Strengthen scene-linear RGB in place."""
    scene *= detail_factor(scene @ _LUMA, strengths)[..., None]


def _sharpest_window(plane: np.ndarray) -> tuple[slice, slice]:
    """The part of plane with the most detail, _WINDOW on a side."""
    height, width = plane.shape
    rows, cols = min(_WINDOW, height), min(_WINDOW, width)
    band = plane[::2, ::2]
    band = np.square(band - _blur(band, BAND_SIGMAS[1]))
    best = (-1.0, 0, 0)
    for top in np.linspace(0, height - rows, 5).astype(int):
        for left in np.linspace(0, width - cols, 5).astype(int):
            part = band[top // 2 : (top + rows) // 2, left // 2 : (left + cols) // 2]
            best = max(best, (float(part.mean()), int(top), int(left)))
    _energy, top, left = best
    return slice(top, top + rows), slice(left, left + cols)


def _tiles(plane: np.ndarray) -> list[tuple[slice, slice]]:
    """The tiles of plane with the most detail, away from the border."""
    height, width = plane.shape
    band = _blur(plane, BAND_SIGMAS[0]) - _blur(plane, BAND_SIGMAS[2])
    found = []
    for top in range(_TILE // 8, height - _TILE - _TILE // 8 + 1, _TILE // 2):
        for left in range(_TILE // 8, width - _TILE - _TILE // 8 + 1, _TILE // 2):
            box = (slice(top, top + _TILE), slice(left, left + _TILE))
            found.append((float(np.square(band[box]).mean()), box))
    found.sort(key=lambda item: item[0], reverse=True)
    return [box for _energy, box in found[:_TILES]]


def _compare(rendered: np.ndarray, reference: np.ndarray, tiles) -> tuple:
    """Per band: how much stronger the reference's is, and how alike they are."""
    a, _ = _bands(rendered)
    b, _ = _bands(reference)
    ratios, alike = [], []
    for band_a, band_b in zip(a[1:], b[1:]):
        aa = sum(float(np.square(band_a[box]).sum()) for box in tiles)
        bb = sum(float(np.square(band_b[box]).sum()) for box in tiles)
        ab = sum(float((band_a[box] * band_b[box]).sum()) for box in tiles)
        ratios.append((bb / max(aa, 1e-12)) ** 0.5)
        alike.append(ab / max((aa * bb) ** 0.5, 1e-12))
    return ratios, alike


def fit_detail(scene: np.ndarray, look, reference: np.ndarray) -> Optional[tuple]:
    """Strengths that give scene the detail of reference, or None.

    scene is the finished scene-linear develop (before apply_detail),
    reference the camera JPG as sRGB codes in [0, 1]: same frame, same size,
    lined up to about a pixel. None when they do not show the same detail.
    """
    from faststack.imaging.raw_look import srgb_encode_extended

    if scene.shape[:2] != reference.shape[:2] or min(scene.shape[:2]) < 2 * _TILE:
        return None

    curve = look.with_saturation(1.0)

    def codes(luma: np.ndarray) -> np.ndarray:
        return srgb_encode_extended(np.clip(curve.apply(luma), 0.0, 1.0))

    target = reference @ _LUMA
    window = _sharpest_window(target)
    target = target[window]
    tiles = _tiles(target)
    luma = scene[window] @ _LUMA
    ratios, alike = _compare(codes(luma), target, tiles)
    if min(alike) < _MIN_COHERENCE:
        log.info("RAW detail: not matched (likeness %s)", np.round(alike, 2).tolist())
        return None
    wanted = np.clip(np.array(ratios) - 1.0, 0.0, _MAX_STRENGTH)
    strengths = wanted.copy()
    # Bands overlap and the noise gate holds some back: correct twice.
    for _ in range(2):
        made, _alike = _compare(
            codes(luma * detail_factor(luma, strengths)), target, tiles
        )
        strengths = np.clip(strengths + np.array(made) - 1.0, 0.0, _MAX_STRENGTH)
    log.info(
        "RAW detail: camera's bands %s times the develop's, strengths %s",
        np.round(ratios, 2).tolist(),
        np.round(strengths, 2).tolist(),
    )
    return tuple(float(v) for v in strengths)
