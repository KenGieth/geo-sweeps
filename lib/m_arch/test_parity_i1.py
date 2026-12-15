"""Mandatory unit tests for parity_i1.py (no Sparrow calls)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys

import pytest

M_ARCH = Path(__file__).resolve().parent
sys.path.insert(0, str(M_ARCH.parent / "m_rot"))
sys.path.insert(0, str(M_ARCH))

import parity  # noqa: E402
import parity_i1  # noqa: E402
import safety  # noqa: E402
import sblocks as sb  # noqa: E402
import sparrow_tile as st  # noqa: E402


def _make_rect_case(L: int = 120, W: int = 50, pw: float = 20.0, ph: float = 20.0) -> dict:
    return {
        "L": L,
        "W": W,
        "pieces": [
            {
                "id": "p0",
                "quantity": 1,
                "vertices": [[0.0, 0.0], [pw, 0.0], [pw, ph], [0.0, ph]],
            }
        ],
    }


def _fake_block_solution(k: int, sep: float, padded: bool, strip_h: float, pw: float = 20.0) -> dict:
    """Create a synthetic valid k-kit Sparrow result (optionally padded by +sep)."""
    placed = []
    shift = sep if padded else 0.0
    step = pw + 2.0
    for i in range(k):
        placed.append(
            {
                "item_id": 0,
                "transformation": {"rotation": 0.0, "translation": [i * step + shift, 0.0 + shift]},
            }
        )
    width = (k - 1) * step + pw + (2.0 * sep if padded else 0.0)
    return {
        "name": "kit",
        "min_item_separation": sep,
        "strip_height": strip_h + (2.0 * sep if padded else 0.0),
        "solution": {
            "strip_width": width,
            "layout": {"placed_items": placed},
        },
    }


def test_all_flags_off_matches_parity(monkeypatch, tmp_path):
    """With I1a=I1b=I1c=I1d=False, parity_i1 matches parity.py budget, Sparrow call args, and output."""
    data = _make_rect_case(L=110, W=40, pw=20.0, ph=20.0)
    calls_parity = []
    calls_i1 = []

    def fake_run_parity(doc, folder, seconds, seed, workers=1, target_width=None, shrink_step=None, compress_only=False, exact_geom=False):
        calls_parity.append({
            "strip_height": float(doc["strip_height"]),
            "sep": float(doc.get("min_item_separation", parity.SEP)),
            "workers": workers,
            "target_width": target_width,
            "shrink_step": shrink_step,
            "compress_only": compress_only,
            "exact_geom": exact_geom,
            "tune_params": None,
        })
        if target_width is not None:
            return None, {"returncode": 0, "hard_killed": False, "exact_geom": exact_geom}
        k = int(doc["items"][0]["demand"])
        return _fake_block_solution(k, parity.SEP, padded=False, strip_h=float(data["W"])), {
            "returncode": 0,
            "hard_killed": False,
            "exact_geom": exact_geom,
        }

    def fake_run_i1(doc, folder, seconds, seed, workers=1, target_width=None, shrink_step=None, compress_only=False, exact_geom=False, tune_params=None, compress_io_reserve=2):
        calls_i1.append({
            "strip_height": float(doc["strip_height"]),
            "sep": float(doc.get("min_item_separation", parity.SEP)),
            "workers": workers,
            "target_width": target_width,
            "shrink_step": shrink_step,
            "compress_only": compress_only,
            "exact_geom": exact_geom,
            "tune_params": tune_params,
        })
        if target_width is not None:
            return None, {"returncode": 0, "hard_killed": False, "exact_geom": exact_geom, "tuned": False}
        k = int(doc["items"][0]["demand"])
        return _fake_block_solution(k, parity.SEP, padded=False, strip_h=float(data["W"])), {
            "returncode": 0,
            "hard_killed": False,
            "exact_geom": exact_geom,
            "tuned": False,
        }

    monkeypatch.setattr(parity, "run_sparrow_deadline", fake_run_parity)
    monkeypatch.setattr(parity_i1, "run_sparrow_deadline", fake_run_i1)

    out_p = tmp_path / "p.json"
    out_i = tmp_path / "i.json"
    best_p, meta_p = parity.solve(data, budget=20.0, seed=42, workdir=tmp_path / "wp", output_path=out_p, c1_mode="A")
    best_i, meta_i = parity_i1.solve(
        data,
        budget=20.0,
        seed=42,
        workdir=tmp_path / "wi",
        output_path=out_i,
        c1_mode="A",
        use_i1a=False,
        use_i1b=False,
        use_i1c=False,
        use_i1d=False,
    )

    assert meta_i["n"] == meta_p["n"]
    assert meta_i["valid"] is True and meta_p["valid"] is True
    assert calls_i1 == calls_parity
    # Budget schedule when I1c=False matches parity.py exactly (105s cap on 120s budget);
    # I1c=True enforces C3 hard cap at 103.0s and finalization hard cap at 107.0s.
    ib_off, hd_off, wd_off, _ = parity_i1.compute_deadlines(0.0, 120.0, use_i1c=False)
    ib_on, hd_on, wd_on, c1_on = parity_i1.compute_deadlines(0.0, 120.0, use_i1c=True)
    assert math.isclose(ib_off, 105.0) and math.isclose(wd_off, 100.0)
    assert math.isclose(ib_on, 107.0) and math.isclose(wd_on, 103.0) and math.isclose(hd_on, 107.0)
    assert math.isclose(c1_on, 60.0)


def test_i1b_pad_and_unpad_roundtrip_and_boundary():
    """I1b pads strip_height by +2*sep and shifts by +sep, unpads back within <= 1e-9, and enforces [0, W] bounds."""
    data = {
        "L": 200,
        "W": 60,
        "pieces": [
            {"id": "poly", "quantity": 1, "vertices": [[0.0, 0.0], [20.0, 0.0], [20.0, 15.0], [0.0, 15.0]]},
            {"id": "circ", "quantity": 1, "radius": 8.0},
        ],
    }
    sep = 1.021
    placed = [
        {"item_id": 0, "transformation": {"rotation": 90.0, "translation": [20.0, 0.0]}},
        {"item_id": 1, "transformation": {"rotation": 0.0, "translation": [50.0, 52.0]}},
    ]
    doc = {
        "name": "kit",
        "min_item_separation": sep,
        "strip_height": 60.0,
        "solution": {"strip_width": 80.0, "layout": {"placed_items": placed}},
    }

    padded = parity_i1.pad_doc_warm(doc, sep)
    assert math.isclose(padded["strip_height"], 60.0 + 2.0 * sep, abs_tol=1e-12)
    assert math.isclose(padded["solution"]["strip_width"], 80.0 + 2.0 * sep, abs_tol=1e-12)

    unpadded = parity_i1.unpad_sparrow_result(padded, strip_h=60.0, sep=sep)
    assert unpadded is not None
    assert math.isclose(unpadded["strip_height"], 60.0, abs_tol=1e-12)
    assert math.isclose(unpadded["solution"]["strip_width"], 80.0, abs_tol=1e-12)

    u_items = unpadded["solution"]["layout"]["placed_items"]
    for u, o in zip(u_items, placed):
        assert math.isclose(u["transformation"]["rotation"], o["transformation"]["rotation"], abs_tol=1e-12)
        assert math.isclose(u["transformation"]["translation"][0], o["transformation"]["translation"][0], abs_tol=1e-9)
        assert math.isclose(u["transformation"]["translation"][1], o["transformation"]["translation"][1], abs_tol=1e-9)

    ok_in, min_y, max_y = parity_i1.check_items_within_y_bounds(data, u_items)
    assert ok_in is True
    assert min_y >= -1e-9 and max_y <= 60.0 + 1e-9

    # Out-of-bounds piece must be rejected
    bad_items = [
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [5.0, -0.05]}},
        {"item_id": 1, "transformation": {"rotation": 0.0, "translation": [50.0, 52.0]}},
    ]
    ok_bad, min_yb, _ = parity_i1.check_items_within_y_bounds(data, bad_items)
    assert ok_bad is False and min_yb < 0.0


def test_jitter_enforces_margin_on_1004_gap():
    """Micro-jitter keeps/enforces margin >= 1.0001 mm on a valid layout with 1.004 mm gap."""
    data = {
        "L": 60,
        "W": 30,
        "pieces": [
            {"id": "r0", "quantity": 1, "vertices": [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]]},
        ],
    }
    placed = [
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [5.0, 10.0]}},
        {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [16.004, 10.0]}},
    ]
    sdoc = st.warm_doc(data, placed, 2)
    out = sb.to_output(data, sdoc)
    jittered, jmeta = safety.micro_jitter(data, out, seed=42)
    assert jmeta["applied"] is True
    ok, verdict, audit = parity.check_with_margin(data, jittered, required_margin=1.0001)
    assert ok is True
    assert verdict["valid"] is True and verdict["n"] == 2
    assert audit["margin_ok"] is True
    assert float(audit["minimum_gap_lower_bound_mm"]) >= 1.0001


def test_deadline_exhausted_still_writes_valid_output(monkeypatch, tmp_path):
    """Even when budget expires immediately and Sparrow produces nothing, a valid atomic output exists."""
    data = _make_rect_case(L=100, W=50, pw=20.0, ph=20.0)

    def never_called_or_timeout(*args, **kwargs):
        return None, {"returncode": "timeout", "hard_killed": True, "exact_geom": False}

    monkeypatch.setattr(parity_i1, "run_sparrow_deadline", never_called_or_timeout)
    out_path = tmp_path / "timeout_out.json"
    best, meta = parity_i1.solve(
        data,
        budget=0.5,
        seed=42,
        workdir=tmp_path / "work",
        output_path=out_path,
        use_i1a=True,
        use_i1b=True,
        use_i1c=True,
        use_i1d=True,
    )
    assert out_path.exists()
    written = json.loads(out_path.read_text(encoding="utf-8"))
    ok, verdict, audit = parity.check_with_margin(data, written, required_margin=1.0001)
    assert ok is True
    assert verdict["valid"] is True
    assert audit["margin_ok"] is True
    assert meta["valid"] is True
    assert meta["n"] >= 1


def test_c3_does_not_open_after_103s(monkeypatch, tmp_path):
    """Simulated clock: C3/I1d must NOT launch any Sparrow run when >= 103s (or < 5s left before 103s)."""
    data = _make_rect_case(L=100, W=50, pw=20.0, ph=20.0)
    clock = {"t": 0.0}
    c3_sparrow_calls = []

    def fake_clock():
        return clock["t"]

    def fake_sparrow(doc, folder, seconds, seed, workers=1, target_width=None, shrink_step=None, compress_only=False, exact_geom=False, tune_params=None, compress_io_reserve=2):
        if compress_only or target_width is not None:
            c3_sparrow_calls.append({"t": clock["t"], "seconds": seconds})
            return None, {"returncode": 0, "hard_killed": False}
        # Simulate C1 finishing at t=103.2s (already past 103s hard cap)
        clock["t"] = 103.2
        k = int(doc["items"][0]["demand"])
        return _fake_block_solution(k, parity.SEP, padded=True, strip_h=float(data["W"])), {"returncode": 0, "hard_killed": False}

    monkeypatch.setattr(parity_i1.time, "perf_counter", fake_clock)
    monkeypatch.setattr(parity_i1, "run_sparrow_deadline", fake_sparrow)

    out_path = tmp_path / "c3_cap.json"
    best, meta = parity_i1.solve(
        data,
        budget=120.0,
        seed=42,
        workdir=tmp_path / "work",
        output_path=out_path,
        use_i1a=True,
        use_i1b=True,
        use_i1c=True,
        use_i1d=True,
    )
    assert c3_sparrow_calls == [], f"C3 Sparrow should not open after 103s, got {c3_sparrow_calls}"
    assert meta["c3_ran"] is False
    assert out_path.exists()
    ok, verdict, audit = parity.check_with_margin(data, json.loads(out_path.read_text(encoding="utf-8")), required_margin=1.0001)
    assert ok is True and verdict["valid"] is True and audit["margin_ok"] is True

    # Also verify direct _run_c3_attempt_i1 guard when clock is at 99.0s (< 5s left before 103s)
    clock["t"] = 99.0
    blk = parity._validate_and_wrap_block(data, 1, _fake_block_solution(1, parity.SEP, padded=False, strip_h=float(data["W"])))
    assert blk is not None
    variants = parity._prepare_block_variants(data, [blk])
    cand, ev = parity_i1._run_c3_attempt_i1(
        data,
        [blk],
        variants,
        target_n=meta["n"] + 1,
        seconds=4.0,
        seed=42,
        folder=tmp_path / "c3_direct",
        deadline=103.0,
        final_deadline=107.0,
        use_i1d=True,
        use_i1c=True,
    )
    assert cand is None
    assert ev["ran"] is False
    assert c3_sparrow_calls == []


def test_finalization_past_107s_keeps_previous_valid_output(monkeypatch, tmp_path):
    """Simulated clock: if finalization crosses 107s, discard new candidate and preserve previous valid atomic file."""
    # 3 pieces of width 20.1 with profile gap 1.05 -> ~62.4mm > L=62 (excess ~0.65% <= 2%), so baseline/C2 fit n=2 and C3 tries n=3
    data = _make_rect_case(L=62, W=22, pw=20.1, ph=20.0)
    clock = {"t": 0.0}

    def fake_clock():
        return clock["t"]

    def fake_sparrow(doc, folder, seconds, seed, workers=1, target_width=None, shrink_step=None, compress_only=False, exact_geom=False, tune_params=None, compress_io_reserve=2):
        if compress_only:
            # C3 finishes Sparrow at 107.5s (already past 107.0s finalization deadline!)
            clock["t"] = 107.5
            # Even if Sparrow returns a 3-kit compressed layout, it must be discarded after 107s
            sep = float(doc.get("min_item_separation", parity_i1.I1D_SEP))
            placed = [
                {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [0.0 + sep, 0.0 + sep]}},
                {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [21.11 + sep, 0.0 + sep]}},
                {"item_id": 0, "transformation": {"rotation": 0.0, "translation": [42.22 + sep, 0.0 + sep]}},
            ]
            return {
                "name": "kit",
                "min_item_separation": sep,
                "strip_height": float(data["W"]) + 2.0 * sep,
                "solution": {"strip_width": 62.32 + 2.0 * sep, "layout": {"placed_items": placed}},
            }, {"returncode": 0, "hard_killed": False}
        # C1 finishes at t=50s with a valid 1-kit block
        clock["t"] = 50.0
        k = int(doc["items"][0]["demand"])
        if k == 1:
            return _fake_block_solution(1, parity.SEP, padded=True, strip_h=float(data["W"]), pw=20.1), {"returncode": 0, "hard_killed": False}
        return None, {"returncode": 0, "hard_killed": False}

    monkeypatch.setattr(parity_i1.time, "perf_counter", fake_clock)
    monkeypatch.setattr(parity_i1, "run_sparrow_deadline", fake_sparrow)

    out_path = tmp_path / "final_cap.json"
    best, meta = parity_i1.solve(
        data,
        budget=120.0,
        seed=42,
        workdir=tmp_path / "work",
        output_path=out_path,
        use_i1a=True,
        use_i1b=True,
        use_i1c=True,
        use_i1d=True,
    )
    assert out_path.exists()
    written = json.loads(out_path.read_text(encoding="utf-8"))
    ok, verdict, audit = parity.check_with_margin(data, written, required_margin=1.0001)
    assert ok is True and verdict["valid"] is True and audit["margin_ok"] is True
    # New C3 3-kit candidate finished past 107s must be discarded, preserving previous 2-kit incumbent!
    assert verdict["n"] == 2
    assert meta["n"] == 2
    assert any(ev.get("reason") == "final_deadline_exceeded" for ev in meta["log"]["c3"])
