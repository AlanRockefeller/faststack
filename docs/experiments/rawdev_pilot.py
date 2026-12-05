#!/usr/bin/env python3
"""Disposable OM-1 pilot. Review JPEGs are normalized, anonymous copies."""
import argparse
import csv
import hashlib
import io
import itertools
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageCms, ImageOps, ImageStat

STOCK = "stock"
ORIGINAL = "camera-original"
W = ("w-legacy", "w-iso")
DCP = {"muted-matched": ("Muted", True), "portrait-matched": ("Portrait", True),
       "natural-matched": ("Natural", True), "vivid-matched": ("Vivid", True),
       "muted-native": ("Muted", False)}
DEFAULT = "muted-matched,portrait-matched,natural-matched,vivid-matched,muted-native"
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
RESAMPLE = Image.Resampling.LANCZOS


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def json_save(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def load_manifest(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"raw", "jpeg", "lighting", "session", "split", "problem"} <= set(reader.fieldnames or []):
            raise ValueError("Required: raw,jpeg,lighting,session,split,problem")
        rows = list(reader)
    sessions, seen = {}, set()
    for row in rows:
        for key in ("raw", "jpeg"):
            row[key] = str((path.parent / row[key]).resolve())
            if not Path(row[key]).is_file():
                raise ValueError("Missing source: " + row[key])
        if row["raw"] in seen:
            raise ValueError("Duplicate RAW: " + row["raw"])
        seen.add(row["raw"])
        if row["split"] not in ("discovery", "holdout") or not row["session"].strip():
            raise ValueError("Invalid split/session")
        if sessions.setdefault(row["session"], row["split"]) != row["split"]:
            raise ValueError("Session crosses split: " + row["session"])
        row["problem"] = row["problem"].strip().lower()
    return rows


def is_problem(row):
    return row["problem"] not in ("", "no", "none", "false", "0")


def meta(raw):
    data = json.loads(subprocess.check_output(
        ["exiftool", "-j", "-Make", "-Model", "-ISO", "-PictureMode", "-Flash", raw], text=True))[0]
    if data.get("Make") != "OM Digital Solutions" or data.get("Model") != "OM-1":
        raise ValueError("Not OM-1: " + raw)
    if not 0 < int(data.get("ISO", 0)) < 800:
        raise ValueError("Pilot requires known ISO below 800: " + raw)
    return data


def overlay(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def render(args, row, name, out, private, *, tiff=False):
    """Use the same W auto-WB and near-white trigger as the existing controller."""
    base = args.profiles / "Auto-Matched Curve - ISO Low.pp3"
    layers = ["-p", str(base.resolve())]
    if name in DCP:
        style, matched = DCP[name]
        dcp = args.dcp_dir / ("OM Digital Solutions OM-1 Camera " + style + ".dcp")
        if not dcp.is_file():
            raise ValueError("Missing DCP: " + str(dcp))
        pp = overlay(private / (name + ".pp3"),
                     "[Exposure]\nHistogramMatching=" + str(matched).lower() +
                     "\n[Color Management]\nInputProfile=file:" + str(dcp.resolve()) +
                     "\nToneCurve=" + str(not matched).lower() +
                     "\nApplyLookTable=true\nApplyBaselineExposureOffset=true\nApplyHueSatMap=true\nDCPIlluminant=0\n")
        layers += ["-p", str(pp)]
    elif name == "conservative":
        pp = overlay(private / "conservative.pp3",
                     "[Exposure]\nHistogramMatching=false\nCompensation=-0.35\nCurve=0;\nCurve2=0;\n"
                     "[Color Management]\nToneCurve=false\n")
        layers += ["-p", str(pp)]
    elif name in W:
        layers = ["-d"] if name == "w-legacy" else layers
        pp = overlay(private / "awb.pp3", "[White Balance]\nEnabled=true\nSetting=" + args.awb_method + "\n")
        layers += ["-p", str(pp)]
    elif name != STOCK:
        raise ValueError("Unknown recipe: " + name)

    def run(target, extra, suffix):
        format_args = ["-t", "-b16"] if tiff else ["-j100", "-js3"]
        cmd = [args.rt, *layers, *extra, *format_args, "-O", str(target), "-c", row["raw"]]
        with (private / (out.stem + suffix + ".log")).open("w", encoding="utf-8") as log:
            log.write(json.dumps(cmd) + "\n")
            log.flush()
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
        with Image.open(target) as im:
            if tiff and (im.format != "TIFF" or tuple(im.tag_v2.get(258, ())) != (16, 16, 16)):
                raise ValueError("Expected 16-bit RGB TIFF")
            if not tiff and im.format != "JPEG":
                raise ValueError("Expected JPEG")
            im.verify()

    run(out, [], "")
    if name in W and not tiff:
        def near_white(path):
            with Image.open(path) as im:
                im.draft("RGB", (512, 512))
                rgb = im.convert("RGB")
                return sum(max(pixel) >= 250 for pixel in rgb.getdata()) / (rgb.width * rgb.height)
        fraction = near_white(out)
        if fraction >= .005:
            strength = 400 if fraction >= .05 else 250
            pp = overlay(private / "awb-highlights.pp3",
                         f"[Exposure]\nHighlightCompr={strength}\nHighlightComprThreshold=0\n")
            second = out.with_name(out.stem + "-second.jpg")
            try:
                run(second, ["-p", str(pp)], "-second")
                # Compare the same acceptance rule for both W bases; isolate base profile.
                if near_white(second) < fraction:
                    second.replace(out)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                print("Optional W second pass failed; retained first:", exc)
            finally:
                second.unlink(missing_ok=True)


def normalized_images(paths):
    """Common centered frame, orientation, color space, dimensions and JPEG encoding.

    Assumes verified uncropped camera references and small centered RAW margins.
    Reject a large framing discrepancy; manually check framing on preflight.
    """
    images = []
    for path in paths:
        with Image.open(path) as im:
            icc = im.info.get("icc_profile")
            rgb = ImageOps.exif_transpose(im).convert("RGB")
            if icc:
                rgb = ImageCms.profileToProfile(rgb, ImageCms.ImageCmsProfile(io.BytesIO(icc)), SRGB,
                                                 outputMode="RGB")
            # Unprofiled JPEGs are assumed sRGB; source selection requires this.
            images.append(rgb)
    w, h = min(i.width for i in images), min(i.height for i in images)
    if max(i.width for i in images) > w * 1.05 or max(i.height for i in images) > h * 1.05:
        raise ValueError("Frames differ by >5%; use uncropped full-size references")
    return [i.crop(((i.width-w)//2, (i.height-h)//2,
                    (i.width-w)//2+w, (i.height-h)//2+h)) for i in images]


def near_duplicates(images, names):
    thumbs = [i.resize((256, 192), RESAMPLE) for i in images]
    matches = []
    for a, b in itertools.combinations(range(len(names)), 2):
        rms = max(ImageStat.Stat(ImageChops.difference(thumbs[a], thumbs[b])).rms)
        if rms <= 0.75:  # heuristic in 8-bit sRGB; not proof of a missing DCP
            matches.append((names[a], names[b], round(rms, 3)))
    return matches


def write_ratings(path, groups):
    fields = ["group", "ranking", "unacceptable", "notes"]
    existing = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            existing = {r["group"]: r for r in csv.DictReader(f)}
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for g in groups:
            writer.writerow(existing.get(g["group"], {"group": g["group"]}))
    tmp.replace(path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--stage", choices=("preflight", "discovery", "holdout", "editing"), default="discovery")
    p.add_argument("--rt", default="rawtherapee-cli")
    p.add_argument("--profiles", type=Path, default=Path("/usr/share/rawtherapee/profiles"))
    p.add_argument("--dcp-dir", type=Path, default=Path("/mnt/c/ProgramData/Adobe/CameraRaw/CameraProfiles/Camera/OM Digital Solutions OM-1"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--recipes", default=DEFAULT)
    p.add_argument("--chosen", help="Frozen discovery winner for holdout / TIFF test")
    p.add_argument("--runner-up", help="Second DCP recipe for TIFF test")
    p.add_argument("--awb-method", default="Auto", choices=("Auto", "autold", "autitcgreen"))
    p.add_argument("--allow-near-identical", action="store_true", help="Only after inspecting preflight; records override")
    args = p.parse_args()
    rows = load_manifest(args.manifest.resolve())
    choices = args.recipes.split(",")
    if not choices or len(set(choices)) != len(choices) or any(x not in DCP for x in choices):
        p.error("--recipes must be distinct comma-separated DCP recipe IDs")
    if args.stage in ("holdout", "editing") and args.chosen not in [STOCK, *choices]:
        p.error("Choose a stock or discovery DCP recipe with --chosen")
    if args.stage == "editing" and (args.runner_up not in [STOCK, *choices] or args.runner_up == args.chosen):
        p.error("Select a distinct --runner-up")
    if not shutil.which(args.rt) or not shutil.which("exiftool"):
        p.error("RawTherapee CLI and ExifTool required")
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    stage = root / args.stage
    private = stage / "private"
    review = stage / "review"
    private.mkdir(parents=True, exist_ok=True)
    review.mkdir(parents=True, exist_ok=True)
    if args.stage == "holdout":
        frozen = root / "discovery" / "private" / "tally.json"
        if not frozen.exists():
            p.error("Run rawdev_tally.py on discovery before holdout")
        decision = json.loads(frozen.read_text())
        if decision["chosen"] != args.chosen:
            p.error("--chosen differs from frozen discovery decision")
        if decision["ratings_sha256"] != digest(root / "discovery" / "ratings.csv"):
            p.error("Discovery ratings changed after tally was frozen")
        if decision["manifest_sha256"] != digest(args.manifest):
            p.error("Manifest differs from discovery")
        if decision["recipes"] != choices:
            p.error("Recipe set differs from discovery")
    subset = [r for r in rows if r["split"] == ("holdout" if args.stage == "holdout" else "discovery")]
    if args.stage == "preflight":
        subset = subset[:1]
    if args.stage == "editing":
        subset = [r for r in rows if is_problem(r)]
        if len(subset) != 5:
            p.error("Use a separate manifest of exactly five highlight/shadow problem photos for editing")
    if not subset:
        p.error("No photos for stage")
    for row in subset:
        row["metadata"] = meta(row["raw"])
    rng = random.Random(args.seed)
    rng.shuffle(subset)
    groups = []
    for index, row in enumerate(subset, 1):
        if args.stage == "editing":
            kinds = [("tiff", [args.chosen, args.runner_up, "conservative"])]
        elif args.stage == "holdout":
            kinds = [("base", list(dict.fromkeys([STOCK, args.chosen, ORIGINAL])))]
        else:
            kinds = [("base", [STOCK, *choices, ORIGINAL])]
        if is_problem(row) and args.stage != "editing":
            kinds.append(("wb", [ORIGINAL, *W]))
        for kind, names in kinds:
            rng.shuffle(names)
            groups.append({"group": f"{index:03d}-{kind}", "row": row, "kind": kind,
                           "names": names, "repeat_of": None})
    if args.stage == "discovery":
        base_groups = [g for g in groups if g["kind"] == "base"]
        for index, g in enumerate(rng.sample(base_groups, min(3, len(base_groups))), 1):
            groups.append({**g, "group": f"R{index:03d}-base",
                           "names": list(reversed(g["names"])), "repeat_of": g["group"]})
        rng.shuffle(groups)
        # Filenames must not disclose which groups are repeats.
        rename = {g["group"]: f"{i:03d}" for i, g in enumerate(groups, 1)}
        groups = [{**g, "group": rename[g["group"]],
                   "repeat_of": rename.get(g["repeat_of"])} for g in groups]
    base = args.profiles / "Auto-Matched Curve - ISO Low.pp3"
    dependencies = [base]
    for name in choices:
        dependencies.append(args.dcp_dir / ("OM Digital Solutions OM-1 Camera " + DCP[name][0] + ".dcp"))
    config = {"stage": args.stage, "manifest_sha256": digest(args.manifest), "recipes": choices,
              "chosen": args.chosen, "runner_up": args.runner_up, "seed": args.seed,
              "awb_method": args.awb_method, "dependencies": {str(x.resolve()): digest(x) for x in dependencies},
              "sources": {r[k]: [Path(r[k]).stat().st_size, Path(r[k]).stat().st_mtime_ns]
                          for r in subset for k in ("raw", "jpeg")},
              "groups": groups}
    plan = private / "plan.json"
    if plan.exists() and json.loads(plan.read_text()) != config:
        p.error("Existing stage has a different plan; choose a new output directory")
    json_save(plan, config)
    write_ratings(stage / "ratings.csv", groups)
    failures = []
    for g in groups:
        group = g["group"]
        names = g["names"]
        suffix = ".tif" if g["kind"] == "tiff" else ".jpg"
        targets = [review / (group + "-" + letter + suffix) for letter in "ABCDEFGHIJK"[:len(names)]]
        complete = private / (group + ".complete.json")
        if complete.exists():
            saved = json.loads(complete.read_text())
            if all(t.is_file() and saved.get("hashes", {}).get(t.name) == digest(t) for t in targets):
                continue
        try:
            with tempfile.TemporaryDirectory(dir=private) as tmp:
                tmp = Path(tmp)
                source_paths = []
                for name in names:
                    candidate = tmp / (name + suffix)
                    if name == ORIGINAL:
                        candidate = Path(g["row"]["jpeg"])
                    else:
                        render(args, g["row"], name, candidate, private, tiff=suffix == ".tif")
                    source_paths.append(candidate)
                if suffix == ".jpg":
                    images = normalized_images(source_paths)
                    pairs = near_duplicates(images, names)
                    if pairs and not args.allow_near_identical:
                        raise ValueError("Near-identical candidates: " + str(pairs) +
                                         "; inspect logs/profile loading and collapse redundant recipes, or explicitly allow")
                    for image, target in zip(images, targets):
                        staged = tmp / target.name
                        # Fresh image removes EXIF, thumbnails and incidental metadata.
                        clean = Image.new("RGB", image.size)
                        clean.paste(image)
                        clean.save(staged, quality=95, subsampling=0, icc_profile=SRGB.tobytes())
                        staged.replace(target)
                else:
                    pairs = []
                    for source, target in zip(source_paths, targets):
                        source.replace(target)
                json_save(complete, {"hashes": {t.name: digest(t) for t in targets},
                                     "near_duplicates": pairs,
                                     "allow_near_identical": args.allow_near_identical})
                print(group, "complete", flush=True)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failures.append({"group": group, "error": str(exc)})
            print(group, "FAILED:", exc, flush=True)
    json_save(private / "failures.json", failures)
    print("Review:", review, "Ratings:", stage / "ratings.csv")
    print("Keep private/ hidden until ratings are recorded. Rerun identical command to resume.")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
