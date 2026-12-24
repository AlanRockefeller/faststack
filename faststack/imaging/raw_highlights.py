"""Highlights for RAW mode: bringing back what is above display white.

The look (raw_look) copies the camera's tone curve, which squeezes the last
stop below white into about 25 of 255 levels and everything above it further
still. The JPG operator (math_utils.compute_highlight_base) works on what is
left after that. This one goes back to scene light for the texture:

- Brightness is split into a smooth, edge-preserving base and the detail on
  it, in stops of scene light (the look inverted). The base is compressed like
  the JPG operator's; the detail gets back the contrast it has in the scene.
- Colour stays what the photo shows at Highlights 0. Where the sensor clipped
  one or two channels the third says little about colour, and skies turn from
  cyan to violet when a clipped blue comes back into range.

Also here: roll_off_saturated, which keeps strong yellows and oranges from
turning lemon when their channels clip one by one.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import numpy as np

from faststack.imaging.math_utils import (
    HIGHLIGHT_PIVOT,
    _box_mean,
    _highlight_brightness,
    _resize_2d,
    _smoothstep01,
)
from faststack.imaging.raw_look import RawLook
from faststack.util.executors import create_daemon_threadpool_executor

# The base is solved on a copy this long, so preview and export agree.
_BASE_LONG_EDGE = 768
_BASE_RADIUS_FRAC = 0.03
_BASE_EPS = 0.4  # stops squared: clouds are detail, a branch on the sky is not
# Texture inside thin bright things (legs, hairs) is taken out of the base by
# a second pass at full size; radius in pixels of the small copy.
_FINE_RADIUS = 0.75
_FINE_EPS = 0.15
# Detail contrast at -100, relative to the scene's, and the soft limit (in
# stops) on what counts as detail.
_DETAIL_CONTRAST = 1.3
_DETAIL_LIMIT = 0.7
# At -100 a base at display white (1.0, square-root scale) drops by this; the
# brightest 0.5% of the base lands on _HEADROOM_TARGET from -50 on.
_WHITE_DROP = 0.20
_HEADROOM_TARGET = 0.93
_BOOST_GAIN = 0.45  # positive slider, as for JPGs
_KEEP_SHOWN_COLOUR = 0.65

_BAND = 128  # rows worked on at a time
_STOPS_MIN, _STOPS_MAX = -10.0, 10.0
_TABLE = 8192


@dataclass
class SceneHighlights:
    """What Highlights needs to know about a whole frame."""

    base: np.ndarray  # H x W, stops of scene light
    headroom: float  # display brightness (square root) of the brightest base
    stops: np.ndarray  # table: display brightness ** 0.25 -> stops
    stops_top: float
    level: np.ndarray  # table: stops -> square root of display brightness
    slope: np.ndarray  # table: stops -> stops of display light per scene stop


def _look_tables(look: RawLook) -> tuple:
    cached = look.__dict__.get("_highlight_tables")
    if cached is not None:
        return cached
    stops = np.linspace(_STOPS_MIN, _STOPS_MAX, _TABLE)
    display = np.maximum(look.exact(2.0**stops), 1e-9)
    log_display = np.log2(display) + np.arange(_TABLE) * 1e-9
    half = _TABLE / (_STOPS_MAX - _STOPS_MIN) / 2  # half a stop, in entries
    index = np.arange(_TABLE)
    slope = np.interp(index + half, index, log_display) - np.interp(
        index - half, index, log_display
    )
    top = float(display[-1]) ** 0.25
    grid = np.linspace(0.0, top, _TABLE * 8) ** 4
    inverse = np.interp(np.log2(np.maximum(grid, 1e-9)), log_display, stops)
    tables = (
        inverse.astype(np.float32),
        top,
        np.sqrt(display).astype(np.float32),
        slope.astype(np.float32),
    )
    object.__setattr__(look, "_highlight_tables", tables)  # frozen dataclass
    return tables


def _look_up(table: np.ndarray, x: np.ndarray, low: float, high: float) -> np.ndarray:
    step = np.float32((len(table) - 1) / (high - low))
    index = x * step
    index += np.float32(0.5) - np.float32(low) * step
    return table.take(index.astype(np.int32), mode="clip")


def _stops_of(v: np.ndarray, state_stops: np.ndarray, top: float) -> np.ndarray:
    return _look_up(state_stops, np.sqrt(np.sqrt(v)), 0.0, top)


def _guided(x: np.ndarray, radius: int, eps: float) -> tuple:
    """Guided-filter coefficients (a, b) with a squared response: what varies
    less than eps goes almost wholly to the detail, more almost not at all.
    The usual a leaves a thin white leg short of its own brightness."""
    mean = _box_mean(x, radius)
    var = np.maximum(_box_mean(x * x, radius) - mean * mean, 0.0)
    var *= var
    a = var / (var + np.float32(eps * eps))
    b = mean - a * mean
    return _box_mean(a, radius), _box_mean(b, radius)


def analyze(display: np.ndarray, look: RawLook) -> SceneHighlights:
    """display: the whole frame in display-linear light, after the look."""
    inverse, top, level, slope = _look_tables(look)
    stops = _stops_of(_highlight_brightness(display), inverse, top)
    h, w = stops.shape
    scale = max(1.0, max(h, w) / _BASE_LONG_EDGE)
    size = (max(1, round(w / scale)), max(1, round(h / scale)))
    small = _resize_2d(stops, size, shrink=True) if scale > 1.0 else stops
    a, b = _guided(small, max(1, round(_BASE_RADIUS_FRAC * max(small.shape))), _BASE_EPS)
    flat = (a * small + b).ravel()
    k = min(flat.size - 1, int(flat.size * 0.995))
    brightest = np.partition(flat, k)[k : k + 1]
    headroom = float(_look_up(level, brightest, _STOPS_MIN, _STOPS_MAX)[0])
    if scale > 1.0:
        a = _resize_2d(a, (w, h), shrink=False)
        b = _resize_2d(b, (w, h), shrink=False)
    fine = int(round(_FINE_RADIUS * scale))
    if fine >= 1:
        fine_a, fine_b = _guided(stops, fine, _FINE_EPS)
        fine_a *= stops
        fine_a += fine_b
        stops = fine_a
    a *= stops
    a += b
    return SceneHighlights(a, headroom, inverse, top, level, slope)


def _compression(recover, headroom: float):
    span = 1.0 - HIGHLIGHT_PIVOT
    c = recover * (1.0 / (span - _WHITE_DROP) - 1.0 / span)
    excess = headroom - HIGHLIGHT_PIVOT
    target = _HEADROOM_TARGET - HIGHLIGHT_PIVOT
    if excess > target:
        needed = (excess / target - 1.0) / excess
        c = np.maximum(c, np.minimum(2.0 * recover, 1.0) * needed)
    return c


def _tone(level, slope, recover, boost, headroom: float) -> tuple:
    """(gain in stops, detail contrast to add) for a base at level."""
    over = np.maximum(level - np.float32(HIGHLIGHT_PIVOT), np.float32(0.0))
    c = np.asarray(_compression(recover, headroom), dtype=np.float32)
    # over / (1 + c over): leaves the pivot at slope 1 and ends below white
    # however much headroom there is.
    moved = over / (1.0 + c * over)
    moved += np.float32(_BOOST_GAIN) * boost * over * over
    moved += level - over
    gain = np.float32(2.0) * np.log2(moved / np.maximum(level, np.float32(1e-6)))
    contrast = np.maximum(np.float32(_DETAIL_CONTRAST) - slope, np.float32(0.0))
    contrast *= _smoothstep01(over / np.float32(0.35))
    contrast *= np.minimum(np.float32(1.5) * recover, np.float32(1.0))
    return gain, contrast


def apply(
    display: np.ndarray,
    amount,
    state: SceneHighlights,
    base: Optional[np.ndarray] = None,
) -> np.ndarray:
    """The Highlights slider (new array).

    amount is the slider in [-1, 1], or an H x W map of it for painted
    adjustments. base is the part of state.base that display covers.
    """
    if base is None:
        base = state.base
    scalar = np.ndim(amount) == 0
    amount = np.clip(np.asarray(amount, dtype=np.float32), -1.0, 1.0)
    if scalar and abs(float(amount)) <= 0.001:
        return display
    recover = np.maximum(-amount, np.float32(0.0))
    boost = np.maximum(amount, np.float32(0.0))
    tables = None
    if scalar:
        tables = _tone(state.level, state.slope, recover, boost, state.headroom)

    # Stops where the base reaches the pivot: nothing below it changes.
    pivot = np.searchsorted(state.level, HIGHLIGHT_PIVOT)
    pivot = _STOPS_MIN + pivot * (_STOPS_MAX - _STOPS_MIN) / (_TABLE - 1)
    out = np.empty(display.shape, dtype=np.float32)

    def band(rows: slice) -> None:
        pixels, part = display[rows], base[rows]
        if float(part.max()) <= pivot:
            out[rows] = pixels
            return
        v = np.maximum(_highlight_brightness(pixels), np.float32(1e-6))
        amounts = recover
        if tables is not None:
            gain = _look_up(tables[0], part, _STOPS_MIN, _STOPS_MAX)
            contrast = _look_up(tables[1], part, _STOPS_MIN, _STOPS_MAX)
        else:
            amounts = np.broadcast_to(recover, base.shape)[rows]
            gain, contrast = _tone(
                _look_up(state.level, part, _STOPS_MIN, _STOPS_MAX),
                _look_up(state.slope, part, _STOPS_MIN, _STOPS_MAX),
                amounts,
                np.broadcast_to(boost, base.shape)[rows],
                state.headroom,
            )
        # Things much darker than their region (a twig on the sky) stay put.
        gain *= _smoothstep01((np.sqrt(v) - np.float32(0.15)) / np.float32(0.45))
        detail = _stops_of(v, state.stops, state.stops_top)
        detail -= part
        detail /= 1.0 + np.abs(detail) * np.float32(1.0 / _DETAIL_LIMIT)
        detail *= contrast
        gain += detail
        shown = _towards_shown_colour(pixels, v, amounts)
        out[rows] = shown * np.exp2(gain)[..., None]

    height = display.shape[0]
    bands = [slice(top, top + _BAND) for top in range(0, height, _BAND)]
    if height * display.shape[1] < 500_000 or len(bands) < 2:
        for rows in bands:
            band(rows)
        return out
    # Daemon workers, all awaited here; numpy releases the GIL in the bands.
    executor = create_daemon_threadpool_executor(
        max_workers=min(4, os.cpu_count() or 1), thread_name_prefix="RawHighlights"
    )
    try:
        for future in [executor.submit(band, rows) for rows in bands]:
            future.result()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    return out


def _extremes(rgb: np.ndarray) -> tuple:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    high = np.maximum(np.maximum(np.maximum(r, g), b), np.float32(1e-6))
    low = np.maximum(np.minimum(np.minimum(r, g), b), np.float32(0.0))
    return high, low


def _towards_shown_colour(pixels: np.ndarray, v: np.ndarray, recover) -> np.ndarray:
    """pixels (brightness v) with the colour they clip to on screen, where
    they are over white. Strong colours keep more of their own."""
    high, low = _extremes(pixels)
    if float(high.max()) <= 0.95:
        return pixels
    share = _smoothstep01((high - np.float32(0.95)) / np.float32(0.25))
    share *= np.float32(_KEEP_SHOWN_COLOUR)
    share *= np.minimum(np.float32(4.0) * recover, np.float32(1.0))
    strong = (np.float32(0.3) - low / high) / np.float32(0.2)
    share *= 1.0 - np.float32(0.8) * _smoothstep01(strong)
    shown = roll_off_saturated(np.minimum(pixels, np.float32(1.0)), pixels)
    brightness = np.maximum(_highlight_brightness(shown), np.float32(1e-6))
    shown = shown * (v / brightness)[..., None]
    shown -= pixels
    shown *= share[..., None]
    shown += pixels
    return shown


def roll_off_saturated(clipped: np.ndarray, display: np.ndarray) -> np.ndarray:
    """clipped (display cut off at white, channel by channel) with the hue of
    display put back where a colour is strong and over white. The camera cuts
    skies and sunsets off by channel too, but not yellow petals."""
    high, low = _extremes(display)
    strong = (high > 1.0) & (low < np.float32(0.2) * high)
    index = np.flatnonzero(strong)
    if index.size == 0:
        return clipped
    out = np.array(clipped, dtype=np.float32, order="C")
    flat = out.reshape(-1, 3)
    high, low = high.ravel()[index], low.ravel()[index]
    share = np.float32(0.75) * _smoothstep01(
        (np.float32(0.2) - low / high) / np.float32(0.15)
    )
    scaled = display.reshape(-1, 3)[index] / high[:, None]
    here = flat[index]
    flat[index] = here + (scaled - here) * share[:, None]
    return out
