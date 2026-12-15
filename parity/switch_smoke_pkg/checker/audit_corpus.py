"""Small-case audit oracle only; production geometry is reused from GEOS.

Scalar complex rotation and exhaustive elementary distances cross-check the
hand-designed corpus without importing checker, NumPy, Shapely or any solver.
This deliberately small oracle is not used to score the large benchmark.
"""
from collections import Counter, defaultdict
import hashlib
import itertools
import json
import math
from pathlib import Path


def point_segment(p, a, b):
    v, w = (b[0]-a[0], b[1]-a[1]), (p[0]-a[0], p[1]-a[1])
    t = max(0.0, min(1.0, (w[0]*v[0]+w[1]*v[1])/(v[0]**2+v[1]**2)))
    return math.hypot(p[0]-a[0]-t*v[0], p[1]-a[1]-t*v[1])


def cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def segment_distance(a, b, c, d):
    o1, o2, o3, o4 = cross(a, b, c), cross(a, b, d), cross(c, d, a), cross(c, d, b)
    overlap_box = min(a[0], b[0]) <= max(c[0], d[0]) and min(c[0], d[0]) <= max(a[0], b[0]) and min(a[1], b[1]) <= max(c[1], d[1]) and min(c[1], d[1]) <= max(a[1], b[1])
    if overlap_box and o1*o2 <= 0 and o3*o4 <= 0:
        return 0.0
    return min(point_segment(a, c, d), point_segment(b, c, d), point_segment(c, a, b), point_segment(d, a, b))


def edges(poly):
    return zip(poly, poly[1:]+poly[:1])


def inside(point, poly):
    x, y = point
    crossings = 0
    for a, b in edges(poly):
        if point_segment(point, a, b) < 1e-12:
            return True
        if (a[1] > y) != (b[1] > y):
            crossings += x < a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1])
    return bool(crossings % 2)


def distance(a, b):
    ashape, ar = a
    bshape, br = b
    if ar and br:
        return max(0.0, math.dist(ashape, bshape)-ar-br)
    if ar or br:
        center, radius, poly = (ashape, ar, bshape) if ar else (bshape, br, ashape)
        return 0.0 if inside(center, poly) else max(0.0, min(point_segment(center, p, q) for p, q in edges(poly))-radius)
    if inside(ashape[0], bshape) or inside(bshape[0], ashape):
        return 0.0
    return min(segment_distance(p, q, r, s) for p, q in edges(ashape) for r, s in edges(bshape))


def scalar_fit(original, submitted):
    z = [complex(x, y) for x, y in original]
    w = [complex(x, y) for x, y in submitted]
    zm, wm = sum(z)/len(z), sum(w)/len(w)
    cov = sum((a-zm).conjugate()*(b-wm) for a, b in zip(z, w))
    rotation = cov/abs(cov) if cov else 1+0j
    fitted = [wm+rotation*(a-zm) for a in z]
    return [[p.real, p.imag] for p in fitted], max(abs(a-b) for a, b in zip(fitted, w))


def oracle(data, output):
    """Given valid input, independently classify corpus outputs (including schema)."""
    if not isinstance(output, dict) or not isinstance(output.get("placements"), list):
        return False, 0
    pieces = {p["id"]: p for p in data["pieces"]}
    counts, objects = defaultdict(Counter), []
    try:
        for q in output["placements"]:
            sid, pid = q["set_id"], q["piece_id"]
            if type(sid) not in (int, float) or not math.isfinite(sid) or sid % 1 != 0 or pid not in pieces:
                return False, 0
            p = pieces[pid]
            counts[sid][pid] += 1
            if "radius" in p:
                shape, radius = q["center"], p["radius"]
                if "vertices" in q or len(shape) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in shape):
                    return False, 0
                bounds = shape[0]-radius, shape[1]-radius, shape[0]+radius, shape[1]+radius
            else:
                submitted = q["vertices"]
                if "center" in q or len(submitted) != len(p["vertices"]) or any(len(v) != 2 or any(type(k) not in (int, float) or not math.isfinite(k) for k in v) for v in submitted):
                    return False, 0
                shape, residual = scalar_fit(p["vertices"], submitted)
                if residual > 1e-6:
                    return False, 0
                radius = 0
                bounds = min(p[0] for p in shape), min(p[1] for p in shape), max(p[0] for p in shape), max(p[1] for p in shape)
            if min(bounds[:2]) < -1e-6 or bounds[2] > data["L"]+1e-6 or bounds[3] > data["W"]+1e-6:
                return False, 0
            objects.append((shape, radius))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return False, 0
    required = Counter({p["id"]: p["quantity"] for p in data["pieces"]})
    if any(c != required for c in counts.values()):
        return False, 0
    if any(distance(a, b) < 1-1e-6 for a, b in itertools.combinations(objects, 2)):
        return False, 0
    return True, len(counts)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    from checker import check, load_json_text
    root = Path(__file__).parent
    cases = json.loads((root/"corpus/cases.json").read_text(encoding="utf8"))
    results = []
    for case in cases:
        expected = case["expected"]["valid"], case["expected"]["n"]
        if "raw_output" in case:
            # Independent duplicate-key and nonstandard-number parser audit.
            def pairs(items):
                if len(items) != len(dict(items)):
                    raise ValueError("Duplicate key")
                return dict(items)
            def constant(s):
                raise ValueError(s)
            try:
                json.loads(case["raw_output"], object_pairs_hook=pairs, parse_constant=constant)
            except ValueError:
                secondary = False, 0
            else:
                secondary = True, 0
            try:
                load_json_text(case["raw_output"])
            except ValueError:
                primary = False, 0
            else:
                primary = True, 0
            code_match = True
        else:
            secondary = oracle(case["input"], case["output"])
            indexed = check(case["input"], case["output"])
            exhaustive = check(case["input"], case["output"], exhaustive=True)
            primary = indexed["valid"], indexed["n"]
            if primary != (exhaustive["valid"], exhaustive["n"]):
                raise AssertionError(f"Spatial-index disagreement: {case['id']}")
            required_code = case["expected"]["required_error"]
            code_match = required_code is None or required_code in [e["code"] for e in indexed["errors"]]
        passed = expected == primary == secondary and code_match
        results.append({"id": case["id"], "passed": passed, "expected": expected,
                        "primary": primary, "independent_scalar_oracle": secondary,
                        "analytic_basis": case["review"]["basis"]})
        case["review"]["status"] = "REVIEWED_ANALYTIC_AND_DIFFERENTIAL" if passed else "REJECTED"
    (root/"corpus/reviewed_cases.json").write_text(json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf8")
    report = {"status": "PASS" if all(r["passed"] for r in results) else "FAIL",
        "cases": len(results), "passed": sum(r["passed"] for r in results),
        "reviewer": "Local agent: analytic design + independent scalar oracle; no external human/BTC certification",
        "scope": "Known finite corpus; not a formal proof for arbitrary geometry",
        "hashes": {name: digest(root/name) for name in ["checker.py", "audit_corpus.py", "corpus/cases.json", "corpus/reviewed_cases.json"]},
        "results": results}
    (root/"artifacts/corpus_audit.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))
    if report["status"] != "PASS":
        print([r for r in results if not r["passed"]])
        raise SystemExit(1)


if __name__ == "__main__":
    main()
