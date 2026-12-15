"""Read Sparrow final solution JSON and measure Lk, block density, and geometric validity."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree

try:
    from experiments.microbench.make_instance import compute_kit_area
except ImportError:
    from make_instance import compute_kit_area  # type: ignore[no-redef]

MIN_GAP_MM = 1.0
EPSILON = 1e-6


def transform_vertices(
    vertices: Any,
    rotation_deg: float,
    translation: tuple[float, float] | list[float],
    reflected: bool = False,
) -> np.ndarray:
    """Apply jagua-rs ExtTransformation: optional x-axis reflection, CCW rotation, then translation."""
    pts = np.asarray(vertices, dtype=np.float64)
    if reflected:
        pts = pts.copy()
        pts[:, 1] = -pts[:, 1]
    rad = math.radians(float(rotation_deg))
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    tx = float(translation[0])
    ty = float(translation[1])
    x_new = pts[:, 0] * cos_a - pts[:, 1] * sin_a + tx
    y_new = pts[:, 0] * sin_a + pts[:, 1] * cos_a + ty
    return np.column_stack([x_new, y_new])


def measure_solution(
    case_data: dict[str, Any],
    solution_data: dict[str, Any],
    k: int,
    min_gap_mm: float = MIN_GAP_MM,
    eps: float = EPSILON,
) -> dict[str, Any]:
    """Measure Lk, density, and validity of a Sparrow output JSON against the original case input."""
    kit_area = compute_kit_area(case_data)
    strip_height = float(case_data["W"])
    pieces = case_data["pieces"]

    if "solution" in solution_data and isinstance(solution_data["solution"], dict):
        sol = solution_data["solution"]
    else:
        sol = solution_data

    layout = sol.get("layout") if isinstance(sol, dict) else None
    placed_items = layout.get("placed_items") if isinstance(layout, dict) else None
    if not isinstance(placed_items, list):
        return {
            "valid": False,
            "Lk": None,
            "density": None,
            "kit_area": kit_area,
            "min_pair_gap": None,
            "reason": "missing_placed_items",
        }

    counts: Counter[int] = Counter()
    objects: list[tuple[Any, float]] = []
    proxies: list[Any] = []

    min_x = math.inf
    max_x = -math.inf
    min_y = math.inf
    max_y = -math.inf
    errors: list[str] = []

    for idx, rec in enumerate(placed_items):
        if not isinstance(rec, dict) or "item_id" not in rec or "transformation" not in rec:
            errors.append(f"malformed_placement:{idx}")
            continue
        item_id = rec["item_id"]
        if not isinstance(item_id, int) or isinstance(item_id, bool) or not (0 <= item_id < len(pieces)):
            errors.append(f"bad_item_id:{item_id}")
            continue
        counts[item_id] += 1

        transf = rec["transformation"]
        if not isinstance(transf, dict):
            errors.append(f"bad_transformation:{idx}")
            continue
        reflected = bool(transf.get("reflected", False))
        if reflected:
            errors.append(f"unexpected_reflection:{idx}")
        try:
            rot_deg = float(transf["rotation"])
            tx, ty = float(transf["translation"][0]), float(transf["translation"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            errors.append(f"bad_transf_values:{idx}")
            continue
        if not (math.isfinite(rot_deg) and math.isfinite(tx) and math.isfinite(ty)):
            errors.append(f"non_finite_transf:{idx}")
            continue

        piece = pieces[item_id]
        if "radius" in piece:
            radius = float(piece["radius"])
            geom = Point(tx, ty)
            b = (tx - radius, ty - radius, tx + radius, ty + radius)
            proxy = box(*b)
        else:
            radius = 0.0
            pts = transform_vertices(piece["vertices"], rot_deg, (tx, ty), reflected=reflected)
            if not np.all(np.isfinite(pts)):
                errors.append(f"non_finite_vertices:{idx}")
                continue
            geom = Polygon(pts)
            if not geom.is_valid or geom.area <= 0.0:
                errors.append(f"invalid_polygon:{idx}")
                continue
            b = geom.bounds
            proxy = geom

        min_x = min(min_x, b[0])
        min_y = min(min_y, b[1])
        max_x = max(max_x, b[2])
        max_y = max(max_y, b[3])
        objects.append((geom, radius))
        proxies.append(proxy)

    expected = Counter({i: int(k) * int(p["quantity"]) for i, p in enumerate(pieces)})
    if counts != expected:
        errors.append(f"count_mismatch:got={dict(counts)}:expected={dict(expected)}")

    if not objects or not (math.isfinite(min_x) and math.isfinite(max_x)):
        return {
            "valid": False,
            "Lk": None,
            "density": None,
            "kit_area": kit_area,
            "min_pair_gap": None,
            "reason": ";".join(errors) if errors else "no_placed_items",
        }

    lk = float(max_x - min_x)
    if lk <= 0.0 or not math.isfinite(lk):
        errors.append(f"non_positive_Lk:{lk}")

    if min_y < -eps or max_y > strip_height + eps:
        errors.append(f"y_out_of_bounds:[{min_y:.6f},{max_y:.6f}]_vs_[0,{strip_height}]")

    min_pair_gap: float | None = None
    if len(proxies) >= 2:
        tree = STRtree(proxies)
        query_pad = min_gap_mm + 1e-3
        for i, proxy in enumerate(proxies):
            x0, y0, x1, y1 = proxy.bounds
            candidates = tree.query(box(x0 - query_pad, y0 - query_pad, x1 + query_pad, y1 + query_pad))
            geom_a, rad_a = objects[i]
            for j in candidates:
                j_int = int(j)
                if j_int <= i:
                    continue
                geom_b, rad_b = objects[j_int]
                dist = max(0.0, float(geom_a.distance(geom_b)) - rad_a - rad_b)
                if min_pair_gap is None or dist < min_pair_gap:
                    min_pair_gap = dist
                if not math.isfinite(dist) or dist < min_gap_mm - eps:
                    errors.append(f"gap_violation:({i},{j_int})={dist:.6f}")
                    if len(errors) >= 10:
                        break
            if len(errors) >= 10:
                break

    density = (int(k) * kit_area) / (lk * strip_height) if (lk > 0.0 and strip_height > 0.0) else 0.0
    valid = len(errors) == 0

    return {
        "valid": valid,
        "Lk": lk,
        "density": density,
        "kit_area": kit_area,
        "min_pair_gap": min_pair_gap,
        "reason": None if valid else ";".join(errors[:5]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Path to contest input JSON")
    parser.add_argument("--solution", required=True, help="Path to Sparrow final_*.json")
    parser.add_argument("--k", type=int, required=True, help="Number of kits in block")
    args = parser.parse_args()

    case_data = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
    sol_data = json.loads(Path(args.solution).read_text(encoding="utf-8-sig"))
    res = measure_solution(case_data, sol_data, args.k)
    print(json.dumps(res, indent=2))
    return 0 if res["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
