#!/usr/bin/env python3
"""Disposable RAW recipe comparison. No FastStack integration or source writes."""
import argparse
import csv
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("output", type=Path, help="New directory; must not exist")
    p.add_argument("--rt", default="rawtherapee-cli")
    p.add_argument("--profiles", type=Path, default=Path("/usr/share/rawtherapee/profiles"))
    p.add_argument("--dcp-dir", type=Path, default=Path("/mnt/c/ProgramData/Adobe/CameraRaw/CameraProfiles/Camera/OM Digital Solutions OM-1"))
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--limit", type=int, help="Smoke test with first N manifest rows")
    args = p.parse_args()
    if args.limit is not None and args.limit < 1:
        p.error("--limit must be positive")
    if not shutil.which(args.rt) or not shutil.which("exiftool"):
        p.error("RawTherapee CLI and ExifTool must be installed")
    manifest = args.manifest.resolve()
    with manifest.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"raw", "jpeg", "lighting", "session", "split"}
        if not required.issubset(reader.fieldnames or []):
            p.error("Manifest columns: raw,jpeg,lighting,session,split")
        rows = list(reader)
    if not rows:
        p.error("Empty manifest")
    sessions = {}
    seen = set()
    for row in rows:
        for key in ("raw", "jpeg"):
            row[key] = str((manifest.parent / row[key]).resolve())
            if not Path(row[key]).is_file():
                p.error("Missing file: " + row[key])
        if row["raw"] in seen:
            p.error("Duplicate RAW: " + row["raw"])
        seen.add(row["raw"])
        if row["split"] not in ("discovery", "holdout") or not row["session"].strip():
            p.error("Every row needs a session and discovery/holdout split")
        if sessions.setdefault(row["session"], row["split"]) != row["split"]:
            p.error("Session appears in both splits: " + row["session"])
    if args.limit:
        rows = rows[:args.limit]
    profiles = {band: args.profiles / ("Auto-Matched Curve - ISO " + band + ".pp3")
                for band in ("Low", "Medium", "High")}
    dcps = {style: (args.dcp_dir / ("OM Digital Solutions OM-1 Camera " + style + ".dcp")).resolve()
            for style in ("Muted", "Portrait", "Natural")}
    for path in [*profiles.values(), *dcps.values()]:
        if not path.is_file():
            p.error("Missing profile: " + str(path))
    # This pilot deliberately supports one camera. Do not silently use OM-1 DCPs on others.
    for row in rows:
        raw = row["raw"]
        data = json.loads(subprocess.check_output(
            ["exiftool", "-j", "-Make", "-Model", "-ISO", "-PictureMode", "-Flash", raw],
            text=True))[0]
        if data.get("Model") != "OM-1" or data.get("Make") != "OM Digital Solutions":
            p.error("Not an OM-1: " + raw)
        row["metadata"] = data
        try:
            iso = int(data.get("ISO", 0))
        except (ValueError, TypeError):
            iso = 0
        row["band"] = "High" if iso >= 3200 else "Medium" if iso >= 800 else "Low"
    rng = random.Random(args.seed)
    rng.shuffle(rows)
    rows.sort(key=lambda r: r["split"] == "holdout")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    private = out / "private"
    private.mkdir()
    review = out / "review"
    review.mkdir()
    (review / "discovery").mkdir()
    (review / "holdout").mkdir()
    variants = [("stock", None, True), ("muted-matched", "Muted", True),
                ("portrait-matched", "Portrait", True), ("natural-matched", "Natural", True),
                ("muted-native", "Muted", False), ("camera-original", None, False)]
    overlays = {}
    for name, style, matched in variants:
        if style is None:
            continue
        path = private / (name + ".pp3")
        path.write_text(
            "[Exposure]\nHistogramMatching=" + str(matched).lower() +
            "\n[Color Management]\nInputProfile=file:" + str(dcps[style]) +
            "\nToneCurve=" + str(not matched).lower() +
            "\nApplyLookTable=true\nApplyBaselineExposureOffset=true\nApplyHueSatMap=true\nDCPIlluminant=0\n",
            encoding="utf-8")
        overlays[name] = path
    mapping = []
    ratings = []
    for number, row in enumerate(rows, 1):
        group = f"{number:03d}"
        order = variants[:]
        rng.shuffle(order)
        for letter, (name, style, matched) in zip("ABCDEF", order):
            target = review / row["split"] / f"{group}-{letter}.jpg"
            mapping.append({"group": group, "letter": letter, "recipe": name, **row})
            # Keep mapping current even when a later render fails.
            (private / "key.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")
            print(f"{row['split']} {group}-{letter}", flush=True)
            with tempfile.TemporaryDirectory(dir=private) as tmp:
                staged = Path(tmp) / "render.jpg"
                if name == "camera-original":
                    shutil.copyfile(row["jpeg"], staged)
                else:
                    cmd = [args.rt, "-p", str(profiles[row["band"]].resolve())]
                    if name in overlays:
                        cmd.extend(["-p", str(overlays[name])])
                    cmd.extend(["-j100", "-js3", "-O", str(staged), "-c", row["raw"]])
                    log = private / f"{group}-{letter}.log"
                    with log.open("w", encoding="utf-8") as stream:
                        subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT,
                                       check=True, timeout=180)
                    for sidecar in Path(tmp).glob("*.pp3"):
                        shutil.copyfile(sidecar, private / f"{group}-{letter}-{sidecar.name}")
                with Image.open(staged) as im:
                    if im.format != "JPEG":
                        raise ValueError("Expected JPEG: " + str(staged))
                    im.verify()
                staged.replace(target)
        for objective in ("upload-ready", "editing-ready"):
            ratings.append({"group": group, "split": row["split"], "objective": objective,
                            "best": "", "runner_up": "", "notes": ""})
        write_csv(out / "ratings.csv", ["group", "split", "objective", "best", "runner_up", "notes"], ratings)
    print("Review discovery/ first. Keep private/key.json hidden until ratings are recorded.")
    print("Record choices in ratings.csv; use ties (e.g. A/C) or neither if appropriate.")
    print("Evaluate holdout/ only after choosing a discovery recipe.")
    print(out)


if __name__ == "__main__":
    main()
