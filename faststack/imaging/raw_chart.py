"""W with a colour chart: develop RAWs balanced for the light on the chart.

The RAW of the chart photo is developed by RawTherapee at a known white
balance and the chart's greys are read from it. That gives the colour of the
light, as the Temperature and Green values that make RawTherapee develop the
greys neutral. Every other RAW taken in that light is then developed for it,
less the blue a chart leaves in (color_chart.light_to_keep), whatever white
balance the camera used.

Letting RawTherapee balance the photo, rather than correcting its output,
also keeps blown highlights white: it knows where the sensor clipped.

The photo is developed as for RAW mode (raw_scene.py), so its tones match the
camera JPG and only the colours change.
"""

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

from faststack.imaging import raw_scene
from faststack.imaging.color_chart import (
    SEARCH_LONG_EDGE,
    chart_neutral,
    find_chart,
    read_greys,
)
from faststack.imaging.raw_look import srgb_encode_extended
from faststack.imaging.wb_pick import read_disc

log = logging.getLogger(__name__)

_XYZ_FROM_SRGB = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ]
)
_BRADFORD = np.array(
    [
        [0.8951, 0.2664, -0.1614],
        [-0.7502, 1.7135, 0.0367],
        [0.0389, -0.0685, 1.0296],
    ]
)
_TEMPERATURES = np.geomspace(1800.0, 20000.0, 2000)
_GREEN_RANGE = (0.3, 3.0)
# Reading the light from this far off (R, B against G) is not exact: develop
# the chart again at the estimate and read it once more.
CLOSE_ENOUGH = 0.08
# The photo is known to show the chart; far from its light it matches less.
_MIN_SCORE = 0.7


@dataclass(frozen=True)
class RawLight:
    """A light as RawTherapee's custom white balance."""

    temperature: float
    green: float

    def profile(self) -> str:
        return (
            "\n[White Balance]\nEnabled=true\nSetting=Custom\n"
            f"Temperature={round(self.temperature)}\nGreen={self.green:.4f}\n"
            "Equal=1\nTemperatureBias=0\n"
        )


DAYLIGHT = RawLight(5500.0, 1.0)


def _white_of(temperature: np.ndarray) -> np.ndarray:
    """XYZ (Y = 1) of RawTherapee's light at a temperature: a black body up
    to 4000 K, daylight above."""
    t = np.asarray(temperature, dtype=np.float64)
    daylight_x = np.where(
        t <= 7000,
        -4.6070e9 / t**3 + 2.9678e6 / t**2 + 0.09911e3 / t + 0.244063,
        -2.0064e9 / t**3 + 1.9018e6 / t**2 + 0.24748e3 / t + 0.237040,
    )
    daylight_y = -3.0 * daylight_x**2 + 2.870 * daylight_x - 0.275
    body_x = -0.2661239e9 / t**3 - 0.2343589e6 / t**2 + 0.8776956e3 / t + 0.179910
    body_y = np.where(
        t <= 2222,
        -1.1063814 * body_x**3 - 1.34811020 * body_x**2 + 2.18555832 * body_x
        - 0.20219683,
        -0.9549476 * body_x**3 - 1.37418593 * body_x**2 + 2.09137015 * body_x
        - 0.16748867,
    )
    x = np.where(t <= 4000, body_x, daylight_x)
    y = np.where(t <= 4000, body_y, daylight_y)
    return np.stack([x / y, np.ones_like(x), (1.0 - x - y) / y], axis=-1)


def light_from_neutral(neutral, developed_at: RawLight) -> Optional[RawLight]:
    """The light in which a grey reads ``neutral`` (linear sRGB) when the RAW
    is developed for ``developed_at``."""
    colour = np.asarray(neutral, dtype=np.float64) * (1.0, 1.0 / developed_at.green, 1.0)
    d65 = _BRADFORD @ _XYZ_FROM_SRGB @ np.ones(3)
    # The light itself: undo the develop's adaptation to white.
    cone = _BRADFORD @ _XYZ_FROM_SRGB @ colour
    cone = cone * (_BRADFORD @ _white_of(developed_at.temperature)) / d65
    # What the grey would read in a develop for each temperature; the right
    # one has red equal to blue, and Green levels the rest.
    adapted = cone * d65 / (_white_of(_TEMPERATURES) @ _BRADFORD.T)
    shown = adapted @ np.linalg.inv(_BRADFORD @ _XYZ_FROM_SRGB).T
    if not np.all(np.isfinite(shown)):
        return None
    red, green, blue = np.maximum(shown, 1e-6).T
    best = int(np.argmin(np.abs(np.log(red / blue))))
    if best in (0, len(_TEMPERATURES) - 1):
        return None
    tint = math.sqrt(red[best] * blue[best]) / green[best]
    if not _GREEN_RANGE[0] <= tint <= _GREEN_RANGE[1]:
        return None
    return RawLight(float(_TEMPERATURES[best]), float(tint))


def read_chart_develop(rt_output: Path) -> Optional[tuple]:
    """What a neutral reads (linear sRGB, green = 1) in a scene develop that
    shows the chart, or None when the chart is not found in it."""
    import cv2

    scene = raw_scene.read_rawtherapee_float(rt_output)
    height, width = scene.shape[:2]
    scale = min(1.0, SEARCH_LONG_EDGE / max(height, width))
    small = cv2.resize(scene, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    peak = float(np.percentile(small.max(axis=2), 99.0))
    if not peak > 0.0:
        return None
    small = np.clip(small * np.float32(0.9 / peak), 0.0, 1.0)
    location = find_chart(
        np.rint(srgb_encode_extended(small) * 255.0).astype(np.uint8),
        _MIN_SCORE,
    )
    if location is None:
        return None

    def read(u: float, v: float, radius: float) -> Optional[np.ndarray]:
        pixels = read_disc(scene, u, v, radius)
        if pixels is None or not pixels.size:
            return None
        # Only the colour counts; a bright patch must not look blown out.
        top = float(np.percentile(pixels.max(axis=1), 98))
        if not top > 0.0:
            return None
        return srgb_encode_extended(np.clip(pixels * np.float32(0.5 / top), 0.0, 1.0))

    return chart_neutral(read_greys(location, read), None)


def is_close(neutral) -> bool:
    return all(abs(math.log(v)) <= CLOSE_ENOUGH for v in neutral)


def write_balanced_jpg(
    rt_output: Path,
    destination: Path,
    *,
    camera_jpg: Path,
    quality: int,
) -> dict:
    """Turn a scene develop that RawTherapee balanced for the chart's light
    into a JPG with the frame and the tones of ``camera_jpg``."""
    scene, look, summary = raw_scene.finish_balanced_develop(
        rt_output, camera_jpg, destination.parent
    )
    pixels = raw_scene.render_preview_u8(scene, look)
    del scene
    from faststack.imaging.editor import _srgb_icc_bytes

    options = {"quality": quality, "subsampling": 0}
    icc = _srgb_icc_bytes()
    if icc:
        options["icc_profile"] = icc
    try:
        with Image.open(camera_jpg) as original:
            exif = original.getexif()
            exif[0x0112] = 1  # the pixels are upright
            # Not the camera's colours any more (see camera_notes.py).
            exif[0x0131] = "RawTherapee, FastStack"
            options["exif"] = exif.tobytes()
    except Exception:  # an unreadable block must not cost the photo its colours
        log.warning("Could not copy the EXIF of %s", camera_jpg, exc_info=True)
    Image.fromarray(pixels).save(destination, "JPEG", **options)
    return summary
