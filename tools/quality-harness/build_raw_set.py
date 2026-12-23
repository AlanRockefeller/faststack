#!/usr/bin/env python3
"""Build a blind test of the camera's JPG against FastStack's RAW develop.

    python tools/quality-harness/build_raw_set.py \
        --photos "/path/to/2026" --out ./raw-set

--photos holds JPG+RAW pairs, directly or in subfolders; it is only read.
The tool picks well-lit single shots (low ISO, well exposed, sharp, not edited,
not part of a bracket), copies them to a work folder, and lets a real FastStack
running offscreen make both versions with a settings folder of its own: the RAW
as RAW mode develops it, and Shift+L (auto white balance + levels) on the JPG
and on the RAW. Open OUT/index.html in a browser; nothing is uploaded.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

RAW_SUFFIXES = (".orf", ".dng", ".nef", ".cr2", ".cr3", ".arw", ".rw2", ".raf")
MAX_ISO = 400
BRACKET_SECONDS = 3.0
TILE = 700  # sharpness is judged on tiles this size
PANEL = 160  # CSS px of the page's side panel, see raw_page.html
MAX_SHIFT = 2.0  # px between the two versions, middle of the picture
MAX_BEND = 5.0  # the same in any quarter of it
# Below this the two do not line up: on some lenses (wide angles) the camera
# straightens its JPG more than the RAW develop does. Flipping would show the
# picture bend, which gives the RAW away and says nothing about quality.
MIN_SSIM = {"settled_fit": 0.93, "zoom100": 0.6}


# --------------------------------------------------------------------------
# choosing photos
# --------------------------------------------------------------------------
def shot_info(path: Path):
    """(capture time in seconds, ISO) from EXIF; None when either is missing."""
    try:
        with Image.open(path) as img:
            exif = img.getexif().get_ifd(0x8769)
        stamp = time.mktime(time.strptime(exif[0x9003][:19], "%Y:%m:%d %H:%M:%S"))
        iso = exif[0x8827]
        return stamp, int(iso[0] if isinstance(iso, tuple) else iso)
    except Exception:
        return None


def edited_names(folder: Path) -> set:
    """Lower-case names of photos FastStack has edited or restacked here."""
    try:
        entries = json.loads((folder / "faststack.json").read_text("utf-8"))["entries"]
    except (OSError, ValueError, KeyError):
        return set()
    return {
        key.lower()
        for key, meta in entries.items()
        if isinstance(meta, dict) and (meta.get("edited") or meta.get("restacked"))
    }


def exposure_and_sharpness(path: Path):
    """(median grey, clipped share, best tile's detail, its centre as x, y)."""
    with Image.open(path) as img:
        grey = np.asarray(ImageOps.exif_transpose(img).convert("L"), np.float32)
    detail = np.abs(grey - cv2.GaussianBlur(grey, (0, 0), 0.7))
    # Tiles need contrast as well as detail, see USABLE in build_set.py.
    best = (0.0, 0.5, 0.5)
    height, width = grey.shape
    half = TILE // 2
    for y in range(half, height - half, half):
        for x in range(half, width - half, half):
            box = np.s_[y - half : y + half, x - half : x + half]
            if grey[box].std() >= 15 and detail[box].mean() > best[0]:
                best = (float(detail[box].mean()), x / width, y / height)
    return float(np.median(grey)), float((grey > 250).mean()), *best


def choose(root: Path, count: int, log=print, used=frozenset()):
    """The sharpest well-lit single shot of each day, days spread over them all.
    used holds the folders of an earlier set, which are left out."""
    per_day = []
    folders = [root, *sorted(p for p in root.iterdir() if p.is_dir())]
    folders = [p for p in folders if p not in used]
    # Golden-ratio steps: however many days are needed, they are spread out.
    order = sorted(range(len(folders)), key=lambda i: i * 0.6180339887 % 1)
    pool = ThreadPoolExecutor(min(8, os.cpu_count() or 1))
    for folder in (folders[i] for i in order):
        if len(per_day) >= count:
            break
        files = {e.name.lower(): Path(e.path) for e in os.scandir(folder)}
        raws = {Path(n).stem: p for n, p in files.items() if n.endswith(RAW_SUFFIXES)}
        edited = edited_names(folder)
        pairs = [
            (name, path)
            for name, path in files.items()
            if name.endswith((".jpg", ".jpeg")) and Path(name).stem in raws
        ]
        infos = pool.map(shot_info, [path for _name, path in pairs])
        shots = sorted((*i, *pair) for i, pair in zip(infos, pairs) if i is not None)
        found = []
        for i, (stamp, iso, name, path) in enumerate(shots):
            neighbours = shots[max(0, i - 1) : i] + shots[i + 1 : i + 2]
            stem = Path(name).stem
            if (
                iso > MAX_ISO
                or name in edited
                or stem in edited
                or any(n.startswith(f"{stem}-backup") for n in files)
                or any(abs(s[0] - stamp) < BRACKET_SECONDS for s in neighbours)
            ):
                continue
            found.append((path, raws[stem]))
        # Decoding is the slow part: look at no more than 8 a day.
        found = found[:: max(1, -(-len(found) // 8))]
        scored = []
        for (jpg, raw), (median, clipped, detail, x, y) in zip(
            found, pool.map(exposure_and_sharpness, [jpg for jpg, _raw in found])
        ):
            if 60 <= median <= 185 and clipped < 0.02 and detail >= 2.5:
                scored.append((detail, jpg, raw, x, y))
        if scored:
            log(f"  {folder.name}: looked at {len(found)}, {len(scored)} usable")
            per_day.append(sorted(scored, reverse=True, key=lambda s: s[0]))
    pool.shutdown()
    picks, stems = [], set()
    while len(picks) < count and any(per_day):
        for day in per_day:
            if day and len(picks) < count:
                pick = day.pop(0)
                # The renders are named after the photo.
                if pick[1].stem.casefold() not in stems:
                    stems.add(pick[1].stem.casefold())
                    picks.append(pick)
    return picks


# --------------------------------------------------------------------------
# making the versions, inside a real FastStack
# --------------------------------------------------------------------------
def drive(folder: Path, raw_mode: bool, out: Path) -> None:
    """Run in a process of its own: develop and auto-adjust every photo."""

    def work():
        from PySide6.QtCore import QTimer

        from faststack.imaging import raw_scene

        controller = None
        while controller is None or not getattr(controller, "main_window", None):
            time.sleep(0.5)
            controller = next(
                (o for o in gc.get_objects() if type(o).__name__ == "AppController"),
                None,
            )

        def gui(fn):
            done, box = threading.Event(), {}

            def run():
                try:
                    box["value"] = fn()
                except Exception as exc:
                    box["error"] = exc
                done.set()

            QTimer.singleShot(0, controller, run)
            if not done.wait(120):
                raise TimeoutError("FastStack did not answer")
            if "error" in box:
                raise box["error"]
            return box.get("value")

        def until(check, what, seconds=240):
            end = time.monotonic() + seconds
            while not check():
                if time.monotonic() > end:
                    raise TimeoutError(what)
                time.sleep(0.3)

        def version(path):
            """Changes when path is replaced. FastStack keeps the photo's own
            modification time on a save, so that says nothing."""
            try:
                stat = path.stat()
            except OSError:
                return None
            return stat.st_ino, stat.st_ctime_ns, stat.st_size

        def settled(path, before):
            now = version(path)
            if now is None or now == before:
                return False
            time.sleep(1.5)
            return version(path) == now

        until(lambda: gui(lambda: len(controller.image_files)), "no photos listed")
        for path in sorted(folder.glob("*.jpg")):
            stem = path.stem
            try:
                index = gui(
                    lambda p=path: next(
                        i
                        for i, f in enumerate(controller.image_files)
                        if f.path.name == p.name
                    )
                )
                gui(lambda i=index: controller.jump_to_image(i))
                time.sleep(1)
                result = path
                if raw_mode:
                    gui(controller.enable_raw_editing)
                    scene = raw_scene.scene_path_for(path)

                    def loaded(s=scene):
                        editor = controller.image_editor
                        return gui(lambda: str(editor.current_filepath or "")) == str(s)

                    until(
                        lambda: loaded()
                        or not gui(controller.is_raw_developing_current),
                        "RAW develop",
                    )
                    # A failed develop (the log says why) never loads.
                    until(loaded, "RAW develop did not load", 20)
                    values, look, _info = raw_scene.read_scene_tiff(scene)
                    Image.fromarray(raw_scene.render_preview_u8(values, look)).save(
                        out / f"{stem}__raw.png", compress_level=1
                    )
                    del values
                    result = path.with_name(f"{stem}-developed.jpg")
                before = version(result)
                gui(controller.quick_auto_adjust)
                time.sleep(1)
                gui(controller.save_edited_image)
                until(lambda r=result, b=before: settled(r, b), "save", 90)
                shutil.copy2(
                    result, out / f"{stem}__{'raw' if raw_mode else 'jpg'}_auto.jpg"
                )
                if raw_mode:
                    scene.unlink()  # 120 MB each
                    for used in folder.glob(f"{stem}.*"):
                        if used.suffix.lower() in RAW_SUFFIXES:
                            used.unlink()
                print(f"  {stem}: done", flush=True)
            except Exception:
                print(f"  {stem}: {traceback.format_exc()}", flush=True)
        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=work, daemon=True).start()
    sys.argv = ["faststack", "--loupe", str(folder)]
    from faststack.app import cli

    cli()


def run_drive(folder: Path, raw_mode: bool, out: Path, work: Path) -> None:
    settings = work / "settings" / "faststack"
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "faststack.ini").write_text(
        "[core]\ntour_seen = True\n[updates]\ncheck_for_updates = false\n"
    )
    log_path = work / f"faststack-{'raw' if raw_mode else 'jpg'}.log"
    command = [sys.executable, __file__, "--drive", str(folder), "--out", str(out)]
    if raw_mode:
        command.append("--raw-mode")
    env = {
        **os.environ,
        "APPDATA": str(settings.parent),
        "QT_QPA_PLATFORM": "offscreen",
    }
    with log_path.open("w") as stream:
        subprocess.run(command, env=env, stdout=stream, stderr=stream, check=False)
    for line in log_path.read_text(errors="replace").splitlines():
        if re.match(r"  \S+: ", line):
            print(line)


# --------------------------------------------------------------------------
# the page
# --------------------------------------------------------------------------
COMPARISONS = {
    "raw_plain": dict(
        title="No edits",
        a="Camera JPG",
        b="RAW, as FastStack develops it",
        win="The camera's JPG is good enough unedited",
    ),
    "raw_auto": dict(
        title="After auto-adjust (Shift+L)",
        a="Auto-adjusted JPG",
        b="Auto-adjusted RAW",
        win="Editing the JPG is good enough",
    ),
}
CONDITIONS = {
    "settled_fit": "Whole photo, fitted",
    "zoom100": "Sharpest part, at 100%",
}


def load(path: Path) -> np.ndarray:
    from faststack.imaging.raw_scene import _reference_in_srgb

    with Image.open(path) as img:
        icc = img.info.get("icc_profile")
        upright = ImageOps.exif_transpose(img).convert("RGB")
        return np.asarray(_reference_in_srgb(upright, icc))


def offset(a: np.ndarray, b: np.ndarray):
    """How far b's picture is moved from a's, in pixels, and how sure that is."""
    grey = [cv2.cvtColor(v, cv2.COLOR_RGB2GRAY).astype(np.float32) for v in (a, b)]
    window = cv2.createHanningWindow(grey[0].shape[::-1], cv2.CV_32F)
    return cv2.phaseCorrelate(grey[0], grey[1], window)


def bend(a: np.ndarray, b: np.ndarray) -> float:
    """The largest shift in any quarter of the picture that has detail."""
    half_h, half_w = a.shape[0] // 2, a.shape[1] // 2
    worst = 0.0
    for top in (0, half_h):
        for left in (0, half_w):
            box = np.s_[top : top + half_h, left : left + half_w]
            shift, sure = offset(a[box], b[box])
            if sure > 0.1:
                worst = max(worst, *map(abs, shift))
    return worst


def corner(arr: np.ndarray, x: float, y: float, size) -> tuple:
    """Top left of a view of this size around x, y (shares of the picture)."""
    height, width = arr.shape[:2]
    return (
        int(np.clip(x * width - size[0] / 2, 0, max(0, width - size[0]))),
        int(np.clip(y * height - size[1] / 2, 0, max(0, height - size[1]))),
    )


def same_spot(a: np.ndarray, b: np.ndarray, x: float, y: float, size):
    """The same part of both at 100%. Camera and RAW frames can differ by a few
    pixels, so b's view follows what a shows, and both lose the same edge."""
    left, top = corner(a, x, y, size)
    va = a[top : top + size[1], left : left + size[0]]
    vb = b[top : top + size[1], left : left + size[0]]
    dx, dy = (int(round(v)) for v in offset(va, vb)[0])
    if (dx or dy) and max(abs(dx), abs(dy)) < 60:
        height, width = a.shape[:2]
        x0, y0 = max(left, -dx), max(top, -dy)
        x1 = min(left + size[0], width, width - dx)
        y1 = min(top + size[1], height, height - dy)
        va, vb = a[y0:y1, x0:x1], b[y0 + dy : y1 + dy, x0 + dx : x1 + dx]
    return va, vb


def build_page(picks, renders: Path, out: Path, screen, scale: float) -> None:
    from build_set import metrics

    area = (int(screen[0] - PANEL * scale), screen[1])

    images = out / "img"
    images.mkdir(parents=True, exist_ok=True)
    trials, rejected = [], []
    for number, (_detail, jpg, _raw, x, y) in enumerate(picks):
        stem = jpg.stem
        pairs = {
            "raw_plain": (jpg, renders / f"{stem}__raw.png"),
            "raw_auto": (
                renders / f"{stem}__jpg_auto.jpg",
                renders / f"{stem}__raw_auto.jpg",
            ),
        }
        for key, paths in pairs.items():
            if not all(p.exists() for p in paths):
                rejected.append(f"{stem} {key}: a version is missing")
                continue
            a, b = (load(p) for p in paths)
            if a.shape != b.shape:
                rejected.append(f"{stem} {key}: {a.shape} and {b.shape}")
                continue
            fit = min(area[0] / a.shape[1], area[1] / a.shape[0], 1.0)
            size = (round(a.shape[1] * fit), round(a.shape[0] * fit))
            views = {
                "settled_fit": [
                    cv2.resize(v, size, interpolation=cv2.INTER_AREA) for v in (a, b)
                ],
                "zoom100": same_spot(a, b, x, y, area),
            }
            for cond, (va, vb) in views.items():
                (dx, dy), _sure = offset(va, vb)
                bent = bend(va, vb)
                measured = metrics(va, vb)
                found = (
                    f"{stem} {key} {cond}: moved {max(abs(dx), abs(dy)):.1f} px, "
                    f"bent {bent:.1f} px, ssim {measured['ssim']:.2f}"
                )
                if (
                    max(abs(dx), abs(dy)) > MAX_SHIFT
                    or bent > MAX_BEND
                    or measured["ssim"] < MIN_SSIM[cond]
                ):
                    rejected.append(found)
                    continue
                print(" ", found)
                names = []
                for side, view in (("A", va), ("B", vb)):
                    name = f"{number:02d}_{key}_{cond}_{side}.jpg"
                    # Lossless would be over a gigabyte at this size.
                    Image.fromarray(view).save(
                        images / name, "JPEG", quality=97, subsampling=0
                    )
                    names.append(name)
                trials.append(
                    dict(
                        id=f"{number:02d}_{key}_{cond}",
                        cmp=key,
                        cond=cond,
                        cat="well_lit",
                        scene=stem,
                        a=names[0],
                        b=names[1],
                        w=va.shape[1],
                        h=va.shape[0],
                        m=measured,
                    )
                )
    if not trials:
        for line in rejected:
            print("  left out:", line)
        raise SystemExit("none of the photos' versions line up: no page written")
    data = dict(
        build=time.strftime("%Y-%m-%d %H:%M:%S"),
        screen=list(screen),
        conditions=CONDITIONS,
        comparisons=COMPARISONS,
        trials=trials,
    )
    # The data goes inside the page, so that it works from a file.
    page = (HERE / "raw_page.html").read_text("utf-8")
    if "/*DATA*/null" not in page:
        raise SystemExit("raw_page.html changed: its /*DATA*/ marker is gone")
    packed = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    (out / "index.html").write_text(page.replace("/*DATA*/null", packed), "utf-8")
    print(f"{len(trials)} pairs from {len({t['scene'] for t in trials})} photos")
    for line in rejected:
        print("  left out:", line)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--photos", type=Path, help="folder of JPG+RAW pairs (only read)")
    ap.add_argument("--out", type=Path, default=Path("raw-set"))
    ap.add_argument(
        "--count",
        type=int,
        default=18,
        help="photos to try; those whose versions do not line up are left out",
    )
    ap.add_argument("--screen", default="3840x2400", help="its pixels, WxH")
    ap.add_argument("--scale", type=float, default=2.0, help="its display scaling")
    ap.add_argument(
        "--renders",
        type=Path,
        help="keep the full-size versions here, and use them again if they exist",
    )
    ap.add_argument(
        "--not-from",
        type=Path,
        help="the --renders folder of an earlier set: take no photos of its days",
    )
    ap.add_argument("--drive", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--raw-mode", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.drive:
        drive(args.drive, args.raw_mode, args.out)
        return
    screen = tuple(int(v) for v in args.screen.lower().split("x"))
    args.out.mkdir(parents=True, exist_ok=True)
    listed = args.renders / "picks.json" if args.renders else None
    if listed is not None and listed.exists():
        picks = [
            (detail, Path(jpg), Path(raw), x, y)
            for detail, jpg, raw, x, y in json.loads(listed.read_text("utf-8"))
        ]
        build_page(picks, args.renders, args.out, screen, args.scale)
        print(f"open {args.out / 'index.html'}")
        return
    if not args.photos or not args.photos.is_dir():
        ap.error("--photos must be a folder")
    print("choosing photos ...")
    used = frozenset()
    if args.not_from:
        earlier = json.loads((args.not_from / "picks.json").read_text("utf-8"))
        used = frozenset(Path(jpg).parent for _d, jpg, _r, _x, _y in earlier)
    picks = choose(args.photos, args.count, used=used)
    if not picks:
        raise SystemExit("no well-lit single shots with a RAW found")
    with tempfile.TemporaryDirectory(prefix="work-", dir=args.out) as tmp:
        work = Path(tmp).resolve()
        renders = args.renders.resolve() if args.renders else work / "renders"
        renders.mkdir(parents=True, exist_ok=True)
        for raw_mode in (False, True):
            folder = work / ("raw" if raw_mode else "jpg")
            folder.mkdir()
            for _detail, jpg, raw, _x, _y in picks:
                shutil.copy2(jpg, folder / f"{jpg.stem}.jpg")
                if raw_mode:
                    shutil.copy2(raw, folder / f"{jpg.stem}{raw.suffix}")
            print("RAW versions ..." if raw_mode else "JPG versions ...")
            run_drive(folder, raw_mode, renders, work)
            shutil.rmtree(folder)
        for log_path in work.glob("*.log"):
            shutil.copy2(log_path, args.out)
        if listed is not None:
            listed.write_text(json.dumps(picks, default=str), "utf-8")
        build_page(picks, renders, args.out, screen, args.scale)
    print(f"open {args.out / 'index.html'}")


if __name__ == "__main__":
    main()
