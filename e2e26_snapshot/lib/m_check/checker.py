"""Independent contest-format judge, using GEOS geometry and NumPy proper-rotation SVD.

No solver imports, no solver transformations, no rasterization, no buffered-circle
approximation. This is a local implementation of the supplied spec, not BTC's judge.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path

import numpy as np
from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree

VERSION = "1.0.1"
EPSILON = 1e-6
GAP = 1.0


class InputError(ValueError):
    """Invalid problem instance; never interpret this as an invalid solver output."""


class OutputError(ValueError):
    pass


def _reject_constant(value):
    raise ValueError(f"Nonstandard JSON number {value}")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json_text(text):
    return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_object)


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _integer(x):
    return _number(x) and x == math.floor(x)


def _points(value, count=None):
    if not isinstance(value, list) or (count is not None and len(value) != count):
        raise ValueError("Wrong vertex count or coordinate-list type")
    if any(not isinstance(q, list) or len(q) != 2 or not all(_number(v) for v in q) for q in value):
        raise ValueError("Coordinates must be pairs of finite JSON numbers")
    return np.array(value, dtype=np.float64)


@dataclass(frozen=True)
class Piece:
    identifier: str
    quantity: int
    points: np.ndarray | None
    radius: float | None
    area: float


@dataclass(frozen=True)
class Instance:
    length: int
    width: int
    pieces: dict
    kit_area: float


def parse_instance(data):
    try:
        if not isinstance(data, dict):
            raise ValueError("Instance must be an object")
        length, width = data["L"], data["W"]
        if any(not _integer(v) or v <= 0 for v in (length, width)):
            raise ValueError("L and W must be positive integers")
        length, width = int(length), int(width)
        records = data["pieces"]
        if not isinstance(records, list) or not 1 <= len(records) <= 30:
            raise ValueError("Expected 1..30 piece types")
        pieces = {}
        for p in records:
            if not isinstance(p, dict):
                raise ValueError("Piece type must be an object")
            pid, quantity = p["id"], p["quantity"]
            if not isinstance(pid, str) or not pid or pid in pieces:
                raise ValueError("Piece ids must be unique nonempty strings")
            if not _integer(quantity) or quantity <= 0:
                raise ValueError("Quantity must be a positive integer")
            quantity = int(quantity)
            if ("vertices" in p) == ("radius" in p):
                raise ValueError("Exactly one of vertices/radius is required")
            if "radius" in p:
                radius = p["radius"]
                if not _integer(radius) or radius < 1:
                    raise ValueError("Radius must be an integer >=1")
                radius = int(radius)
                piece = Piece(pid, quantity, None, radius, math.pi*radius*radius)
            else:
                points = _points(p["vertices"])
                if not 3 <= len(points) <= 256:
                    raise ValueError("Expected 3..256 vertices")
                if np.any(np.all(points == np.roll(points, -1, axis=0), axis=1)):
                    raise ValueError("Consecutive duplicate vertices")
                poly = Polygon(points)
                if not poly.is_valid or poly.area <= 0 or not poly.exterior.is_ccw:
                    raise ValueError("Polygon must be simple, positive-area and CCW")
                piece = Piece(pid, quantity, points, None, poly.area)
            pieces[pid] = piece
        if sum(p.quantity for p in pieces.values()) > 40:
            raise ValueError("More than 40 pieces per kit")
        return Instance(length, width, pieces, math.fsum(p.area*p.quantity for p in pieces.values()))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise InputError(str(exc)) from exc


def fit_proper_rotation(original, submitted):
    """Orthogonal Procrustes constrained to det(R)=+1; row-vector convention."""
    center_a, center_b = original.mean(axis=0), submitted.mean(axis=0)
    a, b = original-center_a, submitted-center_b
    u, _, vt = np.linalg.svd(a.T@b)
    if np.linalg.det(u@vt) < 0:
        u[:, -1] *= -1
    fitted = a@(u@vt)+center_b
    residual = float(np.max(np.linalg.norm(fitted-submitted, axis=1)))
    return fitted, residual


def check(data, output, *, exhaustive=False):
    instance = data if isinstance(data, Instance) else parse_instance(data)
    area = instance.length*instance.width
    errors, objects, proxies, counts = [], [], [], defaultdict(Counter)
    checked_pairs, largest_residual = 0, 0.0

    def error(code, message, **details):
        if len(errors) < 100:
            errors.append(dict(code=code, message=message, **details))

    if not isinstance(output, dict) or not isinstance(output.get("placements"), list):
        error("SCHEMA", "Output must contain a placements list")
        placements = []
    else:
        placements = output["placements"]
    for index, record in enumerate(placements):
        try:
            if not isinstance(record, dict):
                raise OutputError("Placement must be an object")
            sid, pid = record["set_id"], record["piece_id"]
            if not _integer(sid) or not isinstance(pid, str) or pid not in instance.pieces:
                raise OutputError("Invalid set_id or piece_id")
            sid = int(sid)
            piece = instance.pieces[pid]
            counts[sid][pid] += 1
            if piece.radius is not None:
                if "vertices" in record:
                    raise OutputError("Circle output must only use center")
                center = _points([record["center"]], 1)[0]
                geom, radius = Point(center), piece.radius
                bounds = (center[0]-radius, center[1]-radius, center[0]+radius, center[1]+radius)
                proxy = box(*bounds)
            else:
                if "center" in record:
                    raise OutputError("Polygon output must only use vertices")
                submitted = _points(record["vertices"], len(piece.points))
                fitted, residual = fit_proper_rotation(piece.points, submitted)
                largest_residual = max(largest_residual, residual)
                if not math.isfinite(residual) or residual > EPSILON:
                    error("RIGID", "No matching rotation and translation", placement=index, residual_mm=residual)
                    continue
                geom, radius = Polygon(fitted), 0.0
                if not geom.is_valid:
                    raise OutputError("Non-finite/invalid fitted geometry")
                bounds, proxy = geom.bounds, geom
            if bounds[0] < -EPSILON or bounds[1] < -EPSILON or bounds[2] > instance.length+EPSILON or bounds[3] > instance.width+EPSILON:
                error("BOUNDARY", "Piece is outside the sheet", placement=index, bounds=list(bounds))
            objects.append((geom, radius, index))
            proxies.append(proxy)
        except (KeyError, TypeError, ValueError, OverflowError, np.linalg.LinAlgError) as exc:
            error("SCHEMA", str(exc), placement=index)
    expected = Counter({p.identifier: p.quantity for p in instance.pieces.values()})
    for sid, count in counts.items():
        if count != expected:
            error("KIT", "Incomplete kit or excess copies", set_id=sid, actual=dict(count), required=dict(expected))
    tree = STRtree(proxies) if proxies and not exhaustive else None
    for i, proxy in enumerate(proxies):
        if exhaustive:
            candidates = range(i+1, len(objects))
        else:
            x0, y0, x1, y1 = proxy.bounds
            candidates = tree.query(box(x0-GAP, y0-GAP, x1+GAP, y1+GAP))
        for j in candidates:
            if j <= i:
                continue
            a, ar, ai = objects[i]
            b, br, bi = objects[j]
            distance = max(0.0, float(a.distance(b))-ar-br)
            checked_pairs += 1
            if not math.isfinite(distance) or distance < GAP-EPSILON:
                error("GAP", "Insufficient separation", placements=[ai, bi], distance_mm=distance)
    valid = not errors
    n = len(counts) if valid else 0
    return {"checker_version": VERSION, "valid": valid, "n": n,
            "WA": area-n*instance.kit_area, "utilization": n*instance.kit_area/area,
            "proposed_kits": len(counts), "placement_count": len(placements),
            "checked_pairs": checked_pairs, "max_rigid_residual_mm": largest_residual,
            "epsilon_mm": EPSILON, "gap_mm": GAP, "errors": errors}


def check_files(input_path, output_path, *, exhaustive=False):
    instance = parse_instance(load_json_text(Path(input_path).read_text(encoding="utf-8-sig")))
    try:
        output = load_json_text(Path(output_path).read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, UnicodeError) as exc:
        verdict = check(instance, {"placements": []})
        verdict.update(valid=False, errors=[{"code": "PARSE", "message": str(exc)}])
        return verdict
    return check(instance, output, exhaustive=exhaustive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--report")
    parser.add_argument("--exhaustive", action="store_true")
    args = parser.parse_args()
    try:
        verdict = check_files(args.input, args.output, exhaustive=args.exhaustive)
    except (InputError, ValueError, OSError, UnicodeError) as exc:
        verdict = {"status": "INPUT_ERROR", "error": str(exc)}
        status = 2
    else:
        status = 0 if verdict["valid"] else 1
    text = json.dumps(verdict, indent=2, ensure_ascii=False, allow_nan=False)
    if args.report:
        Path(args.report).write_text(text, encoding="utf8")
    print(text)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
