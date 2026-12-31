"""Scene-referred RAW editing: the look that makes a RAW develop match its JPG.

RAW mode develops the RAW once with RawTherapee into scene-linear light
(no tone curve, nothing clipped: values above 1.0 are highlight detail the
camera JPG blew out, values below 0.0 are colours outside sRGB). FastStack
applies white balance and exposure to that linear light, then this module's
look turns it into display light that resembles the camera's JPG, keeping
everything above display white so Highlights can bring it back.

The look is one tone curve shared by the three channels. The JPG's colour
balance relative to the develop is a per-channel gain and a small colour
matrix baked into the stored develop when it is made, so a neutral grey stays
neutral at every brightness when white balance or exposure move it along the
curve (separate curves per channel would tint it).

Data:
- scene: linear light, sRGB primaries, scaled so the look maps 1.0 to
  display white. May exceed 1.0 and may be negative.
- display-linear: linear light, sRGB primaries, 1.0 = display white; the
  look keeps values above 1.0 (compressed) and below 0.0 (linear).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field, replace
from typing import Any, Optional, Sequence

import numpy as np

log = logging.getLogger(__name__)

LOOK_VERSION = 1

# LUT for RawLook.apply: indexed by x ** 0.25 over [0, _LUT_X_MAX]. The fourth
# root spaces entries densely in the shadows, where the curve bends most.
_LUT_SIZE = 65536
_LUT_X_MAX = 64.0
_LUT_U_MAX = _LUT_X_MAX**0.25

# Fit settings.
_FIT_REF_WHITE = 250.0 / 255.0  # JPG codes above this are treated as clipped
_FIT_KNOTS = 48
_FIT_MIN_BLOCKS = 200  # fewer usable blocks: gains fade toward the develop's
_TOP_SLOPE_MIN = 0.5  # log-log slope above the fitted range (keeps headroom)
_TOP_SLOPE_MAX = 1.0
_GENTLE_FROM = 0.3  # display light above which a curve may be made gentler
_GENTLE_SLOPE = 1.2

# How a camera's JPG rolls off to white: sRGB codes, and the neutral RAW light
# they stand for in stops from where the sensor clips. Used above the tones a
# photo has (_with_camera_top). Measured on 24 OM-1 photos, ISO 200 to 6400.
_ROLL_OFF_CODES = (
    20, 30, 40, 55, 70, 90, 110, 125, 140, 160, 175, 190, 205, 220, 230, 240,
    245, 250, 255,
)  # fmt: skip
_ROLL_OFF_STOPS = (
    -6.79, -6.1, -5.7, -5.13, -4.72, -4.28, -3.91, -3.66, -3.4, -3.01, -2.7,
    -2.37, -2.02, -1.6, -1.22, -0.77, -0.5, -0.2, 0.0,
)  # fmt: skip
_JOIN_QUANTILE = 0.99  # of the JPG's values: too few above it to trust the fit

_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


# ---------------------------------------------------------------------------
# sRGB transfer, extended to the whole real line
# ---------------------------------------------------------------------------


def srgb_decode_extended(y: np.ndarray) -> np.ndarray:
    """sRGB code values to linear light, for any real input.

    The linear toe extends below zero (RawTherapee writes out-of-gamut colours
    that way) and the power law continues above 1.0.
    """
    y = np.asarray(y, dtype=np.float32)
    if y.ndim == 0:
        return srgb_decode_extended(y.reshape(1)).reshape(())
    out = np.abs(y)
    toe = out <= np.float32(0.04045)
    out += np.float32(0.055)
    out *= np.float32(1.0 / 1.055)
    np.power(out, np.float32(2.4), out=out)
    out[toe] = y[toe] * np.float32(1.0 / 12.92)
    negative = y < 0.0
    negative &= ~toe
    out[negative] *= np.float32(-1.0)
    return out


def srgb_encode_extended(x: np.ndarray) -> np.ndarray:
    """Linear light to sRGB code values, for any real input."""
    x = np.asarray(x, dtype=np.float32)
    a = np.abs(x)
    out = np.where(
        a <= np.float32(0.0031308),
        x * np.float32(12.92),
        np.sign(x)
        * (np.float32(1.055) * a ** np.float32(1.0 / 2.4) - np.float32(0.055)),
    )
    return out.astype(np.float32, copy=False)


# ---------------------------------------------------------------------------
# The look
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RawLook:
    """One monotone tone curve from scene light to display light.

    log2_x are knots in log2(scene), increasing; y the display-linear values
    there, increasing. Below the first knot the curve is a straight line
    through the origin (so negatives stay negative); above the last it
    continues with log-log slope top_slope.
    """

    log2_x: tuple
    y: tuple
    top_slope: float
    source: str = "default"  # where it was fitted: "jpg", "rawtherapee", "default"
    saturation: float = 1.0  # about luminance, in display light, after the curve

    # -- construction -----------------------------------------------------

    @classmethod
    def default(cls) -> "RawLook":
        """A generic camera-like curve, used when nothing can be fitted."""
        return cls(_DEFAULT_LOG2_X, _DEFAULT_Y, _DEFAULT_TOP_SLOPE, "default")

    @classmethod
    def from_dict(cls, data: Any) -> Optional["RawLook"]:
        """Rebuild a look from to_dict(), or None when invalid."""
        try:
            if int(data.get("version", 0)) != LOOK_VERSION:
                return None
            lx = tuple(float(v) for v in data["log2_x"])
            y = tuple(float(v) for v in data["y"])
            top = float(data["top_slope"])
            source = str(data.get("source", "jpg"))
            saturation = float(data.get("saturation", 1.0))
        except (AttributeError, KeyError, TypeError, ValueError):
            return None
        if not math.isfinite(saturation) or not 0.0 <= saturation <= 4.0:
            return None
        if len(lx) < 2 or len(lx) != len(y):
            return None
        if not all(math.isfinite(v) for v in (*lx, *y, top)) or top <= 0:
            return None
        if any(b <= a for a, b in zip(lx, lx[1:])):
            return None
        if any(b < a for a, b in zip(y, y[1:])) or y[0] <= 0.0:
            return None
        return cls(lx, y, top, source, saturation)

    def to_dict(self) -> dict:
        return {
            "version": LOOK_VERSION,
            "log2_x": [round(v, 6) for v in self.log2_x],
            "y": [float(f"{v:.8g}") for v in self.y],
            "top_slope": round(self.top_slope, 6),
            "saturation": round(self.saturation, 4),
            "source": self.source,
        }

    def identity_key(self) -> tuple:
        """Hashable identity for render caches."""
        return (self.log2_x, self.y, self.top_slope, self.saturation)

    # -- evaluation ---------------------------------------------------------

    @property
    def toe_slope(self) -> float:
        return self.y[0] / 2.0 ** self.log2_x[0]

    def exact(self, x: np.ndarray) -> np.ndarray:
        """Evaluate the curve exactly (float64), for any real x."""
        x = np.asarray(x, dtype=np.float64)
        lx = np.asarray(self.log2_x)
        ys = np.asarray(self.y)
        x0, x1 = 2.0 ** lx[0], 2.0 ** lx[-1]
        out = np.empty_like(x)
        low = x <= x0
        out[low] = x[low] * (ys[0] / x0)
        high = x >= x1
        out[high] = ys[-1] * (x[high] / x1) ** self.top_slope
        mid = ~(low | high)
        out[mid] = np.interp(np.log2(x[mid]), lx, ys)
        return out

    def _lut(self) -> np.ndarray:
        lut = self.__dict__.get("_lut_cache")
        if lut is None:
            u = np.linspace(0.0, _LUT_U_MAX, _LUT_SIZE, dtype=np.float64)
            lut = self.exact(u**4).astype(np.float32)
            object.__setattr__(self, "_lut_cache", lut)
        return lut

    def apply(self, scene: np.ndarray) -> np.ndarray:
        """Scene light to display light (new float32 array, same shape).

        The last axis holds R, G, B. Out-of-gamut results (a negative
        channel) are left for compress_gamut.
        """
        scene = np.asarray(scene, dtype=np.float32)
        lut = self._lut()
        idx = np.maximum(scene, np.float32(0.0))
        np.sqrt(idx, out=idx)
        np.sqrt(idx, out=idx)
        idx *= np.float32((_LUT_SIZE - 1) / _LUT_U_MAX)
        idx += np.float32(0.5)
        np.minimum(idx, np.float32(_LUT_SIZE - 1), out=idx)
        out = lut[idx.astype(np.int32)]
        negative = scene < 0.0
        if negative.any():
            out[negative] = scene[negative] * np.float32(self.toe_slope)
        beyond = scene > np.float32(_LUT_X_MAX)
        if beyond.any():
            out[beyond] = self.exact(scene[beyond]).astype(np.float32)
        if abs(self.saturation - 1.0) > 1e-4:
            _saturate(out, self.saturation)
        return out

    def inverse(self, display: np.ndarray) -> np.ndarray:
        """Display light back to scene light (float32, same shape)."""
        display = np.asarray(display, dtype=np.float64)
        lx = np.asarray(self.log2_x)
        ys = np.asarray(self.y)
        x0, x1 = 2.0 ** lx[0], 2.0 ** lx[-1]
        out = np.empty_like(display)
        low = display <= ys[0]
        out[low] = display[low] * (x0 / ys[0])
        high = display >= ys[-1]
        out[high] = x1 * (display[high] / ys[-1]) ** (1.0 / self.top_slope)
        mid = ~(low | high)
        # np.interp needs increasing xp: nudge flat stretches apart.
        ys_strict = ys + np.arange(len(ys)) * 1e-12
        out[mid] = 2.0 ** np.interp(display[mid], ys_strict, lx)
        return out.astype(np.float32)

    def white_point(self) -> float:
        """Scene value the curve maps to display 1.0."""
        return float(self.inverse(np.array([1.0]))[0])

    def scaled(self, factor: float) -> "RawLook":
        """The same look for scene data multiplied by factor."""
        shift = math.log2(factor)
        return RawLook(
            tuple(v + shift for v in self.log2_x),
            self.y,
            self.top_slope,
            self.source,
            self.saturation,
        )

    def with_gentle_top(self) -> Optional["RawLook"]:
        """This look with its log-log slope limited to _GENTLE_SLOPE above
        display _GENTLE_FROM; None when that changes next to nothing."""
        lx, ly = np.asarray(self.log2_x), np.log2(np.asarray(self.y))
        slopes = np.diff(ly) / np.diff(lx)
        first = int(np.searchsorted(ly, math.log2(_GENTLE_FROM)))
        slopes[first:] = np.minimum(slopes[first:], _GENTLE_SLOPE)
        gentle = ly[0] + np.concatenate([[0.0], np.cumsum(slopes * np.diff(lx))])
        if np.abs(gentle - ly).max() < 0.03:
            return None
        y = tuple(float(v) for v in 2.0**gentle)
        return RawLook(self.log2_x, y, self.top_slope, self.source, self.saturation)

    def with_saturation(self, saturation: float) -> "RawLook":
        return RawLook(self.log2_x, self.y, self.top_slope, self.source, saturation)


def _saturate(rgb: np.ndarray, amount: float) -> None:
    """Scale chroma about luminance, in place (last axis R, G, B)."""
    luma = rgb @ _LUMA
    luma = luma[..., None]
    rgb -= luma
    rgb *= np.float32(amount)
    rgb += luma


def _default_curve() -> tuple[tuple, tuple]:
    """RawTherapee's neutral rendering (scene value = display value) with a
    mild S-curve in sRGB code values, like a camera's standard picture style.
    White stays at 1.0."""
    lx = np.linspace(-14.0, 0.0, _FIT_KNOTS)
    code = srgb_encode_extended(np.float32(2.0) ** lx.astype(np.float32)).astype(
        np.float64
    )
    shaped = code + 0.25 * code * (1.0 - code) * (2.0 * code - 1.0)
    y = srgb_decode_extended(np.clip(shaped, 1e-6, 1.0).astype(np.float32))
    y = np.maximum.accumulate(y.astype(np.float64))
    y = y + np.arange(y.size) * 1e-9
    return tuple(float(v) for v in lx), tuple(float(v) for v in y)


_DEFAULT_LOG2_X, _DEFAULT_Y = _default_curve()
_DEFAULT_TOP_SLOPE = 0.75


# ---------------------------------------------------------------------------
# Fitting a look (and gains) to a camera JPG
# ---------------------------------------------------------------------------


@dataclass
class LookFit:
    look: RawLook
    gains: tuple  # per-channel gains to bake into the stored scene data
    scale: float  # overall factor to bake in (puts the look's white at 1.0)
    blocks: int
    error: Optional[float]  # mean block error (8-bit levels), held-out half
    # Hues, applied after the gains.
    matrix: np.ndarray = field(default_factory=lambda: np.eye(3))

    def bake(self, scene: np.ndarray) -> None:
        """Apply gains, scale and matrix to scene-linear RGB, in place."""
        scale = np.asarray(self.gains, dtype=np.float64) * self.scale
        full = (self.matrix * scale[None, :]).astype(np.float32)
        for top in range(0, scene.shape[0], 512):
            scene[top : top + 512] = scene[top : top + 512] @ full.T

    def keeping_neutral(self) -> "LookFit":
        """This fit without the reference's white balance: a grey of the
        scene stays grey, at the brightness the fit gives it."""
        level = self.matrix.sum(axis=1)  # what the matrix makes of a grey
        if not np.all(level > 0.0):
            return replace(self, gains=(1.0, 1.0, 1.0), matrix=np.eye(3))
        given = self.matrix @ np.asarray(self.gains, dtype=np.float64)
        luminance = float(given @ (0.2126, 0.7152, 0.0722))
        return replace(
            self,
            gains=(1.0, 1.0, 1.0),
            matrix=self.matrix * (luminance / level)[:, None],
        )


def _blocks(arr: np.ndarray, size: int) -> np.ndarray:
    h, w = arr.shape[:2]
    rows, cols = h // size, w // size
    if rows == 0 or cols == 0:
        return np.zeros((0, 0, arr.shape[2]), dtype=np.float64)
    trimmed = arr[: rows * size, : cols * size].astype(np.float64)
    return trimmed.reshape(rows, size, cols, size, arr.shape[2]).mean(axis=(1, 3))


def _quantile_curve(
    src: np.ndarray, ref: np.ndarray
) -> Optional[tuple[np.ndarray, np.ndarray]]:
    """Monotone map from scene values to display-linear values by matching
    their distributions, fitted only below the JPG's clipping level."""
    qs = np.linspace(0.002, 0.998, 997)
    xs = np.quantile(src, qs)
    ys = np.quantile(ref, qs)
    ref_white = float(srgb_decode_extended(np.float32(_FIT_REF_WHITE)))
    # Pure black in the JPG says nothing about the curve's shape (and has no
    # logarithm), nor does clipped white.
    keep = (ys < ref_white) & (ys > 1e-6) & (xs > 1e-7)
    xs, ys = xs[keep], ys[keep]
    if xs.size < 16:
        return None
    xs, index = np.unique(xs, return_index=True)
    ys = np.maximum.accumulate(ys[index])
    if xs.size < 16 or ys[-1] <= ys[0]:
        return None
    return np.log2(xs), ys


def _resample_curve(lx: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Even knots in log2(x), lightly smoothed, strictly increasing."""
    knots = np.linspace(lx[0], lx[-1], _FIT_KNOTS)
    values = np.interp(knots, lx, ys)
    logv = np.log(np.maximum(values, 1e-9))
    smooth = logv.copy()
    smooth[1:-1] = np.convolve(logv, np.array([0.25, 0.5, 0.25]), mode="valid")
    values = np.maximum.accumulate(np.exp(smooth))
    values = values + np.arange(values.size) * 1e-9 * values[-1]
    return knots, values


def _top_slope(knots: np.ndarray, values: np.ndarray) -> float:
    step = max(knots[1] - knots[0], 1e-6)
    span = min(max(1, int(round(0.75 / step))), knots.size - 1)
    dy = math.log2(values[-1]) - math.log2(values[-1 - span])
    dx = knots[-1] - knots[-1 - span]
    slope = dy / dx if dx > 0 else 1.0
    return float(min(max(slope, _TOP_SLOPE_MIN), _TOP_SLOPE_MAX))


def fit_look(
    scene: np.ndarray,
    reference_srgb: np.ndarray,
    *,
    source: str = "jpg",
    border: float = 0.05,
    raw_white: Optional[float] = None,
) -> LookFit:
    """Fit gains and a shared tone curve that make scene look like
    reference_srgb.

    scene is linear-light RGB (H, W, 3) in sRGB primaries, any scale;
    reference_srgb the camera JPG as sRGB codes in [0, 1], same framing and
    size (resize both first; a few pixels of misalignment are tolerated).
    border is the fraction trimmed off each edge, where the camera's and the
    developer's lens corrections disagree most. raw_white is the scene value a
    neutral has where the sensor clips; with it, the curve above the photo's
    own tones follows the camera's usual roll-off instead of a guess.

    Falls back to the default curve (and unit gains) when the frame holds
    too little to fit.
    """
    scene = np.asarray(scene, dtype=np.float32)
    ref = np.clip(np.asarray(reference_srgb, dtype=np.float32), 0.0, 1.0)
    h, w = scene.shape[:2]
    dy, dx = int(h * border), int(w * border)
    if h - 2 * dy > 16 and w - 2 * dx > 16:
        scene = scene[dy : h - dy, dx : w - dx]
        ref = ref[dy : h - dy, dx : w - dx]
    ref_lin = srgb_decode_extended(ref)

    block = max(6, min(scene.shape[:2]) // 60)
    scene_blocks = _blocks(scene, block)
    ref_blocks = _blocks(ref, block)
    usable = (
        (ref_blocks.max(axis=2) < 0.94)
        & (ref_blocks.min(axis=2) > 0.03)
        & (scene_blocks.min(axis=2) > 0.0)
    )
    rows, cols = np.indices(usable.shape)
    train = usable & ((rows + cols) % 2 == 0)
    test = usable & ((rows + cols) % 2 == 1)
    n_blocks = int(usable.sum())
    trust = min(1.0, n_blocks / _FIT_MIN_BLOCKS)

    gains = np.ones(3)
    curve = None
    flat_scene = scene.reshape(-1, 3)
    flat_ref = ref_lin.reshape(-1)
    for _ in range(4):
        curve = _quantile_curve((flat_scene * gains).reshape(-1), flat_ref)
        if curve is None or int(train.sum()) < 12:
            break
        lx, ys = curve
        # Targets in scene units: the curve inverted on the JPG's blocks.
        ys_strict = ys + np.arange(ys.size) * 1e-12
        target = 2.0 ** np.interp(
            srgb_decode_extended(ref_blocks.astype(np.float32)), ys_strict, lx
        )
        x = scene_blocks[train]
        t = target[train]
        fitted = (x * t).sum(axis=0) / np.maximum((x * x).sum(axis=0), 1e-12)
        if not np.all(np.isfinite(fitted)) or np.any(fitted <= 0):
            break
        # Colour balance only; overall brightness is the curve's job.
        fitted = fitted / np.exp(np.mean(np.log(fitted)))
        # Trust the colour balance in proportion to how much the frame shows.
        gains = np.exp(trust * np.log(fitted))
    if curve is None:
        log.info("RAW look: nothing to fit (%d usable blocks), default curve", n_blocks)
        return LookFit(RawLook.default(), (1.0, 1.0, 1.0), 1.0, n_blocks, None)

    # Saturation is fitted on every block the JPG did not clip, colourful ones
    # included (the curve and gains above leave those out). Neutral blocks do
    # not change with it, so they do not pull it either way.
    unclipped = (ref_blocks.max(axis=2) < 0.97) & (ref_blocks.max(axis=2) > 0.03)
    sat_train = unclipped & ((rows + cols) % 2 == 0)
    sat_test = unclipped & ((rows + cols) % 2 == 1)

    # Put the look's white point at scene 1.0.
    lx, ys = _resample_curve(*curve)
    look = RawLook(
        tuple(float(v) for v in lx),
        tuple(float(v) for v in ys),
        _top_slope(lx, ys),
        source,
    )
    look, scale = _white_at_one(look, 1.0)
    matrix = np.eye(3)

    def _misses(where: np.ndarray, candidate: RawLook) -> np.ndarray:
        light = (scene_blocks[where] * gains * scale) @ matrix.T
        display = candidate.apply(light.astype(np.float32))
        compress_gamut(display)
        shown = srgb_encode_extended(np.minimum(display, 1.0))
        return np.abs(np.clip(shown, 0.0, 1.0) - ref_blocks[where])

    if int(sat_train.sum()) >= 12:
        best = (math.inf, 1.0)
        for amount in np.arange(0.8, 1.81, 0.05):
            candidate = look.with_saturation(float(amount))
            err = float(_misses(sat_train, candidate).mean())
            if err < best[0]:
                best = (err, float(amount))
        look = look.with_saturation(1.0 + trust * (best[1] - 1.0))

    error = None
    if int(sat_test.sum()) > 0:
        error = float(_misses(sat_test, look).mean() * 255)
    log.info(
        "RAW look fitted from %s: %d blocks, gains %s, saturation %.2f, "
        "error %.2f levels",
        source,
        n_blocks,
        np.round(gains, 3).tolist(),
        look.saturation,
        error if error is not None else float("nan"),
    )
    colours = _fit_colours(scene, ref, gains * scale, look)
    if colours is not None:
        matrix = colours
        look = look.with_saturation(1.0)  # the matrix holds it

    # A frame with little in the highlights, or one bright colour there, can
    # bend the top of the curve into steep steps, which show as blotches of
    # false colour. Take a gentler top unless the JPG speaks against it.
    gentle = look.with_gentle_top()
    lit = ref_blocks.max(axis=2) > 0.03
    if gentle is not None and lit.any():
        now, then = (float(_misses(lit, c).mean() * 255) for c in (look, gentle))
        log.info("RAW look: error %.2f, with a gentler top %.2f", now, then)
        if then <= 1.05 * now:
            look, scale = _white_at_one(gentle, scale)
    if raw_white is not None:
        white_light = raw_white * float(_LUMA @ matrix @ (gains * scale))
        join = float(np.quantile(ref_lin, _JOIN_QUANTILE))
        look, scale = _white_at_one(_with_camera_top(look, white_light, join), scale)
    if error is not None:
        error = float(_misses(sat_test, look).mean() * 255)
    return LookFit(
        look, tuple(float(g) for g in gains), float(scale), n_blocks, error, matrix
    )


def _white_at_one(look: RawLook, scale: float) -> tuple[RawLook, float]:
    """look and the scene's scale, changed together so that scene 1.0 is
    display white; what they show stays the same."""
    white = look.white_point()
    factor = 1.0 / white if white > 0 and math.isfinite(white) else 1.0
    return look.scaled(factor), scale * factor


def _with_camera_top(look: RawLook, white_light: float, join: float) -> RawLook:
    """look up to display value join, then the camera's roll-off to white.

    A photo without bright parts says nothing about the top of the curve.
    Carried on as it was, the curve reached white up to 1.5 stops too early,
    which showed as blown highlights once Exposure was raised. white_light is
    the scene value of a neutral where the sensor clips, and there the
    camera's JPG gets to white too. look is returned as it is when join lies
    outside the measured roll-off or already sits too close to white.
    """
    stops = np.asarray(_ROLL_OFF_STOPS)
    codes = np.asarray(_ROLL_OFF_CODES, dtype=np.float32) / np.float32(255.0)
    log_y = np.log2(srgb_decode_extended(codes).astype(np.float64))
    join = min(join, look.y[-1])
    if white_light <= 0.0 or not 2.0 ** log_y[0] < join < 2.0 ** log_y[-1]:
        return look
    usual = float(np.interp(math.log2(join), log_y, stops))
    x_join = math.log2(float(look.inverse(np.array([join]))[0]))
    # The photo's own curve may sit a little beside the usual one: close the
    # gap gradually, so that there is no step and white stays where it is.
    gap = x_join - math.log2(white_light) - usual
    room = stops[-1] - usual
    if gap > 0.7 * room:
        return look
    s = np.linspace(usual, stops[-1], 24)[1:]
    x = s + gap * (stops[-1] - s) / room + math.log2(white_light)
    y = 2.0 ** np.interp(s, stops, log_y)
    lx = np.asarray(look.log2_x)
    below = lx < x_join - 1e-3
    return RawLook(
        (*look.log2_x[: int(below.sum())], x_join, *(float(v) for v in x)),
        (*look.y[: int(below.sum())], join, *(float(v) for v in y)),
        _TOP_SLOPE_MIN,
        look.source,
        look.saturation,
    )


def _lab(codes: np.ndarray) -> np.ndarray:
    import cv2

    pixels = np.clip(codes, 0.0, 1.0).astype(np.float32).reshape(1, -1, 3)
    return cv2.cvtColor(pixels, cv2.COLOR_RGB2Lab)[0].astype(np.float64)


def _fit_colours(
    scene: np.ndarray, ref: np.ndarray, gains: np.ndarray, look: RawLook
) -> Optional[np.ndarray]:
    """The matrix that gives the develop the JPG's hues, in place of look's
    saturation.

    Gains and saturation cannot turn a hue, and the camera's greens and
    oranges are not the develop's. All nine numbers are free: with greys
    pinned (rows that sum to 1) the camera's stronger split between reds and
    greens cannot be matched without tinting browns. It is baked into the
    stored develop, so what is grey there still stays grey under any edit.
    Every colour counts, not every pixel: a small green plant on a lot of
    gravel weighs as much as the gravel.
    None when it does not help on blocks it was not fitted to.
    """
    blocks = _blocks(scene, 6)
    grid = blocks.shape[:2]
    x = blocks.reshape(-1, 3) * gains
    codes = _blocks(ref, 6).reshape(-1, 3)
    if len(x) < 400:
        return None
    target = _lab(codes)
    usable = (codes.max(axis=1) < 0.95) & (codes.max(axis=1) > 0.05)
    rows, cols = np.indices(grid)
    # Held out in patches, so neighbours do not vouch for each other.
    held_out = ((rows // 8 + cols // 8) % 2 == 1).ravel()
    pick = np.random.default_rng(0)
    parts = []
    for part in (usable & ~held_out, usable & held_out):
        index = np.flatnonzero(part)
        if index.size < 200:
            return None
        if index.size > 6000:
            index = pick.choice(index, 6000, replace=False)
        cells = np.floor(target[index, 1:] / 6.0).astype(int)
        _cells, which, count = np.unique(
            cells, axis=0, return_inverse=True, return_counts=True
        )
        # A colour seen in under 1/400 of the photo does not gain further.
        weight = 1.0 / np.maximum(count[which.ravel()], index.size / 400)
        parts.append((x[index], target[index], weight / weight.mean()))

    strength = np.array([0.5, 1.0, 1.0])  # lightness is the curve's job

    def misses(matrix: np.ndarray, part, curve: RawLook) -> np.ndarray:
        display = curve.apply((part[0] @ matrix.T).astype(np.float32))
        compress_gamut(display)
        shown = srgb_encode_extended(np.clip(display, 0.0, 1.0))
        return (_lab(shown) - part[1]) * strength

    def error(matrix: np.ndarray, part, curve: RawLook) -> float:
        off = misses(matrix, part, curve)[:, 1:]
        return float((np.hypot(off[:, 0], off[:, 1]) * part[2]).mean())

    train, test = parts
    curve = look.with_saturation(1.0)
    start = np.eye(3)
    p = np.zeros(9)
    step = 2e-3
    for _ in range(6):
        r = misses(start + p.reshape(3, 3), train, curve)
        w = np.sqrt(train[2])[:, None] / np.sqrt(
            1.0 + np.square(r).sum(axis=1, keepdims=True) / 15.0**2
        )
        slope = np.empty((r.size, 9))
        for k in range(9):
            moved = p.copy()
            moved[k] += step
            moved = start + moved.reshape(3, 3)
            slope[:, k] = ((misses(moved, train, curve) - r) / step * w).ravel()
        n = len(r)
        normal = slope.T @ slope / n + np.eye(9)
        p = p - np.linalg.solve(normal, slope.T @ (r * w).ravel() / n + p)
        if not np.all(np.isfinite(p)) or np.abs(p).max() > 0.6:
            return None
    matrix = start + p.reshape(3, 3)
    before, after = error(start, test, look), error(matrix, test, curve)
    log.info("RAW look: colour error %.2f, with the matrix %.2f", before, after)
    return matrix if after < 0.98 * before else None


def compress_gamut(display_linear: np.ndarray) -> np.ndarray:
    """Pull colours with a negative channel (outside sRGB) toward their own
    luminance until that channel reaches zero, keeping luminance and hue.

    Bright colours far outside sRGB (violet lamps, UV light) have next to no
    luminance left and would turn black that way: they lose the negative part
    only, as in the camera's JPG.

    In place on a float32 array; returns it.
    """
    arr = display_linear
    lowest = np.minimum(np.minimum(arr[..., 0], arr[..., 1]), arr[..., 2])
    out_of_gamut = lowest < 0.0
    if not out_of_gamut.any():
        return arr
    pixels = arr[out_of_gamut]
    luma = np.maximum(pixels @ _LUMA, np.float32(0.0))
    low = lowest[out_of_gamut]
    t = np.clip(luma / np.maximum(luma - low, np.float32(1e-8)), 0.0, 1.0)
    inside = luma[:, None] + (pixels - luma[:, None]) * t[:, None]
    # Dark pixels are left out: there it is noise that goes negative.
    cut = np.clip((np.float32(0.7) - t) / np.float32(0.4), 0.0, 1.0)
    bright = pixels.max(axis=1)
    cut *= np.clip((bright - np.float32(0.02)) / np.float32(0.1), 0.0, 1.0)
    inside += (np.maximum(pixels, np.float32(0.0)) - inside) * cut[:, None]
    arr[out_of_gamut] = inside
    return arr
