"""Unit tests for parity.py (C1-C4) — no Sparrow binary calls."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

try:
    from experiments.e2e_engine.lib.m_arch import parity, parity_c4_patch
except ImportError:
    from lib.m_arch import parity, parity_c4_patch  # type: ignore[no-redef]


def _rect(w: float, h: float) -> list[list[float]]:
    return [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]]


def _make_rect_block(k: int, w: float, h: float, x0: float = 0.0, y0: float = 0.0) -> dict:
    return {
        "k": k,
        "length": x0 + w,
        "items": [
            {
                "item_id": 0,
                "transformation": {"rotation": 0.0, "translation": [x0, y0]},
            }
        ],
    }


def test_profile_and_shift_two_known_rectangles():
    """Profile and shift are exact on two known rectangle blocks."""
    # Strip W = 100. Block P: 40x40 rect at (0, 10). Block Q: 30x40 rect at (0, 10).
    # With pad_mm = 0.525, inflated P spans x in [-0.525, 40.525], inflated Q spans x in [-0.525, 30.525].
    # Required shift = right_P - left_Q = 40.525 - (-0.525) = 41.05 mm.
    data = {
        "L": 500,
        "W": 100,
        "pieces": [{"id": "r0", "quantity": 1, "vertices": _rect(40.0, 40.0)}],
    }
    blk_p = _make_rect_block(1, 40.0, 40.0, x0=0.0, y0=10.0)
    data_q = {
        "L": 500,
        "W": 100,
        "pieces": [{"id": "r0", "quantity": 1, "vertices": _rect(30.0, 40.0)}],
    }
    blk_q = _make_rect_block(1, 30.0, 40.0, x0=0.0, y0=10.0)

    lp, rp = parity.compute_block_profile(data, blk_p, slice_mm=0.25, pad_mm=0.525)
    lq, rq = parity.compute_block_profile(data_q, blk_q, slice_mm=0.25, pad_mm=0.525)

    # Check finite slices match y in [10 - 0.525, 50 + 0.525] = [9.475, 50.525]
    mid_slice = int(30.0 / 0.25)
    assert math.isclose(lp[mid_slice], -0.525, abs_tol=1e-3)
    assert math.isclose(rp[mid_slice], 40.525, abs_tol=1e-3)
    assert not np.isfinite(lp[0])

    shift = parity.pairwise_shift(rp, lq)
    assert math.isclose(shift, 41.05, abs_tol=1e-3)

    # Non-overlapping y-bands (y in [0, 30] vs y in [60, 90]) => shift = 0.0!
    blk_top = _make_rect_block(1, 30.0, 30.0, x0=0.0, y0=65.0)
    lt, _ = parity.compute_block_profile(data_q, blk_top, slice_mm=0.25, pad_mm=0.525)
    assert parity.pairwise_shift(rp, lt) == 0.0


def test_post_composition_clearance_ge_1_02_mm():
    """After C2 profile composition, every pair of pieces has clearance >= 1.02 mm."""
    # L-shaped block of 2 rectangles forming a stepped profile that interlocks tightly when rotated 180 deg!
    data = {
        "L": 600,
        "W": 120,
        "pieces": [
            {"id": "long", "quantity": 1, "vertices": _rect(100.0, 40.0)},
            {"id": "short", "quantity": 1, "vertices": _rect(40.0, 40.0)},
        ],
    }
    block = {
        "k": 1,
        "length": 100.0,
        "items": [
            {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 5.0]}},
            {"item_id": 1, "transformation": {"rotation": 0.0, "translation": [0.0, 55.0]}},
        ],
    }
    variants = parity._prepare_block_variants(data, [block])
    placed, total_len, n_kits, method = parity.compose_blocks_c2(data, [block], variants, target_n=4)
    assert method == "profile"
    assert n_kits == 4
    assert placed is not None

    # Check with unchanged checker + margin_audit at required=1.02 mm!
    doc = parity.st.warm_doc(data, placed, n_kits)
    out = parity.sb.to_output(data, doc)
    ok, verdict, audit = parity.check_with_margin(data, out, required_margin=1.02)
    assert ok is True, f"verdict={verdict}, audit={audit}"
    assert verdict["n"] == 4
    assert audit["minimum_gap_lower_bound_mm"] >= 1.02
    # Interlocking 0/180 pairs of this stepped block should be much shorter than 4 * 100 = 400 mm!
    assert total_len < 340.0


def test_rotate_180_preserves_area_and_flips_profile():
    """180-deg rotation around block center preserves area, stays in [0, W], and flips profile accurately."""
    data = {
        "L": 400,
        "W": 100,
        "pieces": [
            {"id": "tri", "quantity": 1, "vertices": [[0.0, 0.0], [60.0, 0.0], [0.0, 35.0]]},
            {"id": "circ", "quantity": 1, "radius": 10},
        ],
    }
    block = {
        "k": 1,
        "length": 80.0,
        "items": [
            {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [5.0, 10.0]}},
            {"item_id": 1, "transformation": {"rotation": 0.0, "translation": [65.0, 75.0]}},
        ],
    }
    area_orig = sum(parity.sb.shape_at(data, it).area for it in block["items"])
    l0, r0 = parity.compute_block_profile(data, block, slice_mm=0.25, pad_mm=0.525)

    b180 = parity.rotate_block_180(data, block)
    area_rot = sum(parity.sb.shape_at(data, it).area for it in b180["items"])
    assert math.isclose(area_orig, area_rot, rel_tol=1e-9)

    l180, r180 = parity.compute_block_profile(data, b180, slice_mm=0.25, pad_mm=0.525)
    exp_l180, exp_r180 = parity.flipped_profile_180(l0, r0, block["length"])

    # Finite mask must match and values match within 1 slice rounding tolerance
    assert np.array_equal(np.isfinite(l180), np.isfinite(exp_l180))
    fin = np.isfinite(l180)
    assert np.allclose(l180[fin], exp_l180[fin], atol=0.15)
    assert np.allclose(r180[fin], exp_r180[fin], atol=0.15)

    # All rotated items stay inside [0, W]
    for it in b180["items"]:
        _, y0, _, y1 = parity.sb.shape_at(data, it).bounds
        assert y0 >= -1e-6 and y1 <= data["W"] + 1e-6


def test_knapsack_and_dp_optimal_on_small_example():
    """Knapsack picks optimal block counts and DP picks optimal order & 0/180 orientation."""
    # Piece A (bottom-heavy) and Piece B (top-heavy): 0 deg + 180 deg interlock!
    data = {
        "L": 300,
        "W": 100,
        "pieces": [{"id": "p", "quantity": 1, "vertices": _rect(80.0, 40.0)}],
    }
    # Block type 0 (k=1): rect at bottom [0, 80] x [2, 42] => length 80
    # Block type 1 (k=2): two rects stacked vertically at [0, 80] x [2, 42] and [0, 80] x [50, 90] => length 80 (much denser!)
    b1 = {
        "k": 1,
        "length": 80.0,
        "items": [{"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 2.0]}}],
    }
    b2 = {
        "k": 2,
        "length": 80.0,
        "items": [
            {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 2.0]}},
            {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 50.0]}},
        ],
    }
    counts = parity._knapsack_counts(data, [b1, b2])
    # L=300 allows 3 blocks of length 80 (3*80 + 2*1.021 = 242 <= 300); optimal is 3x b2 = 6 kits
    assert counts == [0, 3]

    # Now test DP orientation choice on 2 copies of b1 (k=1, bottom-only rect):
    # Putting (b1 @ 0deg) + (b1 @ 180deg) puts one at y in [2, 42] and one at y in [58, 98]:
    # They don't overlap in y at all, so shift == 0 and total length == 80 (vs 161.05 without flipping)!
    variants = parity._prepare_block_variants(data, [b1])
    order_seq = parity.optimize_order_and_orient([2], variants)
    assert len(order_seq) == 2
    assert {order_seq[0][1], order_seq[1][1]} == {0, 1}
    _, total_len = parity.place_profile_sequence(data, order_seq, variants)
    assert math.isclose(total_len, 80.0, abs_tol=1e-4)

    # Also test greedy path (M > 12, e.g. M = 14) runs cleanly and alternates orientations
    order_14 = parity.optimize_order_and_orient([14], variants)
    assert len(order_14) == 14
    placed_14, len_14 = parity.place_profile_sequence(data, order_14, variants)
    assert len(placed_14) == 14
    # 7 pairs of (0, 180) => 7 * ~81.05 ~ 567 mm (much less than 14 * 81 = 1134 mm!)
    assert len_14 < 620.0


def test_c3_skips_when_excess_above_2_percent():
    """C3 skips compression when excess > 2% and permits compression when excess <= 2%."""
    ok_high, exc_high = parity.should_run_c3(6126.0, 6000.0)  # +2.1%
    assert ok_high is False
    assert exc_high > 0.02

    ok_edge, exc_edge = parity.should_run_c3(6120.0, 6000.0)  # +2.0%
    assert ok_edge is True
    assert math.isclose(exc_edge, 0.02, abs_tol=1e-9)

    ok_low, exc_low = parity.should_run_c3(6060.0, 6000.0)  # +1.0%
    assert ok_low is True
    assert math.isclose(exc_low, 0.01, abs_tol=1e-9)


def test_timeout_still_leaves_valid_atomic_output(tmp_path: Path, monkeypatch):
    """Even when budget is immediately exhausted (or C1 fails), a checker-valid output file exists."""
    data = {
        "L": 400,
        "W": 200,
        "pieces": [{"id": "r0", "quantity": 2, "vertices": _rect(50.0, 40.0)}],
    }
    out_path = tmp_path / "out.json"

    # Mock C1 to simulate immediate failure/no blocks without ever calling Sparrow
    def fake_c1(*args, **kwargs):
        return {}, [{"tag": "mock_timeout", "ok": False}]

    monkeypatch.setattr(parity, "build_blocks_c1", fake_c1)

    best, meta = parity.solve(data, budget=8.0, seed=42, workdir=tmp_path / "work", output_path=out_path)
    assert out_path.exists()
    on_disk = json.loads(out_path.read_text(encoding="utf-8"))
    ok, verdict, audit = parity.check_with_margin(data, on_disk)
    assert ok is True
    assert verdict["n"] >= 1
    assert audit["margin_ok"] is True
    assert meta["valid"] is True
    assert best["placements"] == on_disk["placements"]


def test_c4_patch_idempotent_and_exact():
    sample = f"fn run() {{\n{parity_c4_patch.MARKER}\n}}\n"
    patched = parity_c4_patch.patch_cli_rs(sample)
    assert "SPARROW_EXACT_GEOM" in patched
    assert "config.poly_simpl_tolerance = None;" in patched
    assert "config.narrow_concavity_cutoff_ratio = None;" in patched
    assert parity_c4_patch.patch_cli_rs(patched) == patched


def test_solve_reallocates_to_c1_when_excess_above_2_percent(tmp_path: Path, monkeypatch):
    """End-to-end (mocked Sparrow): when n+1 excess > 2%, C3 is skipped and C1 round 2 runs."""
    data = {
        "L": 400,
        "W": 200,
        "pieces": [{"id": "r0", "quantity": 1, "vertices": _rect(140.0, 180.0)}],
    }
    # 1-kit block of length 140 => 2 kits fit (281 <= 400), 3 kits need ~422 => excess = 5.5% > 2%
    blk1 = {
        "k": 1,
        "length": 140.0,
        "items": [{"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0, 5.0]}}],
    }
    c1_rounds = []
    c3_calls = []

    def fake_c1(data_arg, ks, c1_deadline, seed, folder, mode="B", existing_blocks=None, round_tag="r1"):
        c1_rounds.append(round_tag)
        return {1: blk1}, [{"tag": round_tag, "k": 1, "ok": True, "length": 140.0}]

    def fake_c3(*args, **kwargs):
        c3_calls.append(args)
        raise AssertionError("C3 should not be called when excess > 2%")

    monkeypatch.setattr(parity, "build_blocks_c1", fake_c1)
    monkeypatch.setattr(parity, "_run_c3_attempt", fake_c3)

    out_path = tmp_path / "out.json"
    _, meta = parity.solve(data, budget=45.0, seed=42, workdir=tmp_path / "work", output_path=out_path)
    assert meta["valid"] is True
    assert meta["n"] == 2
    assert meta["c3_ran"] is False
    assert meta["c1_extended"] is True
    assert c1_rounds == ["r1", "r2"]
    assert c3_calls == []


def test_c1_mode_a_default_sequential_workers_3(tmp_path: Path, monkeypatch):
    """C1 defaults to mode A: sequential blocks with --workers 3 and even time split."""
    assert parity.DEFAULT_C1_MODE == "A"
    data = {
        "L": 600,
        "W": 200,
        "pieces": [{"id": "r0", "quantity": 1, "vertices": _rect(50.0, 40.0)}],
    }
    calls = []

    def fake_make(data_arg, k, seconds, seed, folder, workers=1, warm_doc=None, compress_only=False):
        calls.append({"k": k, "seconds": seconds, "workers": workers, "seed": seed})
        return {"k": k, "length": 50.0 * k, "items": []}

    monkeypatch.setattr(parity, "_make_one_block", fake_make)
    c1_deadline = parity.time.perf_counter() + 40.0
    blocks_by_k, _ = parity.build_blocks_c1(data, [1, 2, 3, 4], c1_deadline, 42, tmp_path, mode="A", round_tag="r1")
    assert [c["k"] for c in calls] == [1, 2, 3, 4]
    assert all(c["workers"] == 3 for c in calls)
    assert sorted(blocks_by_k.keys()) == [1, 2, 3, 4]


