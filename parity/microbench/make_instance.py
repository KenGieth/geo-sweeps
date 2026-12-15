"""Convert contest input JSON into a Sparrow (jagua-rs v2.0.0) SPP instance JSON."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from shapely.geometry import Polygon

MIN_ITEM_SEPARATION = 1.02
CIRCLE_SIDES = 64


def circle_to_polygon_coords(radius: float, n_sides: int = CIRCLE_SIDES) -> list[list[float]]:
    """Return a CCW circumscribed regular polygon containing the exact circle of given radius."""
    r_poly = float(radius) / math.cos(math.pi / n_sides)
    coords: list[list[float]] = []
    for i in range(n_sides):
        angle = 2.0 * math.pi * i / n_sides
        coords.append([r_poly * math.cos(angle), r_poly * math.sin(angle)])
    return coords


def piece_area(piece: dict[str, Any]) -> float:
    """Exact area of a single piece (pi * r^2 for circles, Shapely area for polygons)."""
    if "radius" in piece:
        r = float(piece["radius"])
        return math.pi * r * r
    return float(Polygon(piece["vertices"]).area)


def compute_kit_area(case_data: dict[str, Any]) -> float:
    """Total exact area of one complete kit."""
    return math.fsum(int(p["quantity"]) * piece_area(p) for p in case_data["pieces"])


def build_sparrow_instance(
    case_data: dict[str, Any],
    k: int,
    name: str,
    min_item_separation: float = MIN_ITEM_SEPARATION,
) -> dict[str, Any]:
    """Build a Sparrow ExtSPInstance dictionary for k kits."""
    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")

    items: list[dict[str, Any]] = []
    for idx, piece in enumerate(case_data["pieces"]):
        demand = int(k) * int(piece["quantity"])
        if "radius" in piece:
            orientation = {"rotation": {"mode": "discrete", "angles": [0.0]}}
            coords = circle_to_polygon_coords(float(piece["radius"]))
        else:
            orientation = {"rotation": {"mode": "continuous"}}
            coords = [[float(x), float(y)] for x, y in piece["vertices"]]

        items.append(
            {
                "id": idx,
                "demand": demand,
                "orientation": orientation,
                "shape": {
                    "type": "simple_polygon",
                    "data": coords,
                },
            }
        )

    return {
        "name": name,
        "min_item_separation": float(min_item_separation),
        "strip_height": float(case_data["W"]),
        "items": items,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Path to contest input JSON")
    parser.add_argument("--k", type=int, required=True, help="Number of kits in block")
    parser.add_argument("--out", required=True, help="Path to write Sparrow instance JSON")
    parser.add_argument("--name", default=None, help="Instance name (defaults to input stem + _k<k>)")
    parser.add_argument("--sep", type=float, default=MIN_ITEM_SEPARATION, help="min_item_separation (mm)")
    args = parser.parse_args()

    in_path = Path(args.input)
    case_data = json.loads(in_path.read_text(encoding="utf-8-sig"))
    inst_name = args.name or f"{in_path.stem}_k{args.k}"
    inst = build_sparrow_instance(case_data, args.k, inst_name, min_item_separation=args.sep)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(inst), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
