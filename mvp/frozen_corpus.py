"""Deterministic hand-designed conformance cases; expectations never from checker."""
import copy
import json
import math
from pathlib import Path


def polygon(pid="p", quantity=1, vertices=None):
    return {"id": pid, "quantity": quantity, "vertices": vertices or [[0, 0], [4, 0], [3, 3], [0, 2]]}


def rotate(vertices, degrees=0, tx=0, ty=0):
    a = math.radians(degrees)
    return [[x*math.cos(a)-y*math.sin(a)+tx, x*math.sin(a)+y*math.cos(a)+ty] for x, y in vertices]


def corpus():
    cases = []
    basic = {"L": 30, "W": 20, "pieces": [polygon()]}
    basic_out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": rotate(basic["pieces"][0]["vertices"], tx=5, ty=5)}]}

    def add(name, data, output, valid, n, proof, code=None, optimal=None, raw=None):
        c = {"id": name, "input": copy.deepcopy(data), "output": copy.deepcopy(output),
             "expected": {"valid": valid, "n": n, "required_error": code},
             "review": {"basis": proof, "status": "DESIGNED_PENDING_AUDIT", "optimal_n": optimal}}
        if raw is not None: c["raw_output"] = raw
        cases.append(c)

    add("empty", basic, {"placements": []}, True, 0, "Spec explicitly accepts an empty placement list; n=0.")
    add("translation", basic, basic_out, True, 1, "All original vertices translated by (5,5), with margins >1.")
    numeric = copy.deepcopy(basic_out); numeric["placements"][0]["set_id"] = 1.0
    add("integer_valued_set_id", basic, numeric, True, 1, "JSON Schema treats 1 and 1.0 as the same integral value; booleans and fractional values remain invalid.")
    numeric_input = copy.deepcopy(basic); numeric_input["L"] = 30.0; numeric_input["W"] = 20.0; numeric_input["pieces"][0]["quantity"] = 1.0
    add("integer_valued_input_fields", numeric_input, basic_out, True, 1, "L/W/quantity numeric values with zero fractional part are integers under JSON numeric semantics.")
    for angle in (37, 90, 180, 270, 359.9):
        out = copy.deepcopy(basic_out)
        out["placements"][0]["vertices"] = rotate(basic["pieces"][0]["vertices"], angle, 10, 10)
        add(f"rotation_{angle}", basic, out, True, 1, f"Analytic SO(2) rotation {angle} degrees and translation (10,10).")
    for name, mutate, code, proof in [
        ("reflection", lambda q: q.update(vertices=[[15-x, y] for x, y in q["vertices"]]), "RIGID", "Signed area reverses; an asymmetric CCW polygon cannot be matched by a proper rotation."),
        ("scale", lambda q: q.update(vertices=[[x*1.01, y] for x, y in q["vertices"]]), "RIGID", "At least one inter-vertex distance changes by 1%; no rigid fit exists."),
        ("reversed_vertices", lambda q: q.update(vertices=list(reversed(q["vertices"]))), "RIGID", "Reverse correspondence is incompatible with a proper rotation of this asymmetric polygon."),
        ("cyclic_asymmetric", lambda q: q.update(vertices=q["vertices"][1:]+q["vertices"][:1]), "RIGID", "Cyclic permutation of this asymmetric polygon is not a rotational symmetry."),
        ("missing_vertex", lambda q: q["vertices"].pop(), "SCHEMA", "Three submitted vertices cannot represent the four original vertices."),
        ("unknown_type", lambda q: q.update(piece_id="unknown"), "SCHEMA", "piece_id must reference the input."),
        ("float_set_id", lambda q: q.update(set_id=1.5), "SCHEMA", "A fractional set_id is not an integer."),
        ("bool_set_id", lambda q: q.update(set_id=True), "SCHEMA", "JSON booleans are not integer set identifiers."),
        ("both_shape_fields", lambda q: q.update(center=[5, 5]), "SCHEMA", "Ambiguous polygon and circle fields on the same placement are rejected."),
        ("nonfinite", lambda q: q["vertices"][0].__setitem__(0, float("nan")), "SCHEMA", "Coordinates must be finite JSON numbers."),
        ("string_coordinate", lambda q: q["vertices"][0].__setitem__(0, "5"), "SCHEMA", "Numeric strings are not JSON numbers."),
    ]:
        out = copy.deepcopy(basic_out); mutate(out["placements"][0])
        add(name, basic, out, False, 0, proof, code)
    add("missing_piece", basic, {"placements": []}, True, 0, "No partially present kit: completely empty output is valid.")
    q = copy.deepcopy(basic_out); q["placements"].append(copy.deepcopy(q["placements"][0]))
    add("extra_copy", basic, q, False, 0, "Same set contains two copies when quantity=1.", "KIT")
    for name, dx, valid in (("edge_exact", 0, True), ("edge_within_epsilon", -0.5e-6, True), ("edge_beyond_epsilon", -2e-6, False)):
        q = copy.deepcopy(basic_out); q["placements"][0]["vertices"] = rotate(basic["pieces"][0]["vertices"], tx=dx)
        add(name, basic, q, valid, int(valid), f"Leftmost x={dx}; allowed lower sheet bound is -1e-6 mm.", None if valid else "BOUNDARY")
    for name, noise, valid in (("rounding_small", 0.3e-6, True), ("deformed_vertex", 20e-6, False)):
        q = copy.deepcopy(basic_out); q["placements"][0]["vertices"][0][0] += noise
        add(name, basic, q, valid, int(valid), f"Single-vertex perturbation {noise}: small case has fit residual <1e-6; large case changes edge length >2e-6.", None if valid else "RIGID")
    circles = {"L": 20, "W": 10, "pieces": [{"id": "c", "quantity": 2, "radius": 2}]}
    for name, gap, valid in (("circle_gap_exact", 1, True), ("circle_gap_above", 1.001, True),
                            ("circle_gap_within_eps", 1-0.4e-6, True), ("circle_gap_below_eps", 1-2e-6, False),
                            ("circle_touch", 0, False), ("circle_overlap", -1, False)):
        out = {"placements": [{"set_id": 1, "piece_id": "c", "center": [2, 2]},
                              {"set_id": 1, "piece_id": "c", "center": [6+gap, 2]}]}
        add(name, circles, out, valid, int(valid), f"Centers distance 4+gap with radii 2: surface gap={gap}; threshold 0.999999.", None if valid else "GAP")
    for name, center, code in (("circle_boundary", [1.9, 2], "BOUNDARY"), ("circle_bad_center", [2], "SCHEMA")):
        out = {"placements": [{"set_id": 1, "piece_id": "c", "center": center}, {"set_id": 1, "piece_id": "c", "center": [8, 2]}]}
        add(name, circles, out, False, 0, "Circle requires two finite center coordinates and must fit with its full radius.", code)
    rect = polygon(vertices=[[0, 0], [4, 0], [4, 4], [0, 4]], quantity=2)
    squares = {"L": 20, "W": 10, "pieces": [rect]}
    for name, x, valid in (("polygon_gap_exact", 5, True), ("polygon_gap_within_eps", 5-0.4e-6, True),
                           ("polygon_gap_below_eps", 5-2e-6, False), ("polygon_contact", 4, False), ("polygon_overlap", 3, False)):
        out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": rect["vertices"]},
                              {"set_id": 1, "piece_id": "p", "vertices": rotate(rect["vertices"], tx=x)}]}
        add(name, squares, out, valid, int(valid), f"Parallel edges x=4 and x={x}: gap=max(0,{x}-4).", None if valid else "GAP")
    # Crossing rectangles, no vertex containment: must still detect boundary intersection.
    cross = {"L": 20, "W": 20, "pieces": [polygon(vertices=[[0, 0], [8, 0], [8, 2], [0, 2]], quantity=2)]}
    out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": rotate(cross["pieces"][0]["vertices"], tx=2, ty=5)},
                          {"set_id": 1, "piece_id": "p", "vertices": rotate(cross["pieces"][0]["vertices"], 90, 7, 2)}]}
    add("crossing_without_vertex_containment", cross, out, False, 0, "Horizontal rectangle [2,10]x[5,7] crosses vertical [5,7]x[2,10]; distance 0.", "GAP")
    mixed = {"L": 20, "W": 20, "pieces": [polygon(vertices=[[0, 0], [4, 0], [4, 4], [0, 4]]), {"id": "c", "quantity": 1, "radius": 1}]}
    for name, center, valid, proof in (
        ("circle_polygon_exact", [6, 2], True, "Circle left edge x=5, square right edge x=4: gap=1."),
        ("circle_polygon_diagonal", [5.2, 5.6], True, "Closest square vertex (4,4); center distance sqrt(1.2²+1.6²)=2, minus radius 1 gives gap 1."),
        ("circle_inside_polygon", [2, 2], False, "Circle lies inside filled square: distance=0."),
        ("circle_polygon_tangent", [5, 2], False, "Circle touches square at x=4: distance=0.")):
        out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": mixed["pieces"][0]["vertices"]}, {"set_id": 1, "piece_id": "c", "center": center}]}
        add(name, mixed, out, valid, int(valid), proof, None if valid else "GAP")
    concave = {"L": 20, "W": 20, "pieces": [polygon(vertices=[[0, 0], [12, 0], [12, 2], [2, 2], [2, 12], [0, 12]]), {"id": "c", "quantity": 1, "radius": 1}]}
    for name, center, valid in (("concave_notch_valid", [5, 5], True), ("concave_solid_invalid", [1, 5], False)):
        out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": concave["pieces"][0]["vertices"]}, {"set_id": 1, "piece_id": "c", "center": center}]}
        add(name, concave, out, valid, int(valid), "L shape is union [0,12]x[0,2] and [0,2]x[0,12]; notch is empty, arms are solid.", None if valid else "GAP")
    out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": mixed["pieces"][0]["vertices"]}]}
    add("incomplete_kit", mixed, out, False, 0, "Set has polygon but lacks its required circle.", "KIT")
    out = copy.deepcopy(basic_out); out["placements"].append(dict(set_id=7, piece_id="p", vertices=rotate(basic["pieces"][0]["vertices"], tx=15, ty=5)))
    add("nonconsecutive_set_ids", basic, out, True, 2, "Two complete sets with IDs 1 and 7, minimum horizontal separation 6; IDs need not be consecutive.")
    out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": mixed["pieces"][0]["vertices"]},
                          {"set_id": 2, "piece_id": "p", "vertices": rotate(mixed["pieces"][0]["vertices"], tx=10)},
                          {"set_id": 1, "piece_id": "c", "center": [17, 2]},
                          {"set_id": 2, "piece_id": "c", "center": [7, 2]}]}
    add("intermixed_complete_sets", mixed, out, True, 2, "Set assignment is logical: all geometry is separated and each ID has one polygon and one circle.")
    for name, raw in (("invalid_json", '{"placements":['), ("duplicate_json_keys", '{"placements":[],"placements":[]}'), ("json_nan", '{"placements":NaN}')):
        add(name, basic, None, False, 0, "Strict JSON parsing rejects malformed input, duplicate keys and nonstandard NaN tokens.", "PARSE", raw=raw)
    for name, out in (("missing_placements", {}), ("wrong_placements_type", {"placements": {}}), ("null_output", None), ("null_placement", {"placements": [None]})):
        add(name, basic, out, False, 0, "Output must be an object containing a list of placement objects.", "SCHEMA")
    # Small benchmark cases with provable optimal counts.
    for name, data, out, opt, proof in (
        ("opt_one_square", {"L": 4, "W": 4, "pieces": [polygon(vertices=[[0, 0], [4, 0], [4, 4], [0, 4]])]},
         {"placements": [{"set_id": 1, "piece_id": "p", "vertices": [[0, 0], [4, 0], [4, 4], [0, 4]]}]}, 1, "A=16 and sheet area=16 imply n<=1, achieved by identity."),
        ("opt_two_squares", {"L": 11, "W": 5, "pieces": [polygon(vertices=[[0, 0], [5, 0], [5, 5], [0, 5]])]},
         {"placements": [{"set_id": 1, "piece_id": "p", "vertices": [[0, 0], [5, 0], [5, 5], [0, 5]]}, {"set_id": 2, "piece_id": "p", "vertices": [[6, 0], [11, 0], [11, 5], [6, 5]]}]}, 2, "A=25 and sheet area=55 imply n<=2; two squares with exact 1mm gap achieve it."),
        ("opt_one_circle", {"L": 2, "W": 2, "pieces": [{"id": "c", "quantity": 1, "radius": 1}]},
         {"placements": [{"set_id": 1, "piece_id": "c", "center": [1, 1]}]}, 1, "Area bound floor(4/pi)=1; centered unit circle achieves it."),
        ("opt_zero_oversize_circle", {"L": 3, "W": 3, "pieces": [{"id": "c", "quantity": 1, "radius": 2}]},
         {"placements": []}, 0, "Diameter 4 exceeds both sheet dimensions 3, even with epsilon: no circle can fit.")):
        add(name, data, out, True, opt, proof, optimal=opt)
    return cases


def main():
    root = Path(__file__).parent
    out = root/"corpus"
    out.mkdir(exist_ok=True)
    cases = corpus()
    # JSON cannot represent NaN: store the nonfinite object as a raw invalid JSON case instead.
    for c in cases:
        if c["id"] == "nonfinite":
            c["raw_output"] = json.dumps(c.pop("output"))
            c["expected"]["required_error"] = "PARSE"
    (out/"cases.json").write_text(json.dumps(cases, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf8")
    print(f"Wrote {len(cases)} designed cases; pending independent audit.")


if __name__ == "__main__":
    main()
