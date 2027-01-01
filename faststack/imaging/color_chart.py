"""Find a ColorChecker in a photo and measure the light and the camera with it.

Works on the 24-patch chart (ColorChecker Classic, also the one in the
ColorChecker Passport), at any angle:

* :func:`find_chart` looks for the grid of square patches and checks the
  colours against the chart's.
* :func:`fit_curve` gets the tone curve of the camera's JPGs from the six grey
  patches: each reflects a known share of the same light.
* :func:`chart_neutral` gets the colour of that light from the greys.

Only the greys are used. Correcting the 18 colours as well was tried on real
photos: it changed little on patches it was not fitted to, and what it learned
from one photo made another worse.
"""

import logging
import math
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import numpy as np

from faststack.imaging.math_utils import _srgb_to_linear
from faststack.imaging.optional_deps import get_cv2
from faststack.imaging.wb_curve import (
    DEFAULT_CURVE,
    KNOT_STOPS,
    Knots,
    get_curve,
    parse_knots,
)

log = logging.getLogger(__name__)

# Long edge find_chart expects: patches are found from about 8 pixels up.
SEARCH_LONG_EDGE = 1600

COLUMNS, ROWS = 6, 4
# sRGB of the patches in reading order (dark skin ... bluish green, orange ...,
# blue ..., white ... black), as published for the chart.
_REFERENCE_SRGB = np.array(
    [
        (115, 82, 68),
        (194, 150, 130),
        (98, 122, 157),
        (87, 108, 67),
        (133, 128, 177),
        (103, 189, 170),
        (214, 126, 44),
        (80, 91, 166),
        (193, 90, 99),
        (94, 60, 108),
        (157, 188, 64),
        (224, 163, 46),
        (56, 61, 150),
        (70, 148, 73),
        (175, 54, 60),
        (231, 199, 31),
        (187, 86, 149),
        (8, 133, 161),
        (243, 243, 242),
        (200, 200, 200),
        (160, 160, 160),
        (122, 122, 121),
        (85, 85, 85),
        (52, 52, 52),
    ],
    dtype=np.float64,
)
_REFERENCE = _srgb_to_linear(_REFERENCE_SRGB / 255.0)
GREYS = slice(18, 24)  # white, N8, N6.5, N5, N3.5, black

# A placement of the chart must correlate this well with its colours. Real
# charts reach 0.91 to 0.95, and 0.80 to 0.83 when the photo is so far off in
# white balance that colours leave sRGB.
_MIN_SCORE = 0.8
_GOOD_SCORE = 0.90  # good enough to stop looking
_MIN_LATTICE = 8  # patches found on one grid before colours are compared
_MAX_SEEDS = 80

# A patch is read over this share of the grid's spacing around its centre.
_PATCH_RADIUS = 0.22

# Trust in each grey when measuring. The white patch absorbs some violet, so
# it reads yellowish under blue sky light; the darkest ones pick up glare.
_CURVE_WEIGHTS = np.array([0.8, 1.0, 1.0, 1.0, 1.0, 0.3])
_LIGHT_WEIGHTS = np.array([0.15, 1.0, 1.0, 1.0, 0.4, 0.0])
_CLIPPED = 250.0 / 255.0
_TOO_DARK = 4.0 / 255.0
# How firmly fit_curve holds on to the default curve's steps.
_CURVE_STIFFNESS = 0.35
_MAX_CURVE_ERROR = 0.2  # stops


@dataclass(frozen=True)
class ChartLocation:
    """Where the patches are, in [0, 1] of the photo's width and height."""

    centres: Tuple[Tuple[float, float], ...]  # 24, in the order above
    radii: Tuple[float, ...]  # fractions of the photo's diagonal
    score: float


# ---------------------------------------------------------------------------
# Finding the chart
# ---------------------------------------------------------------------------


def _find_squares(rgb: np.ndarray, cv2) -> np.ndarray:
    """Square-ish blobs lighter than their surroundings: rows of
    (x, y, edge 1 x, y, edge 2 x, y, size), largest first."""
    found: List[tuple] = []
    area_max = rgb.shape[0] * rgb.shape[1] * 0.02
    kernel = np.ones((3, 3), np.uint8)
    for channel in (rgb.max(axis=2), cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)):
        channel = cv2.GaussianBlur(channel, (3, 3), 0)
        for block in (31, 71, 151):
            for offset in (-3, -10):
                mask = cv2.adaptiveThreshold(
                    channel,
                    255,
                    cv2.ADAPTIVE_THRESH_MEAN_C,
                    cv2.THRESH_BINARY,
                    block,
                    offset,
                )
                mask = cv2.erode(mask, kernel)
                contours = cv2.findContours(
                    mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
                )[0]
                for contour in contours:
                    area = cv2.contourArea(contour)
                    if not 60 < area < area_max:
                        continue
                    box = cv2.minAreaRect(contour)
                    (x, y), (w, h), _angle = box
                    if min(w, h) < 7 or max(w, h) > 1.6 * min(w, h):
                        continue
                    if area < 0.8 * w * h:
                        continue
                    corners = cv2.boxPoints(box)
                    side, other = corners[1] - corners[0], corners[2] - corners[1]
                    found.append((x, y, *side, *other, math.sqrt(w * h)))
    if not found:
        return np.zeros((0, 7))
    squares = np.array(sorted(found, key=lambda s: -s[6]))
    # The thresholds find most patches several times over.
    keep: List[int] = []
    for i, square in enumerate(squares):
        if keep:
            kept = squares[keep]
            distance = np.hypot(kept[:, 0] - square[0], kept[:, 1] - square[1])
            if (distance <= 0.35 * kept[:, 6]).any():
                continue
        keep.append(i)
    return squares[keep]


def _neighbour(squares: np.ndarray, near: np.ndarray, seed: int, along: np.ndarray):
    """The step to the closest square of like size in a direction, or None."""
    size = squares[seed, 6]
    direction = along / np.hypot(*along)
    offsets = squares[near, :2] - squares[seed, :2]
    distance = np.hypot(offsets[:, 0], offsets[:, 1])
    forward = offsets @ direction
    sideways = np.abs(offsets[:, 0] * direction[1] - offsets[:, 1] * direction[0])
    good = (
        (distance > 0.95 * size)
        & (distance < 1.75 * size)
        & (forward > 0)
        & (sideways < 0.22 * distance)
    )
    if not good.any():
        return None
    return offsets[np.argmin(np.where(good, distance, np.inf))]


def _grow_lattice(squares: np.ndarray, seed: int) -> Optional[dict]:
    """Squares on one regular grid with ``seed``: (column, row) -> index."""
    size = squares[seed, 6]
    near = np.flatnonzero(
        (squares[:, 6] > 0.65 * size) & (squares[:, 6] < 1.5 * size)
    )
    steps = []
    for edge in (squares[seed, 2:4], squares[seed, 4:6]):
        step = _neighbour(squares, near, seed, edge)
        if step is None:
            back = _neighbour(squares, near, seed, -edge)
            step = None if back is None else -back
        if step is None:
            return None
        steps.append(step)
    centres = squares[near, :2]
    cells = {(0, 0): seed}
    taken = {seed}
    queue = [((0, 0), *steps)]
    while queue:
        (i, j), u, v = queue.pop(0)
        origin = squares[cells[i, j], :2]
        for di, dj in (
            (1, 0),
            (-1, 0),
            (0, 1),
            (0, -1),
            (1, 1),
            (1, -1),
            (-1, 1),
            (-1, -1),
        ):
            cell = (i + di, j + dj)
            if cell in cells or max(abs(cell[0]), abs(cell[1])) > 7:
                continue
            distance = np.hypot(*(centres - (origin + di * u + dj * v)).T)
            closest = int(np.argmin(distance))
            index = int(near[closest])
            if distance[closest] >= 0.2 * size or index in taken:
                continue
            cells[cell] = index
            taken.add(index)
            moved = squares[index, :2] - origin
            # Follow perspective: the step drifts along the grid.
            queue.append(
                (
                    cell,
                    0.6 * u + 0.4 * di * moved if dj == 0 else u,
                    0.6 * v + 0.4 * dj * moved if di == 0 else v,
                )
            )
    return cells if len(cells) >= _MIN_LATTICE else None


# Chart cell (column, row) of each patch, turned by 0, 90, 180 and 270 degrees.
_CELLS = np.array([(c, r) for r in range(ROWS) for c in range(COLUMNS)])
_TURNS = [
    np.stack([c * _CELLS[:, 0] - s * _CELLS[:, 1], s * _CELLS[:, 0] + c * _CELLS[:, 1]], 1)
    for c, s in ((1, 0), (0, 1), (-1, 0), (0, -1))
]


def _colour_scores(colours: np.ndarray) -> np.ndarray:
    """How well (N, 24, 3) linear colours match the chart, at most 1.

    Compares logs after taking out each channel's mean, so neither exposure
    nor a colour cast matters, and allows one contrast for the whole chart.
    """
    seen = np.log2(np.maximum(colours, 0.002))
    known = np.log2(np.maximum(_REFERENCE, 0.004))
    seen = seen - seen.mean(axis=1, keepdims=True)
    known = known - known.mean(axis=0)
    product = np.einsum("nij,ij->n", seen, known)
    size = np.sqrt((seen**2).sum(axis=(1, 2)) * (known**2).sum())
    return product / np.maximum(size, 1e-9)


def _place_chart(rgb: np.ndarray, squares: np.ndarray, cells: dict, cv2):
    """Best placement of the chart on a grid: (score, centres, radii)."""
    keys = np.array(list(cells), dtype=np.float32)
    points = squares[list(cells.values()), :2].astype(np.float32)
    size = float(np.median(squares[list(cells.values()), 6]))
    to_image, _ = cv2.findHomography(keys, points, cv2.RANSAC, 0.2 * size)
    if to_image is None:
        return None
    # Dark patches are rarely found as squares: look two cells further out.
    low = keys.min(axis=0).astype(int) - 2
    high = keys.max(axis=0).astype(int) + 2
    columns, rows = high - low + 1
    if max(columns, rows) < COLUMNS or min(columns, rows) < ROWS:
        return None
    grid = np.stack(
        np.meshgrid(np.arange(low[0], high[0] + 1), np.arange(low[1], high[1] + 1)), -1
    ).reshape(-1, 2)

    def project(cells_xy: np.ndarray) -> np.ndarray:
        return cv2.perspectiveTransform(cells_xy[None].astype(np.float32), to_image)[0]

    centres = project(grid)
    radii = _PATCH_RADIUS * np.hypot(*(project(grid + [1, 0]) - centres).T)
    height, width = rgb.shape[:2]
    colours = np.full((len(grid), 3), np.nan)
    for n, ((x, y), radius) in enumerate(zip(centres, radii)):
        if not (math.isfinite(x) and math.isfinite(y) and radius < 0.2 * width):
            continue
        r = max(2, int(radius))
        cx, cy = int(round(x)), int(round(y))
        if cx - r < 0 or cy - r < 0 or cx + r >= width or cy + r >= height:
            continue
        patch = rgb[cy - r : cy + r + 1, cx - r : cx + r + 1]
        colours[n] = patch.reshape(-1, 3).mean(axis=0)
    colours = _srgb_to_linear(colours / 255.0)

    # The grid's axes may be left-handed; the photo itself is never mirrored.
    mirrored = np.linalg.det(to_image[:2, :2]) < 0
    placements = []
    for turn in _TURNS:
        chart = turn * [1, -1] if mirrored else turn
        start, end = chart.min(axis=0), chart.max(axis=0)
        for ox in range(low[0] - start[0], high[0] - end[0] + 1):
            for oy in range(low[1] - start[1], high[1] - end[1] + 1):
                at = chart + [ox, oy] - low
                placements.append(at[:, 1] * columns + at[:, 0])
    if not placements:
        return None
    index = np.array(placements)
    seen = colours[index]
    whole = np.isfinite(seen).all(axis=(1, 2))
    if not whole.any():
        return None
    index, seen = index[whole], seen[whole]
    scores = _colour_scores(seen)
    # The greys go from white to black.
    greys = seen[:, GREYS].mean(axis=2)
    scores[~(np.diff(greys, axis=1) < 0.0).all(axis=1)] = 0.0
    best = int(np.argmax(scores))
    return float(scores[best]), centres[index[best]], radii[index[best]]


def find_chart(
    rgb: np.ndarray, min_score: float = _MIN_SCORE
) -> Optional[ChartLocation]:
    """The colour chart in an sRGB photo (H, W, 3 uint8), or None.

    Meant for a copy of the photo about SEARCH_LONG_EDGE long. A very dark
    or very bright photo works as long as the patches can be told apart.
    A lower ``min_score`` suits a photo known to show the chart.
    """
    cv2 = get_cv2()
    if cv2 is None or rgb.ndim != 3 or min(rgb.shape[:2]) < 60:
        return None
    rgb = np.ascontiguousarray(rgb[:, :, :3])
    squares = _find_squares(rgb, cv2)
    best = None
    tried: set = set()
    for seed in range(min(len(squares), _MAX_SEEDS)):
        if seed in tried:
            continue
        cells = _grow_lattice(squares, seed)
        if cells is None:
            continue
        placed = _place_chart(rgb, squares, cells, cv2)
        if placed is None:
            continue
        if best is None or placed[0] > best[0]:
            best = placed
        if placed[0] >= min_score:
            # Its squares would only find the same chart again.
            tried.update(cells.values())
        if placed[0] >= _GOOD_SCORE:
            break
    if best is None or best[0] < min_score:
        log.debug(
            "No colour chart: %d squares, best match %.3f",
            len(squares),
            best[0] if best else 0.0,
        )
        return None
    score, centres, radii = best
    height, width = rgb.shape[:2]
    diagonal = math.hypot(width, height)
    return ChartLocation(
        tuple((float(x) / width, float(y) / height) for x, y in centres),
        tuple(float(r) / diagonal for r in radii),
        score,
    )


# ---------------------------------------------------------------------------
# Measuring with it
# ---------------------------------------------------------------------------


def read_greys(
    location: ChartLocation,
    read_disc: Callable[[float, float, float], Optional[np.ndarray]],
) -> np.ndarray:
    """(6, 3) mean linear light of the grey patches, white to black.

    ``read_disc(u, v, radius)`` returns the sRGB pixels of a disc. A patch
    that is blown out, or too dark to tell its colour, reads NaN.
    """
    greys = np.full((6, 3), np.nan)
    for n, (centre, radius) in enumerate(
        zip(location.centres[GREYS], location.radii[GREYS])
    ):
        pixels = read_disc(*centre, radius)
        if pixels is None or len(pixels) == 0:
            continue
        if np.mean(pixels.max(axis=1) >= _CLIPPED) > 0.02:
            continue
        if pixels.mean(axis=0).min() < _TOO_DARK:
            continue
        greys[n] = _srgb_to_linear(pixels.astype(np.float64)).mean(axis=0)
    return greys


def fit_curve(greys: np.ndarray) -> Optional[Knots]:
    """The camera's tone curve from the greys of its JPG, or None.

    A grey reflecting the share p of the light shows, in channel c, the
    display light f(p * light_c). So the curve's log2 at each value read is
    log2 p + log2 light_c: linear in the knots and in the light's three
    unknowns. The steps between knots are held near the default curve's,
    which also fills in the brightnesses the chart does not cover.
    """
    usable = np.isfinite(greys).all(axis=1)
    if np.count_nonzero(usable) < 4:
        return None
    stops = np.asarray(KNOT_STOPS, dtype=np.float64)
    count = len(stops)
    rows, targets, weights = [], [], []
    for n in np.flatnonzero(usable):
        reflects = math.log2(_REFERENCE[GREYS][n, 1])
        for c in range(3):
            at = float(np.clip(math.log2(greys[n, c]), stops[0], stops[-1]))
            low = min(count - 2, int(at - stops[0]))
            part = at - stops[low]
            row = np.zeros(count + 3)
            row[low], row[low + 1] = 1.0 - part, part
            row[count + c] = -1.0
            rows.append(row)
            targets.append(reflects)
            # White's violet loss is in its blue channel.
            weights.append(_CURVE_WEIGHTS[n] * (0.4 if n == 0 and c == 2 else 1.0))
    measured = len(rows)
    for k in range(count - 1):
        row = np.zeros(count + 3)
        row[k], row[k + 1] = -1.0, 1.0
        rows.append(row)
        targets.append(DEFAULT_CURVE[k + 1] - DEFAULT_CURVE[k])
        weights.append(_CURVE_STIFFNESS)
    anchor = np.zeros(count + 3)
    anchor[count - 1] = 1.0
    rows.append(anchor)
    targets.append(0.0)
    weights.append(100.0)
    a, b, w = np.array(rows), np.array(targets), np.array(weights)
    solution = np.linalg.lstsq(a * w[:, None], b * w, rcond=None)[0]
    off = (a @ solution - b)[:measured]
    error = float(np.sqrt(np.average(off**2, weights=w[:measured])))
    knots = solution[:count] - solution[count - 1]
    curve = parse_knots([round(float(v), 4) + 0.0 for v in knots])
    log.debug("Chart tone curve: off by %.3f stops, %s", error, curve)
    if curve is None or error > _MAX_CURVE_ERROR:
        return None
    return curve


def chart_neutral(
    greys: np.ndarray, knots: Optional[Knots]
) -> Optional[Tuple[float, float, float]]:
    """The light's colour: what a neutral reads in scene light, green = 1.

    ``knots`` is the tone curve of the photo the greys were read from; None
    when they are scene light already (a RAW develop).
    """
    usable = np.isfinite(greys).all(axis=1) & (greys.min(axis=1) > 0.0)
    weights = np.where(usable, _LIGHT_WEIGHTS, 0.0)
    if weights.sum() < 1.0:
        return None  # no more than white and near-black left
    scene = np.where(usable[:, None], greys, 1.0)
    if knots is not None:
        scene = get_curve(knots).to_scene(scene)
    logs = np.log(scene / scene[:, 1:2])
    mean = (logs * weights[:, None]).sum(axis=0) / weights.sum()
    return tuple(float(v) for v in np.exp(mean))


def light_to_keep(neutral, strength: float) -> tuple:
    """The part of a light that a correction of this strength leaves in the
    photo, as what a grey then reads (linear, green = 1).

    Making the greys of a photo taken in the shade exactly neutral looks too
    warm: the shade's blue belongs to the scene, and it hides how much a
    camera's contrast strengthens dark browns. So only ``strength`` of the
    blue (or yellow) is taken out. Green and magenta always go.
    """
    red, _green, blue = neutral
    ratio = (red / blue) ** (1.0 - strength)
    # Red and blue in this ratio that are neither green nor magenta beside
    # green = 1: X / Xn = Y for linear sRGB (CIELAB a* = 0).
    kept_blue = 0.3390 / (0.2213 * ratio + 0.1177)
    return ratio * kept_blue, 1.0, kept_blue
