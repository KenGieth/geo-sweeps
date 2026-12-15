"""Validate contest input files against the official statement (đề 02/12/2026).

Uses the same parse rules as checker.py (integer L/W, 1..30 types, <=40 pieces per kit,
3..256 CCW simple vertices, integer radius >= 1, unique ids) and adds cheap sanity checks:
every piece fits the sheet in some rotation, kit area <= sheet area, exact duplicates.
It does NOT prove that a whole kit fits with the 1 mm gap; generators must ship that proof.

python checker/validate_inputs.py <folder or files...> [--csv report.csv]
"""
import argparse
import collections
import csv
import glob
import hashlib
import json
import math
import os
import sys

from shapely import affinity
from shapely.geometry import Polygon

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checker as C  # noqa: E402

ALLOWED_KEYS = {"L", "W", "pieces"}
OFFICIAL_L, OFFICIAL_W = 6000, 1500


def piece_fits(piece, L, W):
    if "radius" in piece:
        return 2 * piece["radius"] <= min(L, W)
    poly = Polygon(piece["vertices"])
    for a in range(0, 180, 1):
        x0, y0, x1, y1 = affinity.rotate(poly, a, origin="centroid").bounds
        if x1 - x0 <= L and y1 - y0 <= W:
            return True
    return False


def max_decimals(piece):
    best = 0
    for x, y in piece.get("vertices", []):
        for v in (x, y):
            s = repr(float(v))
            if "e" in s or "E" in s:
                return 99
            best = max(best, len(s.split(".")[1].rstrip("0")) if "." in s else 0)
    return best


def check_file(path):
    errors, warnings = [], []
    text = open(path, encoding="utf-8-sig").read()
    try:
        data = C.load_json_text(text)
        inst = C.parse_instance(data)
    except Exception as exc:  # parse errors are the statement violations we care about
        return None, [f"parse: {exc}"], warnings
    extra = set(data) - ALLOWED_KEYS
    if extra:
        errors.append(f"extra top-level keys {sorted(extra)}")
    if (data["L"], data["W"]) != (OFFICIAL_L, OFFICIAL_W):
        warnings.append(f"L,W = {data['L']},{data['W']} (đề ghi L=6000, W=1500)")
    for p in data["pieces"]:
        if set(p) - {"id", "quantity", "vertices", "radius"}:
            errors.append(f"piece {p['id']}: extra keys {sorted(set(p) - {'id','quantity','vertices','radius'})}")
        if max_decimals(p) > 6:
            errors.append(f"piece {p['id']}: more than 6 decimals")
        if not piece_fits(p, data["L"], data["W"]):
            errors.append(f"piece {p['id']}: cannot fit the sheet in any rotation")
    if inst.kit_area > data["L"] * data["W"]:
        errors.append("kit area larger than sheet")
    feats = {
        "types": len(data["pieces"]),
        "pieces": sum(p["quantity"] for p in data["pieces"]),
        "max_vertices": max((len(p.get("vertices", [])) for p in data["pieces"]), default=0),
        "circles": sum(1 for p in data["pieces"] if "radius" in p),
        "U": math.floor(data["L"] * data["W"] / inst.kit_area),
        "sha1": hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest(),
    }
    return feats, errors, warnings


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--csv")
    args = ap.parse_args()
    files = []
    for p in args.paths:
        files += sorted(glob.glob(os.path.join(p, "*.json"))) if os.path.isdir(p) else [p]
    files = [f for f in files if os.path.basename(f) != "manifest.json"]
    rows, reasons, hashes = [], collections.Counter(), collections.Counter()
    for f in files:
        feats, errors, warnings = check_file(f)
        if feats:
            hashes[feats["sha1"]] += 1
        for e in errors:
            reasons[e.split(":", 1)[1].strip() if e.startswith("piece") else e] += 1
        rows.append({"file": os.path.basename(f), "valid": not errors, "errors": " | ".join(errors),
                     "warnings": " | ".join(warnings), **(feats or {})})
    dups = sum(c - 1 for c in hashes.values() if c > 1)
    valid = sum(r["valid"] for r in rows)
    print(f"files {len(rows)}  valid {valid}  invalid {len(rows) - valid}  exact duplicates {dups}")
    for k, v in reasons.most_common():
        print(f"  {v:5d}  {k}")
    bad = [r for r in rows if not r["valid"]][:10]
    for r in bad:
        print(f"  e.g. {r['file']}: {r['errors'][:120]}")
    good = [r for r in rows if r["valid"]]
    if good:
        for key in ("types", "pieces", "max_vertices", "circles", "U"):
            vals = sorted(r[key] for r in good)
            print(f"  {key:12s} min {vals[0]}  median {vals[len(vals)//2]}  max {vals[-1]}")
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=sorted({k for r in rows for k in r}))
            w.writeheader()
            w.writerows(rows)
    sys.exit(0 if valid == len(rows) and dups == 0 else 1)


if __name__ == "__main__":
    main()
