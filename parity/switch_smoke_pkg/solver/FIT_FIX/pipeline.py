"""Contest-format nesting prototype. Local validator, not the official checker."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree

EPS = 1e-6
GAP = 1.0
SAFE_GAP = 1.001  # Sparrow uses f32; final acceptance still uses the original 1 mm rule.
ASSET_ROOT = Path(__file__).resolve().parent.parent/"PS_WARM"


def read_instance(data):
    if not all(math.isfinite(data[k]) and data[k] > 0 for k in ("L", "W")):
        raise ValueError("positive finite sheet dimensions required")
    ids = set()
    for p in data["pieces"]:
        if p["id"] in ids or type(p["quantity"]) is not int or p["quantity"] <= 0:
            raise ValueError("unique ids and positive integer quantities required")
        ids.add(p["id"])
        if "radius" in p:
            if not math.isfinite(p["radius"]) or p["radius"] <= 0:
                raise ValueError("positive radius required")
        else:
            a = np.asarray(p["vertices"], dtype=float)
            if a.ndim != 2 or a.shape[1] != 2 or len(a) < 3 or not np.isfinite(a).all():
                raise ValueError("invalid polygon coordinates")
            poly = Polygon(a)
            if not poly.is_valid or poly.area <= 0 or not poly.exterior.is_ccw:
                raise ValueError("simple CCW polygon required")
    if not ids:
        raise ValueError("at least one piece type required")
    return data


def kit_area(data):
    return sum(p["quantity"] * (math.pi * p["radius"] ** 2 if "radius" in p
               else Polygon(p["vertices"]).area) for p in data["pieces"])


def check(data, output):
    """Complex-number rotation fit, analytic circles, exact polygon distances."""
    read_instance(data)
    errors, objects, proxies, counts = [], [], [], defaultdict(Counter)
    pieces = {p["id"]: p for p in data["pieces"]}
    try:
        placements = output["placements"]
        if not isinstance(placements, list):
            raise ValueError("placements must be a list")
        for i, q in enumerate(placements):
            sid, pid = q["set_id"], q["piece_id"]
            if type(sid) is not int or pid not in pieces:
                raise ValueError(f"invalid set_id/piece_id at {i}")
            counts[sid][pid] += 1
            p = pieces[pid]
            if "radius" in p:
                xy = np.asarray(q["center"], dtype=float)
                if xy.shape != (2,) or not np.isfinite(xy).all():
                    raise ValueError(f"invalid center at {i}")
                r = p["radius"]
                bounds = (xy[0] - r, xy[1] - r, xy[0] + r, xy[1] + r)
                obj = (Point(xy), r)
                proxy = box(*bounds)
            else:
                a, b = np.asarray(p["vertices"]), np.asarray(q["vertices"], dtype=float)
                if a.shape != b.shape or not np.isfinite(b).all():
                    raise ValueError(f"invalid vertices at {i}")
                z, w = a[:, 0] + 1j * a[:, 1], b[:, 0] + 1j * b[:, 1]
                zm, wm = z.mean(), w.mean()
                cross = np.vdot(z - zm, w - wm)
                rot = cross / abs(cross) if abs(cross) > 0 else 1 + 0j
                fitted = wm + rot * (z - zm)
                if np.max(np.abs(fitted - w)) > EPS:
                    errors.append(f"non-rigid or reflected polygon at {i}")
                poly = Polygon(np.column_stack([fitted.real, fitted.imag]))
                bounds, obj, proxy = poly.bounds, (poly, 0), poly
            if bounds[0] < -EPS or bounds[1] < -EPS or bounds[2] > data["L"] + EPS or bounds[3] > data["W"] + EPS:
                errors.append(f"outside sheet at {i}")
            objects.append(obj)
            proxies.append(proxy)
        expected = Counter({p["id"]: p["quantity"] for p in data["pieces"]})
        for sid, count in counts.items():
            if count != expected:
                errors.append(f"incomplete/extra kit {sid}")
        min_near = None
        if proxies:
            tree = STRtree(proxies)
            for i, proxy in enumerate(proxies):
                x0, y0, x1, y1 = proxy.bounds
                for j in tree.query(box(x0-GAP, y0-GAP, x1+GAP, y1+GAP)):
                    if j <= i:
                        continue
                    a, ar = objects[i]
                    b, br = objects[j]
                    distance = max(0.0, a.distance(b) - ar - br)
                    min_near = distance if min_near is None else min(min_near, distance)
                    if distance < GAP - EPS:
                        errors.append(f"gap {i}/{j}: {distance:.9f}")
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        errors.append(str(exc))
        min_near = None
    n = len(counts) if not errors else 0
    area = kit_area(data)
    return {"valid": not errors, "n": n, "WA": data["L"]*data["W"]-n*area,
            "utilization": n*area/(data["L"]*data["W"]), "errors": errors[:30],
            "placed_count": len(objects), "minimum_gap_among_nearby_pairs": min_near}


def transform(vertices, degrees, translation):
    a = np.asarray(vertices, dtype=float)
    quarter_turns = {
        0: [[1, 0], [0, 1]], 90: [[0, -1], [1, 0]],
        180: [[-1, 0], [0, -1]], 270: [[0, 1], [-1, 0]],
    }
    angle = degrees % 360
    if angle in quarter_turns:
        rot = np.array(quarter_turns[angle], dtype=float)
    else:
        t = math.radians(degrees)
        rot = np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]])
    return a @ rot.T + np.asarray(translation)


def shape_polygon(p):
    if "vertices" in p:
        return p["vertices"]
    # Circumscribed polygon, never an inscribed circle approximation.
    sides, r = 64, p["radius"] / math.cos(math.pi / 64)
    # Tangent sides at x/y=+-radius keep the circumscribed proxy's AABB exact.
    return [(r*math.cos(2*math.pi*k/sides+math.pi/sides),
             r*math.sin(2*math.pi*k/sides+math.pi/sides)) for k in range(sides)]


def relabel(data, placed):
    """Keep only complete kits, assigning logical ids independently per type."""
    grouped = defaultdict(list)
    for q in placed:
        grouped[q["piece_id"]].append(q)
    n = min(len(grouped[p["id"]]) // p["quantity"] for p in data["pieces"])
    output = []
    for p in data["pieces"]:
        for k, q in enumerate(grouped[p["id"]][:n*p["quantity"]]):
            output.append(dict(q, set_id=k//p["quantity"]+1))
    return {"placements": output}


def crop_layout(data, placed):
    """Choose a strip window by complete-kit count, rather than packed area."""
    if not placed:
        return {"placements": []}
    pieces = {p["id"]: p for p in data["pieces"]}
    limits = []
    for q in placed:
        p = pieces[q["piece_id"]]
        if "radius" in p:
            x, y = q["center"]; r = p["radius"]
            limits.append([x-r, y-r, x+r, y+r])
        else:
            a = np.asarray(q["vertices"])
            limits.append([*a.min(axis=0), *a.max(axis=0)])
    b = np.asarray(limits)
    width = data["L"]
    candidates = np.unique(np.concatenate([b[:, 0], b[:, 2]-width]))
    dy = -b[:, 1].min()
    ok_y = (b[:, 1]+dy >= -EPS) & (b[:, 3]+dy <= data["W"]+EPS)
    masks = [np.array([q["piece_id"] == p["id"] for q in placed]) for p in data["pieces"]]
    best_key, best_start, best_mask = (-1, -1), 0, np.zeros(len(placed), dtype=bool)
    for sx in candidates:
        mask = (b[:, 0] >= sx-EPS) & (b[:, 2] <= sx+width+EPS) & ok_y
        kits = min(int(np.count_nonzero(mask&m))//p["quantity"] for m, p in zip(masks, data["pieces"]))
        key = kits, int(mask.sum())
        if key > best_key:
            best_key, best_start, best_mask = key, sx, mask
    kept = []
    for q, keep in zip(placed, best_mask):
        if keep:
            key = "vertices" if "vertices" in q else "center"
            kept.append(dict(q, **{key: (np.asarray(q[key])+[-best_start, dy]).tolist()}))
    return relabel(data, kept)


def shelf_pack(data, n, mode):
    rectangles = []
    for p in data["pieces"]:
        if "radius" in p:
            r = p["radius"]
            a = np.array([[-r, -r], [r, -r], [r, r], [-r, r]], dtype=float)
        else:
            a = np.asarray(p["vertices"])
        options = []
        for angle in ((0,) if "radius" in p else (0, 90)):
            v = transform(a, angle, (0, 0))
            low, high = v.min(axis=0), v.max(axis=0)
            w, h = high-low
            if w <= data["L"] and h <= data["W"]:
                options.append((h if mode == 0 else w, w, h, angle, low))
        if not options:
            return None
        _, w, h, angle, low = min(options, key=lambda o: o[0])
        for _ in range(n*p["quantity"]):
            rectangles.append((w, h, angle, low, p))
    rectangles.sort(key=lambda r: (-r[1], -r[0]))
    shelves, placed = [], []
    for w, h, angle, low, p in rectangles:
        choices = [(data["L"]-s[1]-w, k) for k, s in enumerate(shelves)
                   if h <= s[2]+1e-9 and s[1]+w <= data["L"]]
        if choices:
            _, k = min(choices)
        else:
            y = shelves[-1][0]+shelves[-1][2]+GAP if shelves else 0
            if y+h > data["W"]:
                return None
            k = len(shelves)
            shelves.append([y, 0.0, h])
        y, x, _ = shelves[k]
        translation = np.array([x, y])-low
        q = {"piece_id": p["id"]}
        if "radius" in p:
            q["center"] = translation.tolist()
        else:
            q["vertices"] = transform(p["vertices"], angle, translation).tolist()
        placed.append(q)
        shelves[k][1] += w+GAP
    return relabel(data, placed)


def baseline(data):
    read_instance(data)
    ub = math.floor(data["L"]*data["W"]/kit_area(data))
    best, best_n = {"placements": []}, 0
    # A failed greedy placement is not an infeasibility certificate.
    for mode in (0, 1):
        lo, hi = best_n+1, ub
        while lo <= hi:
            n = (lo+hi)//2
            out = shelf_pack(data, n, mode)
            if out is None:
                hi = n-1
            else:
                result = check(data, out)
                if result["valid"]:
                    best, best_n, lo = out, n, n+1
                else:
                    hi = n-1
    return best, {"n": best_n, "area_upper_bound": ub}


def sparrow_worker(data, n, seconds, seed, workers, output):
    import spyrrow
    items = [spyrrow.Item(p["id"], [tuple(v) for v in shape_polygon(p)], n*p["quantity"],
                         [0.0] if "radius" in p else None)
             for p in data["pieces"]]
    instance = spyrrow.StripPackingInstance("it-hackathon", data["W"], items)
    config = spyrrow.StripPackingConfig(total_computation_time=seconds, seed=seed,
        num_workers=workers, min_items_separation=SAFE_GAP, early_termination=False,
        poly_simpl_tolerance=None if any("radius" in p for p in data["pieces"]) else 0.001)
    start = time.perf_counter()
    try:
        solution = instance.solve(config)
    except RuntimeError as exc:
        # The native sampler can reject a zero-slack placement. Preserve an
        # independently checked constructive layout; do not enlarge the sheet.
        fallback, meta = baseline(data)
        if meta["n"] < n:
            raise
        fallback = {"placements": [q for q in fallback["placements"] if q["set_id"] <= n]}
        payload = {"output": fallback, "target_n": n,
                   "worker_seconds": time.perf_counter()-start,
                   "spyrrow_version": spyrrow.__version__,
                   "origin": "baseline_on_engine_rejection", "engine_error": str(exc)}
        Path(output).write_text(json.dumps(payload, allow_nan=False), encoding="utf8")
        return
    pieces = {p["id"]: p for p in data["pieces"]}
    placed = []
    for pi in solution.placed_items:
        if getattr(pi, "reflected", False):
            raise ValueError("reflected placement prohibited")
        p = pieces[pi.id]
        q = {"piece_id": pi.id}
        if "radius" in p:
            q["center"] = list(pi.translation)
        else:
            q["vertices"] = transform(p["vertices"], pi.rotation, pi.translation).tolist()
        placed.append(q)
    payload = {"output": crop_layout(data, placed), "strip_width": solution.width,
               "worker_seconds": time.perf_counter()-start, "target_n": n,
               "spyrrow_version": spyrrow.__version__, "origin": "sparrow"}
    Path(output).write_text(json.dumps(payload, allow_nan=False), encoding="utf8")


def packing_solver(data, n, seconds, seed, folder):
    exe = ASSET_ROOT/"external/packingsolver/packingsolver-windows-x64/packingsolver_irregular.exe"
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    instance = {"objective": "open-dimension-x", "parameters": {
        "item_item_minimum_spacing": GAP, "item_bin_minimum_spacing": 0},
        "bin_types": [{"type": "rectangle", "width": data["L"], "height": data["W"],
                       "copies": 1}], "item_types": []}
    for p in data["pieces"]:
        item = {"copies": n*p["quantity"], "allowed_rotations": [{"start": 0, "end": 360, "mirror": False}]}
        if "radius" in p:
            item.update(type="circle", radius=p["radius"])
        else:
            item.update(type="polygon", vertices=[{"x": x, "y": y} for x, y in p["vertices"]])
        instance["item_types"].append(item)
    inp, certificate = folder/"instance.json", folder/"certificate.json"
    inp.write_text(json.dumps(instance), encoding="utf8")
    start = time.perf_counter()
    process = subprocess.run([str(exe), "--input", str(inp), "--certificate", str(certificate),
        "--time-limit", str(seconds), "--seed", str(seed), "--verbosity-level", "0"],
        capture_output=True, text=True, timeout=seconds+2)
    (folder/"solver.log").write_text(process.stdout+process.stderr, encoding="utf8")
    if process.returncode != 0 or not certificate.exists():
        raise RuntimeError(f"PackingSolver failed {process.returncode}: {process.stderr[:300]}")
    cert = json.loads(certificate.read_text(encoding="utf8"))
    if cert is None:
        return {"output": {"placements": []}, "target_n": n,
                "worker_seconds": time.perf_counter()-start, "status": "no_feasible_certificate"}
    if not isinstance(cert, dict) or not isinstance(cert.get("bins", []), list):
        raise ValueError("invalid PackingSolver certificate schema")
    placed = []
    for bin_ in cert.get("bins", []):
        for pi in bin_.get("items", []):
            if pi.get("mirror", False):
                raise ValueError("reflected placement prohibited")
            p = data["pieces"][pi["id"]]
            q = {"piece_id": p["id"]}
            if "radius" in p:
                q["center"] = [pi["x"], pi["y"]]
            else:
                q["vertices"] = transform(p["vertices"], pi["angle"], [pi["x"], pi["y"]]).tolist()
            placed.append(q)
    return {"output": crop_layout(data, placed), "target_n": n,
            "worker_seconds": time.perf_counter()-start}


def solve(data, budget=110, backend="sparrow", seed=42, workers=3, workdir=None):
    start = time.perf_counter()
    best, base = baseline(data)
    best_result = check(data, best)
    trace = []
    folder = Path(workdir) if workdir else Path("artifacts") / f"run_{time.time_ns()}"
    folder.mkdir(parents=True, exist_ok=True)
    if backend in ("sparrow", "portfolio", "packingsolver"):
        inp = folder/"input.json"
        inp.write_text(json.dumps(data), encoding="utf8")
        upper = min(base["area_upper_bound"], max(best_result["n"]+1,
                    math.floor(0.82*data["L"]*data["W"]/kit_area(data))))
        target = max(best_result["n"]+1, upper)
        for attempt in range(4):
            remaining = budget-(time.perf_counter()-start)-8
            if remaining < 3 or best_result["n"] >= base["area_upper_bound"]:
                break
            seconds = max(1, min(24, int((remaining-1)/(4-attempt))))
            destination = folder/f"attempt_{attempt}.json"
            cmd = [sys.executable, str(Path(__file__).resolve()), "worker", "--input", str(inp),
                "--output", str(destination), "--target", str(target), "--budget", str(seconds),
                "--seed", str(seed+attempt), "--workers", str(workers)]
            event = {"attempt": attempt, "target_n": target, "seconds": seconds, "seed": seed+attempt}
            engine = "packingsolver" if backend == "packingsolver" or (backend == "portfolio" and attempt == 0) else "sparrow"
            event["engine"] = engine
            try:
                if engine == "packingsolver":
                    payload = packing_solver(data, target, seconds, seed+attempt, folder/f"ps_{attempt}")
                else:
                    process = subprocess.run(cmd, capture_output=True, text=True, timeout=min(remaining, seconds+3))
                    (folder/f"attempt_{attempt}.log").write_text(process.stdout+process.stderr, encoding="utf8")
                    if process.returncode != 0 or not destination.exists():
                        raise RuntimeError(f"worker returncode={process.returncode}")
                    payload = json.loads(destination.read_text(encoding="utf8"))
                if payload:
                    result = check(data, payload["output"])
                    event.update({k: v for k, v in payload.items() if k != "output"})
                    event["validation"] = result
                    if result["valid"] and result["n"] > best_result["n"]:
                        best, best_result = payload["output"], result
                    if result["valid"] and result["n"] == target:
                        target = min(base["area_upper_bound"], target+1)
                    else:
                        target = max(best_result["n"]+1, target-1)
            except subprocess.TimeoutExpired:
                event["error"] = "worker timeout; incumbent retained"
                target = max(best_result["n"]+1, target-1)
            except (RuntimeError, OSError, ValueError) as exc:
                event["error"] = str(exc)
                target = max(best_result["n"]+1, target-1)
            trace.append(event)
    elif backend != "baseline":
        raise ValueError("unknown backend")
    # JSON roundtrip included in final validation.
    best = json.loads(json.dumps(best, allow_nan=False))
    result = check(data, best)
    if not result["valid"]:
        best = {"placements": []}
        result = check(data, best)
    meta = dict(result, baseline_n=base["n"], area_upper_bound=base["area_upper_bound"],
                seed=seed, workers=workers, backend=backend, attempts=trace,
                budget_seconds=budget, elapsed_seconds=time.perf_counter()-start)
    return best, meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["solve", "check", "worker"])
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--backend", choices=["baseline", "sparrow", "portfolio", "packingsolver"], default="portfolio")
    parser.add_argument("--budget", type=float, default=110)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--target", type=int, default=1)
    args = parser.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf8"))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.command == "worker":
        sparrow_worker(data, args.target, int(args.budget), args.seed, args.workers, out)
    elif args.command == "check":
        print(json.dumps(check(data, json.loads(out.read_text(encoding="utf8"))), indent=2))
    else:
        result, meta = solve(data, args.budget, args.backend, args.seed, args.workers, out.parent/(out.stem+"_work"))
        out.write_text(json.dumps(result, allow_nan=False, separators=(",", ":")), encoding="utf8")
        out.with_suffix(".metrics.json").write_text(json.dumps(meta, indent=2, allow_nan=False), encoding="utf8")
        print(json.dumps({k: v for k, v in meta.items() if k != "attempts"}, indent=2))


if __name__ == "__main__":
    main()
