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
    # Budget schedule when I1c=False matches parity.py exactly (105s cap on 120s budget)
    ib_off, hd_off, wd_off, _ = parity_i1.compute_deadlines(0.0, 120.0, use_i1c=False)
    ib_on, hd_on, wd_on, _ = parity_i1.compute_deadlines(0.0, 120.0, use_i1c=True)
    assert math.isclose(ib_off, 105.0) and math.isclose(wd_off, 100.0)
    assert math.isclose(ib_on, 109.0) and math.isclose(wd_on, 106.0) and hd_on <= 110.0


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
