import copy
import importlib.util
import json
from pathlib import Path
import random
import sys

import pytest

from checker import InputError, check, load_json_text, parse_instance

ROOT = Path(__file__).parent
CASES = json.loads((ROOT/"corpus/cases.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_reviewed_case(case):
    if "raw_output" in case:
        with pytest.raises(ValueError):
            load_json_text(case["raw_output"])
        return
    verdict = check(case["input"], case["output"])
    assert verdict["valid"] == case["expected"]["valid"]
    assert verdict["n"] == case["expected"]["n"]
    code = case["expected"]["required_error"]
    if code:
        assert code in [e["code"] for e in verdict["errors"]]
    if not verdict["valid"]:
        assert verdict["WA"] == case["input"]["L"]*case["input"]["W"]


@pytest.mark.parametrize("mutation", ["negative_sheet", "float_sheet", "duplicate_id", "quantity_zero", "bool_quantity",
    "circle_radius", "ambiguous_input", "nonfinite", "clockwise", "self_intersection", "duplicate_vertex", "no_pieces"])
def test_invalid_input(mutation):
    data = copy.deepcopy(next(c["input"] for c in CASES if c["id"] == "intermixed_complete_sets"))
    if mutation == "negative_sheet": data["L"] = -1
    if mutation == "float_sheet": data["L"] = 1.5
    if mutation == "duplicate_id": data["pieces"][1]["id"] = "p"
    if mutation == "quantity_zero": data["pieces"][0]["quantity"] = 0
    if mutation == "bool_quantity": data["pieces"][0]["quantity"] = True
    if mutation == "circle_radius": data["pieces"][1]["radius"] = 1.5
    if mutation == "ambiguous_input": data["pieces"][0]["radius"] = 1
    if mutation == "nonfinite": data["pieces"][0]["vertices"][0][0] = float("inf")
    if mutation == "clockwise": data["pieces"][0]["vertices"].reverse()
    if mutation == "self_intersection": data["pieces"][0]["vertices"] = [[0, 0], [3, 3], [0, 3], [3, 0]]
    if mutation == "duplicate_vertex": data["pieces"][0]["vertices"][1] = data["pieces"][0]["vertices"][0]
    if mutation == "no_pieces": data["pieces"] = []
    with pytest.raises(InputError):
        parse_instance(data)


def test_no_solver_imports():
    source = (ROOT/"checker.py").read_text()
    assert "import pipeline" not in source and "import spyrrow" not in source


def test_index_and_exhaustive_agree():
    for c in CASES:
        if "raw_output" not in c:
            indexed = check(c["input"], c["output"])
            exhaustive = check(c["input"], c["output"], exhaustive=True)
            assert (indexed["valid"], indexed["n"]) == (exhaustive["valid"], exhaustive["n"])


def test_seeded_metamorphic_rotations():
    from audit_corpus import scalar_fit
    from build_corpus import rotate
    from checker import fit_proper_rotation
    import numpy as np
    rng = random.Random(20261210)
    shape = [[0, 0], [4, 0], [3, 3], [0, 2]]
    data = {"L": 100, "W": 100, "pieces": [{"id": "p", "quantity": 1, "vertices": shape}]}
    for _ in range(200):
        output_points = rotate(shape, rng.uniform(-720, 720), rng.uniform(20, 80), rng.uniform(20, 80))
        out = {"placements": [{"set_id": 1, "piece_id": "p", "vertices": output_points}]}
        assert check(data, out)["valid"]
        a, residual = scalar_fit(shape, output_points)
        b, residual2 = fit_proper_rotation(np.array(shape), np.array(output_points))
        assert np.max(np.abs(np.array(a)-b)) < 1e-10
        assert abs(residual-residual2) < 1e-10
        reflected = copy.deepcopy(out)
        reflected["placements"][0]["vertices"] = [[100-x, y] for x, y in output_points]
        assert not check(data, reflected)["valid"]
        scaled = copy.deepcopy(out)
        scaled["placements"][0]["vertices"] = [[x*1.001, y] for x, y in output_points]
        assert not check(data, scaled)["valid"]


def test_file_io_and_cli(tmp_path, monkeypatch, capsys):
    import checker
    case = next(c for c in CASES if c["id"] == "translation")
    inp, out, report = tmp_path/"in.json", tmp_path/"out.json", tmp_path/"report.json"
    inp.write_text(json.dumps(case["input"]))
    out.write_text(json.dumps(case["output"]))
    assert checker.check_files(inp, out)["valid"]
    monkeypatch.setattr(sys, "argv", ["checker.py", "--input", str(inp), "--output", str(out), "--report", str(report)])
    assert checker.main() == 0
    assert json.loads(report.read_text())["n"] == 1
    out.write_text('{"placements":[],"placements":[]}')
    assert checker.main() == 1
    assert json.loads(report.read_text())["errors"][0]["code"] == "PARSE"
    inp.write_text('{"L":0,"W":20,"pieces":[]}')
    assert checker.main() == 2
    assert json.loads(report.read_text())["status"] == "INPUT_ERROR"


def test_extreme_finite_coordinates_return_json_safe():
    case = copy.deepcopy(next(c for c in CASES if c["id"] == "circle_gap_exact"))
    case["output"]["placements"][1]["center"] = [1e308, 1e308]
    result = check(case["input"], case["output"])
    assert not result["valid"]
    json.dumps(result, allow_nan=False)
