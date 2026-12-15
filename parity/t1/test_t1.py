"""Unit tests for experiments/t1 (no Sparrow binary calls)."""
from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path

try:
    from experiments.t1 import t1_common as tc
    from experiments.t1 import t1_summarize as ts
except ImportError:
    from parity.t1 import t1_common as tc  # type: ignore[no-redef]
    from parity.t1 import t1_summarize as ts  # type: ignore[no-redef]

T1_DIR = Path(__file__).resolve().parent


def _rect(w: float, h: float) -> list[list[float]]:
    return [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]]


def _build_synthetic_case_and_warm():
    # 2 piece types per kit, strip W=150, L=600
    data = {
        "L": 600,
        "W": 150,
        "pieces": [
            {"id": "p0", "quantity": 1, "vertices": _rect(80.0, 50.0)},
            {"id": "p1", "quantity": 2, "vertices": _rect(30.0, 30.0)},
        ],
    }
    # Build a 1-kit block of length 80 (p0 at bottom, two p1 at top)
    blk1 = {
        "k": 1,
        "length": 80.0,
        "items": [
            {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 5.0]}},
            {"item_id": 1, "transformation": {"rotation": 0.0, "translation": [0.0, 70.0]}},
            {"item_id": 1, "transformation": {"rotation": 0.0, "translation": [40.0, 70.0]}},
        ],
    }
    variants = tc.parity._prepare_block_variants(data, [blk1])
    warm_doc, start_len, blocks_meta, method = tc.compose_n1_with_block_meta(data, [blk1], variants, target_n=8)
    return data, warm_doc, start_len, blocks_meta, method


def test_split_into_3_regions_preserves_all_pieces():
    """Cutting an n+1 strip into 3 regions preserves exact piece counts and total kits."""
    data, warm_doc, start_len, blocks_meta, method = _build_synthetic_case_and_warm()
    assert method == "profile"
    assert len(blocks_meta) == 8

    regions = tc.split_strip_into_3_regions(data, warm_doc, blocks_meta)
    assert len(regions) == 3
    # 8 kits split into 3 regions => sizes {3, 3, 2}
    ks = sorted(r["k"] for r in regions)
    assert ks == [2, 3, 3]
    assert sum(ks) == 8

    orig_counts = Counter(int(it["item_id"]) for it in warm_doc["solution"]["layout"]["placed_items"])
    split_counts: Counter[int] = Counter()
    for reg in regions:
        placed_r = reg["doc"]["solution"]["layout"]["placed_items"]
        expected_r = {i: reg["k"] * p["quantity"] for i, p in enumerate(data["pieces"])}
        got_r = Counter(int(it["item_id"]) for it in placed_r)
        assert dict(got_r) == expected_r
        split_counts.update(got_r)
        # Demand fields in Sparrow instance match region's kit count
        for item in reg["doc"]["items"]:
            assert item["demand"] == expected_r[item["id"]]
    assert split_counts == orig_counts


def test_recombine_3_regions_preserves_clearance_ge_1_02_mm():
    """Recombining 3 region blocks with C2 profile maintains >= 1.02 mm pairwise clearance."""
    data, warm_doc, start_len, blocks_meta, _ = _build_synthetic_case_and_warm()
    regions = tc.split_strip_into_3_regions(data, warm_doc, blocks_meta)
    reg_blocks = [r["orig_block"] for r in regions]

    placed, total_len = tc.recombine_regions_c2(data, reg_blocks)
    assert len(placed) == 8 * (1 + 2)
    res = tc.evaluate_solution_strip(data, placed, target_n=8, start_len=start_len, seed=42, required_margin=1.02)
    assert res["valid"] is True, res
    assert res["min_gap_lb"] is not None and res["min_gap_lb"] >= 1.02
    assert math.isclose(res["end_len"], total_len, abs_tol=1e-3)


def test_saved_mm_and_fits_calculation():
    """saved_mm and fits are computed accurately for fits, non-fits, and invalid layouts."""
    data = {
        "L": 200,
        "W": 100,
        "pieces": [{"id": "r0", "quantity": 1, "vertices": _rect(90.0, 50.0)}],
    }
    # Start strip of 2 kits at start_len = 210.0 mm (> L = 200)
    # Valid layout of 2 kits: x in [0, 90] and [92, 182] => end_len = 182.0 <= 200 => fits=True, saved=28.0
    placed_fit = [
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 10.0]}},
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [92.0, 10.0]}},
    ]
    res_fit = tc.evaluate_solution_strip(data, placed_fit, target_n=2, start_len=210.0, seed=42)
    assert res_fit["valid"] is True
    assert res_fit["fits"] is True
    assert math.isclose(res_fit["end_len"], 182.0, abs_tol=1e-3)
    assert math.isclose(res_fit["saved_mm"], 28.0, abs_tol=1e-3)

    # Valid layout of 2 kits: x in [0, 90] and [115, 205] => end_len = 205.0 > 200 => fits=False, saved=5.0
    placed_nofit = [
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 10.0]}},
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [115.0, 10.0]}},
    ]
    res_nf = tc.evaluate_solution_strip(data, placed_nofit, target_n=2, start_len=210.0, seed=42)
    assert res_nf["valid"] is True
    assert res_nf["fits"] is False
    assert math.isclose(res_nf["end_len"], 205.0, abs_tol=1e-3)
    assert math.isclose(res_nf["saved_mm"], 5.0, abs_tol=1e-3)

    # Invalid layout (0.5 mm gap): must fall back to end_len = start_len, saved_mm = 0.0, fits = False
    placed_bad = [
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 10.0]}},
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [90.5, 10.0]}},
    ]
    res_bad = tc.evaluate_solution_strip(data, placed_bad, target_n=2, start_len=210.0, seed=42)
    assert res_bad["valid"] is False
    assert res_bad["fits"] is False
    assert math.isclose(res_bad["end_len"], 210.0, abs_tol=1e-9)
    assert math.isclose(res_bad["saved_mm"], 0.0, abs_tol=1e-9)


def test_parse_log_and_summarize_and_cases_file():
    """Verify log parser, T1_SUMMARY rendering, and CASES.txt validity."""
    sample_log = """
[INFO] [00:00:00] <main> [MAIN] C4 exact geometry enabled
[INFO] [00:00:01] <main> [EXPL] starting optimization with initial width: 6050.000 (82.000%)
[INFO] [00:00:05] <main> [EXPL] unable to reach feasibility (width: 6037.900, dens: 82.164%, min loss: 12.34)
[INFO] [00:00:12] <main> [EXPL] feasible solution found! (width: 6037.900, dens: 82.164%)
"""
    p = tc.parse_sparrow_log(sample_log)
    assert p["c4_enabled"] is True
    assert p["first_feasible_s"] == 12
    assert p["n_expl_feas"] == 1
    assert p["n_expl_infeas"] == 1

    cases = tc.load_cases(T1_DIR / "CASES.txt")
    assert len(cases) == 30
    assert len({c[2] for c in cases}) == 30
    assert sum(1 for c in cases if c[0] == "reference") == 18
    assert sum(1 for c in cases if c[0] == "dev40") == 12

    # Synthetic rows summary test
    rows = []
    for i in range(4):
        cid = f"c{i}"
        for var, saved, fit in (("V0", 2.0, False), ("V1", 10.0, True), ("V2", 15.0, True), ("V3", 6.0, False)):
            rows.append(
                {
                    "case": cid,
                    "variant": var,
                    "start_len": 6040.0,
                    "initial_excess": 0.0067,
                    "end_len": 6040.0 - saved,
                    "saved_mm": saved,
                    "fits": fit,
                    "valid": True,
                    "killed_or_timeout": False,
                    "wall_s": 34.0,
                    "first_feasible_s": 5,
                    "reason": None,
                    "diag": {"diag_reason": "improved"},
                }
            )
    s = ts.compute_t1_summary(rows)
    assert math.isclose(s["deltas_vs_v0"]["V2"]["mean"], 13.0, abs_tol=1e-9)
    md = ts.render_t1_markdown(s)
    assert "## 1. Kết quả từng biến thể" in md
    assert "## 2. Chênh `saved_mm`" in md
    assert "## 3. Chẩn đoán riêng V0" in md


def test_pad_warm_roundtrip_and_boundary_clearance():
    """pad_warm + unpad_warm is exact (<= 1e-9), pieces stay >= sep/2 from walls, strip_height expands by 2*sep."""
    data, warm_doc, start_len, blocks_meta, _ = _build_synthetic_case_and_warm()
    sep = 1.021
    warm_doc["min_item_separation"] = sep
    orig_h = float(warm_doc["strip_height"])
    orig_w = float(warm_doc["solution"]["strip_width"])
    orig_items = warm_doc["solution"]["layout"]["placed_items"]

    padded = tc.pad_warm(warm_doc, sep=sep)
    assert math.isclose(padded["strip_height"], orig_h + 2.0 * sep, abs_tol=1e-12)
    assert math.isclose(padded["solution"]["strip_width"], orig_w + 2.0 * sep, abs_tol=1e-12)

    # Every padded piece must be at least sep/2 - 1e-9 (in fact >= sep - 1e-9) from all 4 strip boundaries
    p_items = padded["solution"]["layout"]["placed_items"]
    p_h = float(padded["strip_height"])
    p_w = float(padded["solution"]["strip_width"])
    for it in p_items:
        p = data["pieces"][int(it["item_id"])]
        tr = it["transformation"]
        pts = tc.core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
        x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
        x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
        assert x0 >= sep / 2.0 - 1e-9
        assert y0 >= sep / 2.0 - 1e-9
        assert p_w - x1 >= sep / 2.0 - 1e-9
        assert p_h - y1 >= sep / 2.0 - 1e-9

    # Unpad roundtrip must match original coordinates within <= 1e-9
    restored = tc.unpad_warm(p_items, sep=sep)
    assert len(restored) == len(orig_items)
    for r_it, o_it in zip(restored, orig_items):
        assert r_it["item_id"] == o_it["item_id"]
        assert math.isclose(r_it["transformation"]["rotation"], o_it["transformation"]["rotation"], abs_tol=1e-12)
        assert math.isclose(r_it["transformation"]["translation"][0], o_it["transformation"]["translation"][0], abs_tol=1e-9)
        assert math.isclose(r_it["transformation"]["translation"][1], o_it["transformation"]["translation"][1], abs_tol=1e-9)

    # Also verify split_strip_into_3_regions(use_pad_warm=True) expands strip_height by 2*sep without SEG_WALL_PAD_MM
    regs = tc.split_strip_into_3_regions(data, warm_doc, blocks_meta, use_pad_warm=True)
    assert len(regs) == 3
    for reg in regs:
        assert math.isclose(reg["doc"]["strip_height"], orig_h + 2.0 * sep, abs_tol=1e-12)
        assert math.isclose(reg["doc"]["solution"]["strip_width"], reg["orig_length"] + 2.0 * sep, abs_tol=1e-9)


def test_measure_warm_strip_gaps_known_rectangles():
    """True gap measurement returns exact distance and threshold counts on known rectangles."""
    rect = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]]
    data = {
        "L": 100,
        "W": 20,
        "pieces": [{"id": "r0", "vertices": rect, "demand": 1}],
    }
    for gap, exp_lt_102, exp_lt_100 in ((1.02, 0, 0), (1.01, 1, 0), (0.95, 1, 1)):
        warm_doc = {
            "strip_height": 20.0,
            "min_item_separation": 1.021,
            "solution": {
                "strip_width": 20.0 + gap + 0.5,
                "layout": {
                    "placed_items": [
                        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.25, 5.0]}},
                        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [10.25 + gap, 5.0]}},
                    ]
                },
            },
        }
        res = tc.measure_warm_strip_gaps(data, warm_doc)
        assert math.isclose(res["true_min_gap"], gap, abs_tol=1e-9)
        assert math.isclose(res["min_wall_gap"], 0.25, abs_tol=1e-9)
        assert res["n_pairs_below_1.02"] == exp_lt_102
        assert res["n_pairs_below_1.0"] == exp_lt_100
        assert res["n_items"] == 2


def test_set_doc_separation_preserves_coordinates():
    """Changing min_item_separation in a warm doc does not modify coordinates or strip dimensions."""
    _, warm_doc, _, _, _ = _build_synthetic_case_and_warm()
    orig_snapshot = json.dumps(warm_doc, sort_keys=True)
    orig_sep = float(warm_doc["min_item_separation"])
    orig_h = float(warm_doc["strip_height"])
    orig_w = float(warm_doc["solution"]["strip_width"])
    orig_items = [json.dumps(it, sort_keys=True) for it in warm_doc["solution"]["layout"]["placed_items"]]

    updated = tc.set_doc_separation(warm_doc, 1.005)
    assert math.isclose(updated["min_item_separation"], 1.005, abs_tol=1e-12)
    # Original doc untouched
    assert json.dumps(warm_doc, sort_keys=True) == orig_snapshot
    assert math.isclose(float(warm_doc["min_item_separation"]), orig_sep, abs_tol=1e-12)
    # Coordinates and strip dimensions untouched
    assert float(updated["strip_height"]) == orig_h
    assert float(updated["solution"]["strip_width"]) == orig_w
    new_items = [json.dumps(it, sort_keys=True) for it in updated["solution"]["layout"]["placed_items"]]
    assert new_items == orig_items


def test_jump_to_target_profile_seams_and_fallback():
    """I2 jump_to_target distributes deficit across C2 seams (sum == deficit) and supports center-x fallback."""
    data, warm_doc, start_len, blocks_meta, _ = _build_synthetic_case_and_warm()
    target_L = start_len - 12.0

    # Primary mode: C2 profile-weighted seam shifts
    jumped, info = tc.jump_to_target(warm_doc, target_L, data=data, blocks_meta=blocks_meta)
    assert info["method"] == "profile_seams"
    assert math.isclose(info["deficit"], 12.0, abs_tol=1e-6)
    assert math.isclose(sum(info["seam_shifts"]), 12.0, abs_tol=1e-3)
    assert math.isclose(float(jumped["solution"]["strip_width"]), target_L, abs_tol=1e-9)
    # First block stays unshifted; last block shifts left by full deficit
    orig_items = warm_doc["solution"]["layout"]["placed_items"]
    new_items = jumped["solution"]["layout"]["placed_items"]
    assert math.isclose(new_items[0]["transformation"]["translation"][0], orig_items[0]["transformation"]["translation"][0], abs_tol=1e-6)
    assert math.isclose(
        orig_items[-1]["transformation"]["translation"][0] - new_items[-1]["transformation"]["translation"][0],
        12.0,
        abs_tol=1e-6,
    )

    # Fallback mode: no blocks_meta -> center-x scaling without changing polygon shapes or y coords
    jumped_fb, info_fb = tc.jump_to_target(warm_doc, target_L, data=data, blocks_meta=None)
    assert info_fb["method"] == "scale_centers"
    assert math.isclose(float(jumped_fb["solution"]["strip_width"]), target_L, abs_tol=1e-9)
    fb_items = jumped_fb["solution"]["layout"]["placed_items"]
    for o_it, f_it in zip(orig_items, fb_items):
        assert o_it["transformation"]["rotation"] == f_it["transformation"]["rotation"]
        assert math.isclose(o_it["transformation"]["translation"][1], f_it["transformation"]["translation"][1], abs_tol=1e-12)

