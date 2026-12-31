"""White balance through the camera's tone curve.

A camera JPG is not linear light with the sRGB curve on top: the camera also
bent it with a tone curve, steep in the midtones and flat in the highlights.
That stretches a colour cast in the midtones and squeezes it in the
highlights. Gains multiplied onto the JPG's decoded values therefore fit one
brightness only: gains that make a mid grey neutral turn the whites yellow.

So the curve is undone first, the gains are applied to (nearly) the light the
camera saw, and the curve is put back. The three channels share one curve,
hence a neutral pixel stays neutral at every brightness.

A curve is stored as its knots: a tuple with the log2 of the scene light at
each display light 2**-10, 2**-9 ... 2**0, 1.0 mapping to 1.0 (only the shape
matters, any overall factor cancels). An edit recipe carries the knots it was
made with ("white_balance_curve"), so it renders the same whatever curve
FastStack uses for new edits. None means plain gains: recipes from before
this existed, and RAW develops, which hold scene light already.
"""

import math
from functools import lru_cache
from typing import Any, Optional, Tuple

import numpy as np

from faststack.imaging.math_utils import _srgb_to_linear
from faststack.imaging.optional_deps import get_cv2

Knots = Tuple[float, ...]

# log2 of the display light at the knots.
KNOT_STOPS = tuple(range(-10, 1))

# The curve of a camera nobody has measured with a colour chart. Its shape is
# an OM-1's (picture mode Natural): the curves FastStack fits to RAW + JPG
# pairs of ordinary photos, with the shoulder as measured on a ColorChecker.
DEFAULT_CURVE: Knots = (
    -8.60,
    -7.49,
    -6.49,
    -5.65,
    -4.99,
    -4.40,
    -3.83,
    -3.22,
    -2.48,
    -1.43,
    0.0,
)

# Scene stops per display stop; anything outside is not a camera's curve.
_MIN_STEP = 0.25
_MAX_STEP = 4.0

_STEPS_PER_STOP = 128
_FAR = 24.0  # stops the straight ends reach beyond the knots
_TABLE_SIZE = 65536
_TABLE_MAX = 16.0  # largest light the image tables cover


def parse_knots(value: Any) -> Optional[Knots]:
    """The knots in ``value`` (a recipe's list, say), or None if invalid."""
    try:
        knots = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        return None
    if len(knots) != len(KNOT_STOPS) or not all(math.isfinite(v) for v in knots):
        return None
    if abs(knots[-1]) > 1e-6:
        return None
    if any(not _MIN_STEP <= b - a <= _MAX_STEP for a, b in zip(knots, knots[1:])):
        return None
    return knots


def _smooth_monotone(x: np.ndarray, y: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Monotone cubic (Fritsch-Carlson) through (x, y), knots one apart."""
    step = np.diff(y)
    slope = np.empty_like(y)
    slope[1:-1] = 2.0 * step[:-1] * step[1:] / (step[:-1] + step[1:])
    slope[0], slope[-1] = step[0], step[-1]
    i = np.clip(np.floor(at - x[0]).astype(int), 0, len(x) - 2)
    t = at - x[i]
    return (
        y[i] * (1 + 2 * t) * (1 - t) ** 2
        + slope[i] * t * (1 - t) ** 2
        + y[i + 1] * t * t * (3 - 2 * t)
        + slope[i + 1] * t * t * (t - 1)
    )


class WhiteBalanceCurve:
    """The camera curve of one set of knots; get it from :func:`get_curve`."""

    def __init__(self, knots: Knots):
        stops = np.asarray(KNOT_STOPS, dtype=np.float64)
        fine = np.linspace(
            stops[0], stops[-1], (len(stops) - 1) * _STEPS_PER_STOP + 1
        )
        scene = _smooth_monotone(stops, np.asarray(knots, dtype=np.float64), fine)
        # Beyond the knots: a straight line through black below, and the
        # shoulder's own slope above.
        top = knots[-1] - knots[-2]
        self._display = np.concatenate([[fine[0] - _FAR], fine, [fine[-1] + _FAR]])
        self._scene = np.concatenate(
            [[scene[0] - _FAR], scene, [scene[-1] + _FAR * top]]
        )
        self._toe = 2.0 ** (scene[0] - fine[0])  # scene light per display light
        self._to_scene_table: Optional[np.ndarray] = None
        self._to_display_table: Optional[np.ndarray] = None

    def to_scene(self, display: np.ndarray) -> np.ndarray:
        """Display light to scene light, exact (float64)."""
        x = np.log2(np.maximum(np.asarray(display, dtype=np.float64), 1e-9))
        return 2.0 ** np.interp(x, self._display, self._scene)

    def to_display(self, scene: np.ndarray) -> np.ndarray:
        """Scene light to display light, exact (float64)."""
        x = np.log2(np.maximum(np.asarray(scene, dtype=np.float64), 1e-9))
        return 2.0 ** np.interp(x, self._scene, self._display)

    # -- Whole images: 65536-entry tables over the fourth root, which spaces
    # entries densely in the shadows (as raw_look does).

    @staticmethod
    def _look_up(table: np.ndarray, x: np.ndarray) -> np.ndarray:
        index = np.maximum(x, np.float32(0.0))
        np.sqrt(index, out=index)
        np.sqrt(index, out=index)
        index *= np.float32((_TABLE_SIZE - 1) / _TABLE_MAX**0.25)
        index += np.float32(0.5)
        np.minimum(index, np.float32(_TABLE_SIZE - 1), out=index)
        return table[index.astype(np.uint16)]

    @staticmethod
    def _table_points() -> np.ndarray:
        return np.linspace(0.0, _TABLE_MAX**0.25, _TABLE_SIZE) ** 4

    def image_to_scene(self, display: np.ndarray) -> np.ndarray:
        """Display light to scene light (float32, table)."""
        if self._to_scene_table is None:
            table = self.to_scene(self._table_points()).astype(np.float32)
            table[0] = 0.0
            self._to_scene_table = table
        out = self._look_up(self._to_scene_table, display)
        negative = display < 0.0
        if negative.any():
            out[negative] = display[negative] * np.float32(self._toe)
        return out

    def image_to_display(self, scene: np.ndarray) -> np.ndarray:
        """Scene light to display light (float32, table)."""
        if self._to_display_table is None:
            table = self.to_display(self._table_points()).astype(np.float32)
            table[0] = 0.0
            self._to_display_table = table
        out = self._look_up(self._to_display_table, scene)
        negative = scene < 0.0
        if negative.any():
            out[negative] = scene[negative] / np.float32(self._toe)
        return out

    def balance(self, display: np.ndarray, gains) -> np.ndarray:
        """``gains`` (R, G, B) applied to display light, exact (float64)."""
        out = self.to_display(self.to_scene(display) * np.asarray(gains))
        return np.where(np.asarray(display) <= 0.0, 0.0, out)


@lru_cache(maxsize=16)
def get_curve(knots: Knots) -> WhiteBalanceCurve:
    return WhiteBalanceCurve(knots)


def curve_of(edits: dict) -> Optional[WhiteBalanceCurve]:
    """The curve a recipe's white balance goes through; None = plain gains."""
    knots = parse_knots(edits.get("white_balance_curve") or ())
    return None if knots is None else get_curve(knots)


# ---------------------------------------------------------------------------
# sRGB codes straight to balanced linear light
# ---------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _code_table(knots: Knots, gains: Tuple[float, float, float], size: int):
    """(size, 3) float32: linear light after white balance, per sRGB code."""
    linear = _srgb_to_linear(np.linspace(0.0, 1.0, size, dtype=np.float64))
    table = get_curve(knots).balance(
        np.repeat(linear[:, None], 3, axis=1), np.maximum(gains, 0.0)
    )
    return table.astype(np.float32)


def balanced_code_table(edits: dict, gains) -> np.ndarray:
    """(256, 3) linear light after white balance, for each 8-bit sRGB code."""
    knots = parse_knots(edits["white_balance_curve"])
    return _code_table(knots, tuple(float(g) for g in gains), 256)


def balancing_decoder(edits: dict, gains, *, exact_u8: bool):
    """A function that decodes sRGB pixels (H, W, 3 float32 in [0, 1]) to
    linear light with white balance already applied.

    Both are per-channel functions of the sRGB code, so one table does the
    work of the plain decode: white balance costs nothing extra. ``exact_u8``
    says every value is an exact 8-bit code (see _srgb_u8_exact_to_linear).
    """
    knots = parse_knots(edits["white_balance_curve"])
    gains = tuple(float(g) for g in gains)
    cv2 = get_cv2()
    if exact_u8 and cv2 is not None:
        table = _code_table(knots, gains, 256)[None]

        def decode_u8(x: np.ndarray) -> np.ndarray:
            return cv2.LUT(cv2.convertScaleAbs(x, alpha=255.0), table)

        return decode_u8

    table = _code_table(knots, gains, _TABLE_SIZE)

    def decode(x: np.ndarray) -> np.ndarray:
        index = np.clip(
            x * np.float32(_TABLE_SIZE - 1) + np.float32(0.5), 0, _TABLE_SIZE - 1
        ).astype(np.uint16)
        out = np.empty(x.shape, dtype=np.float32)
        for c in range(3):
            np.take(table[:, c], index[..., c], out=out[..., c])
        return out

    return decode
