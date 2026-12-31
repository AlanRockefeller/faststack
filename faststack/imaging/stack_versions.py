"""Other versions of an in-camera focus stack, made by OpenFocus.

The camera's stack ("<name> stacked.JPG") is stacked again from its input
frames with several of OpenFocus's methods, so the best one can be picked.
This module does the work that needs no Qt: running OpenFocus's command line,
turning its output into JPGs that carry the photo's EXIF, and keeping each
photo's versions in a folder of their own under the app data directory until
one is picked. The photo itself is never written here (see
faststack/controller/stack_versions.py for that).

The RAW version is stacked from the RAW frames at 16 bits. OpenFocus renders
RAWs flat and dark next to the camera, so the look of the camera's own stack
is measured (the same fit RAW mode uses, see raw_look) and stored with it: the
result is an ordinary scene develop that RAW mode can edit. The RAW stack is
asked for in Adobe RGB: some versions of OpenFocus put a tone curve of their own
into sRGB output, and nothing in the file says so.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageOps

from faststack.imaging import raw_scene
from faststack.imaging.raw_look import RawLook, fit_look
from faststack.io.utils import normalize_path_key

log = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
CAMERA_ID = "camera"
RAW_ID = "raw"
SCENE_NAME = "raw-linear.tif"

# Stop starting stacks below this much free space: one photo's versions take
# about 0.3 GB while they are made (OpenFocus's lossless output included).
MIN_FREE_BYTES = 3 * 1024**3
# Versions nobody picked from are removed after this long.
MAX_AGE_SECONDS = 30 * 24 * 60 * 60
# A folder without a manifest is one being written, or left by a crash.
_UNFINISHED_AGE_SECONDS = 24 * 60 * 60

_JPEG_QUALITY = 97
_MATCH_LONG_EDGE = 1800
_LOOK_LONG_EDGE = 1200

# How OpenFocus writes Adobe RGB (a plain power curve), and linear Adobe RGB to
# linear sRGB; both have a D65 white.
_ADOBE_GAMMA = 2.2
_ADOBE_TO_SRGB = np.array(
    [
        [1.39835574, -0.39835574, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, -0.04292898, 1.04292898],
    ],
    dtype=np.float32,
)


class StackingCancelled(Exception):
    """The user stopped the run."""


@dataclass(frozen=True)
class StackMethod:
    """One way to stack the frames again."""

    id: str
    label: str
    openfocus_method: str
    from_raw: bool = False


METHODS: tuple[StackMethod, ...] = (
    StackMethod("openfocus_b", "B", "openfocus_b"),
    StackMethod("openfocus_c", "C", "openfocus_c"),
    StackMethod("dtcwt", "DTCWT", "dtcwt"),
    StackMethod("openfocus_a", "A", "openfocus_a"),
    StackMethod(RAW_ID, "RAW", "openfocus_b", from_raw=True),
)
DEFAULT_METHOD_IDS = "openfocus_b, openfocus_c, dtcwt, raw"


def methods_from_setting(text: Optional[str]) -> list[StackMethod]:
    """The methods named in the [stack_versions] methods setting, in order."""
    by_id = {method.id: method for method in METHODS}
    wanted = [part.strip().casefold() for part in (text or "").split(",")]
    chosen = [by_id[name] for name in dict.fromkeys(wanted) if name in by_id]
    return chosen or methods_from_setting(DEFAULT_METHOD_IDS)


# ---------------------------------------------------------------------------
# Where versions are kept
# ---------------------------------------------------------------------------


def new_versions_dir(root: Path, photo: Path) -> Path:
    """A new folder for a run on this photo. Each run gets its own: undo may
    still need the versions of the one before."""
    key = normalize_path_key(photo) or str(photo)
    name = hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:20]
    return root / f"{name}-{uuid.uuid4().hex[:8]}"


def read_manifest(folder: Path) -> Optional[dict]:
    """A folder's manifest, or None when it is missing or not usable."""
    try:
        data = json.loads((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION:
        return None
    versions = data.get("versions")
    if not isinstance(data.get("photo"), str) or not isinstance(versions, list):
        return None
    data["versions"] = [
        entry
        for entry in versions
        if isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and isinstance(entry.get("file"), str)
        and Path(entry["file"]).name == entry["file"]
        and (folder / entry["file"]).is_file()
    ]
    if not any(entry["id"] != CAMERA_ID for entry in data["versions"]):
        return None
    return data


def write_manifest(folder: Path, manifest: dict) -> None:
    temp = folder / f"{MANIFEST_NAME}.tmp"
    temp.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    os.replace(temp, folder / MANIFEST_NAME)


def load_all(root: Path) -> dict[str, dict]:
    """Every photo's versions still waiting for a pick: {photo key: manifest}.

    Also tidies up: versions that were picked from or discarded, are older
    than MAX_AGE_SECONDS, or were left half made are removed.
    """
    found: dict[str, dict] = {}
    if not root.is_dir():
        return found
    now = time.time()
    for folder in root.iterdir():
        try:
            if not folder.is_dir():
                continue
            age = now - folder.stat().st_mtime
            manifest = read_manifest(folder)
            if manifest is None:
                stale = age > _UNFINISHED_AGE_SECONDS
            else:
                stale = age > MAX_AGE_SECONDS or (
                    bool(manifest.get("picked")) and age > _UNFINISHED_AGE_SECONDS
                )
            if stale:
                shutil.rmtree(folder, ignore_errors=True)
                continue
            if manifest is None or manifest.get("picked"):
                continue
            key = normalize_path_key(Path(manifest["photo"]))
            if key and (
                key not in found
                or manifest.get("created", 0) > found[key].get("created", 0)
            ):
                manifest["folder"] = str(folder)
                found[key] = manifest
        except OSError as exc:
            log.warning("Could not read stack versions in %s: %s", folder, exc)
    return found


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


def _load_upright_rgb(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        icc = img.info.get("icc_profile")
        upright = ImageOps.exif_transpose(img).convert("RGB")
        upright = raw_scene._reference_in_srgb(upright, icc)
        return np.asarray(upright)


def _photo_exif(path: Path) -> Optional[bytes]:
    """The photo's EXIF with the orientation reset: OpenFocus and this module
    write upright pixels."""
    from faststack.imaging.editor import sanitize_exif_orientation

    try:
        with Image.open(path) as img:
            return sanitize_exif_orientation(img.info.get("exif"))
    except Exception as exc:
        log.warning("Could not read the EXIF of %s: %s", path, exc)
        return None


def _save_jpg(
    rgb: Image.Image, path: Path, exif: Optional[bytes], icc: Optional[bytes] = None
) -> None:
    options: dict[str, Any] = {"quality": _JPEG_QUALITY, "subsampling": 0}
    if exif:
        options["exif"] = exif
    if icc:
        options["icc_profile"] = icc
    rgb.save(path, "JPEG", **options)


def match_frame(camera: np.ndarray, stacked: np.ndarray) -> Optional[np.ndarray]:
    """The 2x3 transform that takes pixels of *stacked* to *camera*.

    The camera crops its stack (about 13% a side on an OM-1) and enlarges it
    back to full size; OpenFocus keeps the whole frame. Both are uint8 RGB.
    None when the pictures cannot be matched reliably.
    """
    import cv2

    def small(img: np.ndarray) -> tuple[np.ndarray, float]:
        scale = min(1.0, _MATCH_LONG_EDGE / max(img.shape[:2]))
        size = (round(img.shape[1] * scale), round(img.shape[0] * scale))
        grey = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        return cv2.resize(grey, size, interpolation=cv2.INTER_AREA), scale

    camera_small, camera_scale = small(camera)
    stacked_small, stacked_scale = small(stacked)
    # A RAW render is much darker than the camera's JPG.
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    sift = cv2.SIFT_create(6000)
    points_s, found_s = sift.detectAndCompute(clahe.apply(stacked_small), None)
    points_c, found_c = sift.detectAndCompute(clahe.apply(camera_small), None)
    if found_s is None or found_c is None or min(len(found_s), len(found_c)) < 8:
        return None
    good = []
    for pair in cv2.BFMatcher().knnMatch(found_s, found_c, k=2):
        if len(pair) == 2 and pair[0].distance < 0.7 * pair[1].distance:
            good.append(pair[0])
    if len(good) < 40:
        return None
    source = np.float32([points_s[m.queryIdx].pt for m in good]) / stacked_scale
    target = np.float32([points_c[m.trainIdx].pt for m in good]) / camera_scale
    matrix, inliers = cv2.estimateAffinePartial2D(
        source, target, ransacReprojThreshold=4.0
    )
    if matrix is None or inliers is None or int(inliers.sum()) < 40:
        return None
    scale = float(np.hypot(matrix[0, 0], matrix[1, 0])) * (
        stacked.shape[1] / camera.shape[1]
    )
    turn = abs(float(np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0]))))
    if not 0.8 <= scale <= 1.7 or turn > 3.0:
        log.info("Stack versions: implausible match (scale %.3f, %.1f°)", scale, turn)
        return None
    return matrix


def camera_in_frame(
    camera: np.ndarray, matrix: np.ndarray, size: tuple[int, int]
) -> np.ndarray:
    """The camera's stack placed where it belongs in the whole frame, so that
    switching between versions does not move the picture. What the camera cut
    off is plain grey."""
    import cv2

    return cv2.warpAffine(
        camera,
        cv2.invertAffineTransform(matrix),
        size,
        flags=cv2.INTER_AREA,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(48, 48, 48),
    )


def _adobe_decode(codes: np.ndarray) -> np.ndarray:
    """OpenFocus's Adobe RGB output (0-1) as linear sRGB light. Colours outside
    sRGB come out below zero, as in RAW mode's own develops."""
    import cv2

    return cv2.transform(np.power(codes, np.float32(_ADOBE_GAMMA)), _ADOBE_TO_SRGB)


def fit_camera_look(
    linear: np.ndarray, camera: np.ndarray, matrix: np.ndarray
) -> tuple[np.ndarray, RawLook, dict]:
    """Give a linear RAW stack the look of the camera's stack.

    linear (float32, whole frame) is scaled in place by the fitted gains.
    Only the part the camera kept is compared.
    """
    import cv2

    scale = _LOOK_LONG_EDGE / max(camera.shape[:2])
    size = (round(camera.shape[1] * scale), round(camera.shape[0] * scale))
    # Shrink first (area average), then line up: warping straight down to this
    # size would sample single pixels.
    shrink = min(1.0, 2 * _LOOK_LONG_EDGE / max(linear.shape[:2]))
    reduced = cv2.resize(linear, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
    to_reduced = matrix.copy()
    to_reduced[:, :2] /= shrink
    small_scene = cv2.warpAffine(
        reduced, to_reduced * scale, size, flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    small_camera = (
        cv2.resize(camera, size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    )
    fit = fit_look(small_scene, small_camera, source="jpg")
    fit.bake(linear)
    return linear, fit.look, {"blocks": fit.blocks, "error": fit.error}


# ---------------------------------------------------------------------------
# Making the versions
# ---------------------------------------------------------------------------


def openfocus_args(
    method: StackMethod, frames: list[Path], output: Path, temp_dir: Path
) -> list[str]:
    # What _finish_raw decodes. OpenFocus before 2.1.3 refuses the option.
    color_space = ["--raw-color-space", "adobe"] if method.from_raw else []
    return [
        "-i",
        *(str(path) for path in frames),
        "-o",
        str(output),
        "--method",
        method.openfocus_method,
        "--align",
        "ecc",
        "--temp-dir",
        str(temp_dir),
        "--resource-preference",
        "responsive",
        *color_space,
    ]


def make_versions(
    *,
    photo: Path,
    camera_original: Path,
    jpg_frames: list[Path],
    raw_frames: list[Path],
    methods: list[StackMethod],
    root: Path,
    run_openfocus: Callable[[list[str]], None],
    progress: Callable[[str], None],
    cancelled: Callable[[], bool],
) -> dict:
    """Stack *photo*'s frames with every method; returns the manifest.

    camera_original is the camera's own stack (a -backup copy when the photo
    was edited). run_openfocus(args) runs the command line and raises on
    failure. A method that fails is noted in the manifest's "failed" and the
    others still run; with none left it raises RuntimeError.
    """

    def check() -> None:
        if cancelled():
            raise StackingCancelled()

    folder = new_versions_dir(root, photo)
    folder.mkdir(parents=True)
    temp_dir = folder / "work"
    temp_dir.mkdir()
    try:
        exif = _photo_exif(camera_original)
        camera = _load_upright_rgb(camera_original)
        versions: list[dict] = []
        failed: dict[str, str] = {}
        camera_file: Optional[str] = None
        for method in methods:
            check()
            frames = raw_frames if method.from_raw else jpg_frames
            if len(frames) < 2:
                failed[method.id] = (
                    "no RAW frames" if method.from_raw else "no JPG frames"
                )
                continue
            progress(method.label)
            output = temp_dir / f"{method.id}{'.tif' if method.from_raw else '.png'}"
            name = f"{method.id}.jpg"
            try:
                run_openfocus(openfocus_args(method, frames, output, temp_dir))
                check()
                if not output.is_file() or output.stat().st_size == 0:
                    raise RuntimeError("OpenFocus wrote no picture")
                if method.from_raw:
                    entry = _finish_raw(output, folder, name, camera, exif, frames)
                else:
                    with Image.open(output) as stacked:
                        rgb = stacked.convert("RGB")
                    with Image.open(frames[0]) as first:
                        icc = first.info.get("icc_profile")
                    _save_jpg(rgb, folder / name, exif, icc)
                    entry = {"size": list(rgb.size)}
                    if camera_file is None:
                        whole = np.asarray(rgb)
                        matrix = match_frame(camera, whole)
                        if matrix is not None:
                            _save_jpg(
                                Image.fromarray(
                                    camera_in_frame(camera, matrix, rgb.size)
                                ),
                                folder / "camera.jpg",
                                exif,
                            )
                            camera_file = "camera.jpg"
                versions.append(
                    {"id": method.id, "label": method.label, "file": name, **entry}
                )
            except StackingCancelled:
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                check()
                log.exception("Stacking %s with %s failed", photo.name, method.id)
                failed[method.id] = str(exc) or type(exc).__name__
            finally:
                output.unlink(missing_ok=True)
        check()
        if not versions:
            raise RuntimeError("; ".join(dict.fromkeys(failed.values())) or "no method")
        if camera_file is not None:
            versions.insert(
                0, {"id": CAMERA_ID, "label": "Camera", "file": camera_file}
            )
        manifest = {
            "version": MANIFEST_VERSION,
            "photo": str(photo),
            "created": time.time(),
            "frames": max(len(jpg_frames), len(raw_frames)),
            "versions": versions,
            "failed": failed,
        }
        shutil.rmtree(temp_dir, ignore_errors=True)
        write_manifest(folder, manifest)
        manifest["folder"] = str(folder)
        return manifest
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _finish_raw(
    output: Path,
    folder: Path,
    name: str,
    camera: np.ndarray,
    exif: Optional[bytes],
    frames: list[Path],
) -> dict:
    """OpenFocus's 16-bit RAW stack as a scene develop, plus its JPG."""
    import tifffile

    data = tifffile.imread(str(output))
    if data.dtype != np.uint16 or data.ndim != 3 or data.shape[2] < 3:
        raise RuntimeError(f"unexpected RAW stack ({data.dtype}, {data.shape})")
    codes = data[:, :, :3].astype(np.float32) / 65535.0
    del data
    matrix = match_frame(camera, np.rint(codes * 255.0).astype(np.uint8))
    if matrix is None:
        raise RuntimeError("the RAW stack could not be matched to the camera's")
    scene, look, summary = fit_camera_look(_adobe_decode(codes), camera, matrix)
    del codes
    log.info("Stack versions: RAW look fitted: %s", summary)
    raw_scene.write_scene_tiff(
        folder / SCENE_NAME,
        scene,
        look,
        {"stack": [path.name for path in frames]},
    )
    rgb = Image.fromarray(raw_scene.render_preview_u8(scene, look))
    _save_jpg(rgb, folder / name, exif)
    return {"scene": SCENE_NAME, "size": list(rgb.size)}
