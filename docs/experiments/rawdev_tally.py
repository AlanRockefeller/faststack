#!/usr/bin/env python3
"""Prespecified scoring for the disposable pilot; no model fitting."""
import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path


def parse(ranking, letters):
    parts = [x.split("=") for x in ranking.upper().replace(" ", "").split(">")]
    flat = [x for part in parts for x in part]
    if sorted(flat) != sorted(letters):
        raise ValueError(f"Ranking must contain each of {letters} exactly once")
    return {letter: rank for rank, part in enumerate(parts) for letter in part}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", type=Path, help="discovery or holdout stage directory")
    p.add_argument("--choose", help="Freeze chosen discovery P recipe after reviewing tally")
    args = p.parse_args()
    root = args.stage
    plan = json.loads((root / "private/plan.json").read_text())
    if plan["stage"] not in ("discovery", "holdout"):
        p.error("Tally supports discovery and holdout JPEG stages only")
    with (root / "ratings.csv").open(newline="", encoding="utf-8") as f:
        ratings = {row["group"]: row for row in csv.DictReader(f)}
    counts = defaultdict(lambda: [0, 0, 0, 0])
    parsed = {}
    for group in plan["groups"]:
        gid = group["group"]
        if not (root / "private" / (gid + ".complete.json")).exists():
            p.error("Incomplete group: " + gid)
        letters = "ABCDEFGHIJK"[:len(group["names"])]
        row = ratings.get(gid, {})
        try:
            ranks = parse(row.get("ranking", ""), letters)
            unacceptable = set(re.findall(r"[A-Z]", row.get("unacceptable", "").upper()))
            if not unacceptable <= set(letters):
                raise ValueError("Invalid unacceptable letters")
        except ValueError as exc:
            p.error(gid + ": " + str(exc))
        decoded = {name: (ranks[letter], letter in unacceptable)
                   for letter, name in zip(letters, group["names"])}
        parsed[gid] = decoded
        if group["repeat_of"]:
            continue
        problem = group["row"]["problem"] not in ("", "none", "no", "0", "false")
        strata = ["all", "problem" if problem else "ordinary",
                  "lighting:" + group["row"]["lighting"],
                  "mode:" + str(group["row"]["metadata"].get("PictureMode", "unknown"))]
        for recipe, (rank, bad) in decoded.items():
            for reference in ("stock", "camera-original", "w-legacy"):
                if reference == recipe or reference not in decoded:
                    continue
                ref_rank, ref_bad = decoded[reference]
                # Rankings are primary. Unacceptable is reported separately.
                index = 0 if rank < ref_rank else 1 if rank == ref_rank else 2
                for stratum in strata:
                    bucket = counts[(group["kind"], stratum, recipe, reference)]
                    bucket[index] += 1
                    bucket[3] += int(bad)
    print("kind | stratum | recipe | reference | wins/ties/losses | unacceptable")
    for key, val in sorted(counts.items()):
        print(" | ".join(key), "|", "/".join(map(str, val[:3])), "|", val[3])
    agree = total = 0
    for g in plan["groups"]:
        if not g["repeat_of"]:
            continue
        a, b = parsed[g["group"]], parsed[g["repeat_of"]]
        for x in a:
            for y in a:
                if x >= y:
                    continue
                sign = lambda v: (v > 0) - (v < 0)
                agree += sign(a[x][0] - a[y][0]) == sign(b[x][0] - b[y][0])
                total += 1
    if total:
        print(f"Repeated comparisons: {agree}/{total} pairwise agreements (descriptive)")
    if args.choose:
        if plan["stage"] != "discovery" or args.choose not in ["stock", *plan["recipes"]]:
            p.error("Choose a discovery P recipe only")
        target = root / "private/tally.json"
        record = {"chosen": args.choose, "recipes": plan["recipes"],
                  "manifest_sha256": plan["manifest_sha256"],
                  "ratings_sha256": hashlib.sha256((root / "ratings.csv").read_bytes()).hexdigest(),
                  "counts": [{"kind": k[0], "stratum": k[1], "recipe": k[2], "reference": k[3],
                              "wins": v[0], "ties": v[1], "losses": v[2], "unacceptable": v[3]}
                             for k, v in sorted(counts.items())]}
        if target.exists() and json.loads(target.read_text()) != record:
            p.error("Discovery choice is already frozen; use a new experiment for changes")
        target.write_text(json.dumps(record, indent=2), encoding="utf-8")
        print("Frozen:", args.choose)


if __name__ == "__main__":
    main()
