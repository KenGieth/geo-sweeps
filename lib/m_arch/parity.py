"""Parity solver (C1-C4) based on sblocks.py.

C1: Parallel block construction (--workers 1) using the winning Part 1 config (default B; supports B, C, D).
C2: Fast numpy edge-profile block composition (0.25 mm y-slices, +0.525 mm pad => >= 1.02 mm gap),
    0/180 deg block orientation, knapsack block selection + exact DP (M <= 12) or greedy (M > 12),
    with 5 s shapely sliding fallback if profile placement fails checker/margin.
C3: Conditional n+1 compression when excess = L_{n+1}/L - 1 <= 2% (given >= 30 s);
    when excess > 2%, reallocate remaining time to C1 block refinement; try n+2 if >= 15 s left.
C4: Exact polygon geometry on final n+1/n+2 compression (SPARROW_EXACT_GEOM=1 ->
    poly_simpl_tolerance=None and narrow_concavity_cutoff_ratio=None in Sparrow 6186a79).

CLI matches sblocks.py:
  python parity.py --input in.json --output out.json [--budget 105] [--seed 42]
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any

import numpy as np
from shapely.geometry import Point, Polygon

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "m_rot"))
sys.path.insert(0, str(ROOT))
import safety  # noqa: E402
import sblocks as sb  # noqa: E402
import sparrow_tile as st  # noqa: E402
import sparrow_warm as sw  # noqa: E402

core, judge = sw.core, sw.judge

SEP = float(os.environ.get("PARITY_SEP", os.environ.get("SBLOCK_SEP", "1.021")))
SHRINK = float(os.environ.get("SBLOCK_SHRINK", "0.002"))
GROW_EXTRA = float(os.environ.get("SBLOCK_EXTRA", "2.0"))
SLICE_MM = 0.25
PROFILE_PAD_MM = 0.525  # > 0.52 mm to cover round-buffer chord error => >= 1.04 mm true gap
C3_MAX_EXCESS = 0.02
C3_MIN_SECONDS = 30.0
C3_N2_MIN_SECONDS = 15.0
DEFAULT_C1_MODE = "A"

sw.SEP = SEP
sw.APPEND_GAP = 3.0


def _sparrow_exe(for_grow: bool = False) -> str:
    if for_grow:
        for env_key in ("SPARROW_PARITY_EXE", "SPARROW_GROW_EXE", "SPARROW_BLOCK_EXE"):
            val = os.environ.get(env_key)
            if val and Path(val).exists():
                return val
    else:
        for env_key in ("SPARROW_PARITY_EXE", "SPARROW_BLOCK_EXE", "SPARROW_GROW_EXE"):
            val = os.environ.get(env_key)
            if val and Path(val).exists():
                return val
    return str(sw.EXE)


def atomic_write_json(path: Path | None, obj: dict[str, Any]) -> None:
    """Atomically write JSON output so a valid incumbent always survives any deadline kill."""
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    data_str = json.dumps(obj, allow_nan=False, separators=(",", ":"))
    with tmp.open("w", encoding="utf-8") as f:
        f.write(data_str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def check_with_margin(data: dict[str, Any], output: dict[str, Any], required_margin: float = 1.0001) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Run unchanged checker and margin audit (>= 1.0001 mm)."""
    try:
        verdict = judge(data, output)
        if not verdict.get("valid"):
            return False, verdict, {"checker_valid": False, "margin_ok": False}
        audit = safety.margin_audit(data, output, required=required_margin)
        ok = bool(verdict["valid"] and audit.get("margin_ok"))
        return ok, verdict, audit
    except Exception as exc:  # noqa: BLE001
        return False, {"valid": False, "n": 0, "errors": [str(exc)]}, {"checker_valid": False, "margin_ok": False}


def safe_baseline(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Construct a checker-valid, margin-safe baseline quickly (<= 10s phase)."""
    old_gap, old_safe = core.GAP, core.SAFE_GAP
    try:
        core.GAP = SEP
        core.SAFE_GAP = SEP
        out, _ = core.baseline(data)
        ok, verdict, audit = check_with_margin(data, out)
        if ok:
            return out, verdict, audit
        for mode in (0, 1):
            cand = core.shelf_pack(data, 1, mode)
            if cand is not None:
                ok, verdict, audit = check_with_margin(data, cand)
                if ok:
                    return cand, verdict, audit
    except Exception:  # noqa: BLE001
        pass
    finally:
        core.GAP, core.SAFE_GAP = old_gap, old_safe
    empty = {"placements": []}
    _, verdict, audit = check_with_margin(data, empty)
    return empty, verdict, audit


# ---------------------------------------------------------------------------
# Sparrow subprocess runners with strict per-process deadline enforcement
# ---------------------------------------------------------------------------

def run_sparrow_deadline(
    doc: dict[str, Any],
    folder: Path,
    seconds: float,
    seed: int,
    workers: int = 1,
    target_width: float | None = None,
    shrink_step: float | None = None,
    compress_only: bool = False,
    exact_geom: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Run Sparrow in an isolated folder with strict SIGINT -> SIGKILL deadline enforcement."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "input.json").write_text(json.dumps(doc), encoding="utf-8")

    env = {k: v for k, v in os.environ.items() if not k.startswith("SPARROW_")}
    if target_width is not None:
        env["SPARROW_TARGET_WIDTH"] = repr(float(target_width))
    if shrink_step is not None:
        env["SPARROW_SHRINK_STEP"] = repr(float(shrink_step))
    if exact_geom:
        env["SPARROW_EXACT_GEOM"] = "1"

    exe = _sparrow_exe(for_grow=(target_width is not None))
    run_s = max(1.0, float(seconds))
    if target_width is not None:
        # Target-width grow mode (exploration only, stops immediately once strip_width <= target)
        e_arg = max(1, int(run_s) - 4)
        c_arg = 0
    elif compress_only:
        e_arg = 0
        c_arg = max(1, int(run_s) - 2)
    else:
        # Plain strip minimization (80% explore, 20% compress, reserve 2s for IO/overrun)
        usable = max(2, int(run_s) - 2)
        e_arg = max(1, int(round(0.8 * usable)))
        c_arg = max(1, usable - e_arg)

    cmd = [
        exe,
        "-i",
        "input.json",
        "-e",
        str(e_arg),
        "-c",
        str(c_arg),
        "-s",
        str(int(seed)),
        "--workers",
        str(int(workers)),
    ]

    t0 = time.perf_counter()
    sent_sig = False
    hard_killed = False
    rc: int | str = -1
    with (folder / "process.log").open("w", encoding="utf-8") as logf:
        proc = subprocess.Popen(cmd, cwd=folder, env=env, stdout=logf, stderr=subprocess.STDOUT)
        try:
            proc.wait(timeout=max(0.5, run_s - 1.5))
            rc = int(proc.returncode)
        except subprocess.TimeoutExpired:
            sent_sig = True
            try:
                proc.send_signal(signal.SIGINT)
            except OSError:
                pass
            rem = max(0.2, min(2.0, run_s - (time.perf_counter() - t0)))
            try:
                proc.wait(timeout=rem)
                rc = int(proc.returncode)
            except subprocess.TimeoutExpired:
                hard_killed = True
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
                rc = "timeout"

    inst_name = str(doc.get("name", "kit"))
    out_file = folder / "output" / f"final_{inst_name}.json"
    result = None
    if out_file.exists() and not hard_killed:
        try:
            result = st.unnest(json.loads(out_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            result = None

    info = {
        "cli_seconds": round(time.perf_counter() - t0, 3),
        "returncode": rc,
        "stop_signal_sent": sent_sig,
        "hard_killed": hard_killed,
        "output_exists": out_file.exists(),
        "exact_geom": exact_geom,
    }
    return result, info


def _validate_and_wrap_block(data: dict[str, Any], k: int, res: dict[str, Any] | None) -> dict[str, Any] | None:
    if res is None:
        return None
    try:
        tile, w, h = st.tile_from_result(data, res)
    except Exception:  # noqa: BLE001
        return None
    if h > float(data["W"]) + 1e-6 or w <= 0.0 or not math.isfinite(w):
        return None
    # Verify internal block validity on a widened sheet
    wide = dict(data, L=int(math.ceil(max(float(data["L"]), w + 20.0))))
    doc = st.warm_doc(wide, tile, k)
    out = sb.to_output(wide, doc)
    ok, verdict, _ = check_with_margin(wide, out)
    if not ok or verdict.get("n") != k:
        return None
    return {"k": int(k), "items": tile, "length": float(w), "raw_solution": res}


# ---------------------------------------------------------------------------
# C1: Parallel block construction (modes B, C, D)
# ---------------------------------------------------------------------------

def _make_one_block(
    data: dict[str, Any],
    k: int,
    seconds: float,
    seed: int,
    folder: Path,
    workers: int = 1,
    warm_doc: dict[str, Any] | None = None,
    compress_only: bool = False,
) -> dict[str, Any] | None:
    if seconds < 4.0:
        return None
    doc = warm_doc if warm_doc is not None else sw.instance_doc(data, k)
    res, _ = run_sparrow_deadline(
        doc,
        folder,
        seconds=seconds,
        seed=seed,
        workers=workers,
        compress_only=compress_only,
    )
    return _validate_and_wrap_block(data, k, res)


def build_blocks_c1(
    data: dict[str, Any],
    ks: list[int],
    c1_deadline: float,
    seed: int,
    folder: Path,
    mode: str = DEFAULT_C1_MODE,
    existing_blocks: dict[int, dict[str, Any]] | None = None,
    round_tag: str = "r1",
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Run parallel C1 block building up to c1_deadline, isolating failures per task."""
    best_by_k: dict[int, dict[str, Any]] = dict(existing_blocks or {})
    events: list[dict[str, Any]] = []
    remaining = c1_deadline - time.perf_counter()
    if remaining < 5.0 or not ks:
        return best_by_k, events

    def record(blk: dict[str, Any] | None, k: int, tag: str) -> None:
        if blk is None:
            events.append({"tag": tag, "k": k, "ok": False})
            return
        events.append({"tag": tag, "k": k, "ok": True, "length": round(blk["length"], 2)})
        prev = best_by_k.get(k)
        if prev is None or blk["length"] < prev["length"]:
            best_by_k[k] = blk

    if mode == "A":
        # Sequential blocks k in ks, each --workers 3, evenly splitting remaining Phase 1 time
        seed_off = 0 if round_tag == "r1" else 100
        for idx, k in enumerate(ks):
            left = c1_deadline - time.perf_counter()
            per = left / (len(ks) - idx)
            if per < 4.0:
                break
            warm = best_by_k[k].get("raw_solution") if (round_tag != "r1" and k in best_by_k) else None
            try:
                blk = _make_one_block(
                    data,
                    k,
                    per,
                    seed + seed_off + idx,
                    folder / f"c1_{round_tag}_A_k{k}",
                    workers=3,
                    warm_doc=warm,
                )
                record(blk, k, f"{round_tag}_A")
            except Exception:  # noqa: BLE001
                record(None, k, f"{round_tag}_A")

    elif mode == "B":
        # Parallel --workers 1, max 3 concurrent processes on 3 CPUs
        if len(ks) <= 3:
            with ThreadPoolExecutor(max_workers=3) as pool:
                futs = {
                    pool.submit(
                        _make_one_block,
                        data,
                        k,
                        max(4.0, c1_deadline - time.perf_counter()),
                        seed + 100 * (0 if round_tag == "r1" else 1) + k,
                        folder / f"c1_{round_tag}_B_k{k}",
                        1,
                        best_by_k[k].get("raw_solution") if (round_tag != "r1" and k in best_by_k) else None,
                    ): k
                    for k in ks
                }
                for fut in as_completed(futs):
                    k = futs[fut]
                    try:
                        record(fut.result(), k, f"{round_tag}_B")
                    except Exception:  # noqa: BLE001
                        record(None, k, f"{round_tag}_B")
        else:
            # 4 values (k=1,2,3,4) on 3 CPUs:
            # Slot 1 runs k=1 fast (~22% of budget, capped 12s) then k=2 for remainder;
            # Slots 2 & 3 run k=3 and k=4 for the full budget!
            k_small, k_mid, k_hi1, k_hi2 = ks[0], ks[1], ks[2], ks[3]
            t_small = min(12.0, max(5.0, remaining * 0.22))
            seed_off = 0 if round_tag == "r1" else 100

            def slot1() -> list[tuple[int, dict[str, Any] | None]]:
                out_list = []
                b1 = _make_one_block(
                    data,
                    k_small,
                    t_small,
                    seed + seed_off + k_small,
                    folder / f"c1_{round_tag}_B_k{k_small}",
                    1,
                    best_by_k[k_small].get("raw_solution") if (round_tag != "r1" and k_small in best_by_k) else None,
                )
                out_list.append((k_small, b1))
                rem2 = c1_deadline - time.perf_counter()
                if rem2 >= 5.0:
                    b2 = _make_one_block(
                        data,
                        k_mid,
                        rem2,
                        seed + seed_off + k_mid,
                        folder / f"c1_{round_tag}_B_k{k_mid}",
                        1,
                        best_by_k[k_mid].get("raw_solution") if (round_tag != "r1" and k_mid in best_by_k) else None,
                    )
                    out_list.append((k_mid, b2))
                return out_list

            with ThreadPoolExecutor(max_workers=3) as pool:
                f1 = pool.submit(slot1)
                f2 = pool.submit(
                    _make_one_block,
                    data,
                    k_hi1,
                    max(4.0, c1_deadline - time.perf_counter()),
                    seed + seed_off + k_hi1,
                    folder / f"c1_{round_tag}_B_k{k_hi1}",
                    1,
                    best_by_k[k_hi1].get("raw_solution") if (round_tag != "r1" and k_hi1 in best_by_k) else None,
                )
                f3 = pool.submit(
                    _make_one_block,
                    data,
                    k_hi2,
                    max(4.0, c1_deadline - time.perf_counter()),
                    seed + seed_off + k_hi2,
                    folder / f"c1_{round_tag}_B_k{k_hi2}",
                    1,
                    best_by_k[k_hi2].get("raw_solution") if (round_tag != "r1" and k_hi2 in best_by_k) else None,
                )
                for k_done, blk in f1.result():
                    record(blk, k_done, f"{round_tag}_B")
                for fut, k_val in ((f2, k_hi1), (f3, k_hi2)):
                    try:
                        record(fut.result(), k_val, f"{round_tag}_B")
                    except Exception:  # noqa: BLE001
                        record(None, k_val, f"{round_tag}_B")

    elif mode == "C":
        # Multi-seed parallel (--workers 1, 3 concurrent), keep best per k
        n_seeds = 3 if remaining >= 35.0 else 2
        tasks = [(k, seed + (0 if round_tag == "r1" else 200) + k + 10 * s_idx, s_idx) for s_idx in range(n_seeds) for k in ks]
        n_waves = math.ceil(len(tasks) / 3.0)
        per_task = max(5.0, (remaining - 2.0) / max(1, n_waves))
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {}
            for k, sd, s_idx in tasks:
                if c1_deadline - time.perf_counter() < 4.5:
                    break
                futs[
                    pool.submit(
                        _make_one_block,
                        data,
                        k,
                        min(per_task, max(4.0, c1_deadline - time.perf_counter())),
                        sd,
                        folder / f"c1_{round_tag}_C_k{k}_s{s_idx}",
                        1,
                    )
                ] = k
            for fut in as_completed(futs):
                k = futs[fut]
                try:
                    record(fut.result(), k, f"{round_tag}_C")
                except Exception:  # noqa: BLE001
                    record(None, k, f"{round_tag}_C")

    elif mode == "D":
        # Lottery stage 1 (short runs, 3 parallel --workers 1) + Stage 2 compress-only on top 3
        stage2_reserve = min(15.0, max(8.0, remaining * 0.25))
        stage1_budget = max(8.0, remaining - stage2_reserve)
        per_s1 = 8.0
        n_waves = max(1, int(stage1_budget // per_s1))
        n_tasks = n_waves * 3
        tasks = []
        for idx in range(n_tasks):
            k = ks[idx % len(ks)]
            s_idx = idx // len(ks)
            sd = seed + (0 if round_tag == "r1" else 300) + k + 10 * s_idx
            tasks.append((k, sd, idx))

        s1_blocks: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {
                pool.submit(
                    _make_one_block,
                    data,
                    k,
                    per_s1,
                    sd,
                    folder / f"c1_{round_tag}_D1_i{idx}_k{k}",
                    1,
                ): (k, sd)
                for k, sd, idx in tasks
            }
            for fut in as_completed(futs):
                k, sd = futs[fut]
                try:
                    blk = fut.result()
                    record(blk, k, f"{round_tag}_D1")
                    if blk is not None:
                        blk_copy = dict(blk, _seed=sd)
                        s1_blocks.append(blk_copy)
                except Exception:  # noqa: BLE001
                    record(None, k, f"{round_tag}_D1")

        # Stage 2: top 3 by length / k, compress-only in parallel
        s1_blocks.sort(key=lambda b: b["length"] / b["k"])
        top3 = s1_blocks[:3]
        rem2 = c1_deadline - time.perf_counter()
        if top3 and rem2 >= 5.0:
            with ThreadPoolExecutor(max_workers=3) as pool:
                futs = {}
                for r_idx, cand in enumerate(top3):
                    warm = json.loads(json.dumps(cand["raw_solution"]))
                    warm["name"] = "kit"
                    futs[
                        pool.submit(
                            _make_one_block,
                            data,
                            cand["k"],
                            rem2,
                            int(cand["_seed"]) + 1000,
                            folder / f"c1_{round_tag}_D2_r{r_idx}_k{cand['k']}",
                            1,
                            warm,
                            True,
                        )
                    ] = cand["k"]
                for fut in as_completed(futs):
                    k = futs[fut]
                    try:
                        record(fut.result(), k, f"{round_tag}_D2")
                    except Exception:  # noqa: BLE001
                        record(None, k, f"{round_tag}_D2")
    else:
        raise ValueError(f"Unsupported C1 mode: {mode}")

    return best_by_k, events


# ---------------------------------------------------------------------------
# C2: Numpy edge-profile block composition (0.25 mm slices, 0/180, DP/greedy)
# ---------------------------------------------------------------------------

def _polygon_profile_into(
    coords: np.ndarray,
    slice_mm: float,
    left: np.ndarray,
    right: np.ndarray,
) -> None:
    """Update exact per-slice [min_x, max_x] arrays for one closed polygon ring."""
    n_slices = left.size
    xs = coords[:, 0]
    ys = coords[:, 1]

    # 1. Vertices
    v_idx = np.clip(np.floor(ys / slice_mm).astype(np.int64), 0, n_slices - 1)
    np.minimum.at(left, v_idx, xs)
    np.maximum.at(right, v_idx, xs)

    # 2. Exact edge crossings of horizontal slice boundaries y = s * slice_mm
    x0, y0 = xs[:-1], ys[:-1]
    x1, y1 = xs[1:], ys[1:]
    dy = y1 - y0
    non_horiz = np.abs(dy) > 1e-12
    if not np.any(non_horiz):
        return

    x0 = x0[non_horiz]
    y0 = y0[non_horiz]
    x1 = x1[non_horiz]
    y1 = y1[non_horiz]
    dy = dy[non_horiz]
    dx = x1 - x0

    y_lo = np.minimum(y0, y1)
    y_hi = np.maximum(y0, y1)
    s_start = np.maximum(1, np.floor(y_lo / slice_mm).astype(np.int64) + 1)
    s_end = np.minimum(n_slices - 1, np.ceil(y_hi / slice_mm).astype(np.int64) - 1)
    counts = s_end - s_start + 1
    active = counts > 0
    if not np.any(active):
        return

    x0_a = x0[active]
    y0_a = y0[active]
    dx_a = dx[active]
    dy_a = dy[active]
    s_start_a = s_start[active]
    counts_a = counts[active]

    # Vectorized expansion of all (edge, slice_boundary) intersections
    total = int(np.sum(counts_a))
    edge_ids = np.repeat(np.arange(x0_a.size, dtype=np.int64), counts_a)
    cum = np.cumsum(counts_a)
    offsets = np.arange(total, dtype=np.int64) - np.repeat(cum - counts_a, counts_a)
    s_bound = s_start_a[edge_ids] + offsets
    y_bound = s_bound.astype(np.float64) * slice_mm
    t = (y_bound - y0_a[edge_ids]) / dy_a[edge_ids]
    x_bound = x0_a[edge_ids] + t * dx_a[edge_ids]

    # Boundary y = s * slice_mm belongs to both slice (s - 1) and slice s
    np.minimum.at(left, s_bound - 1, x_bound)
    np.maximum.at(right, s_bound - 1, x_bound)
    np.minimum.at(left, s_bound, x_bound)
    np.maximum.at(right, s_bound, x_bound)


def compute_block_profile(
    data: dict[str, Any],
    block: dict[str, Any],
    slice_mm: float = SLICE_MM,
    pad_mm: float = PROFILE_PAD_MM,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute exact (left_profile, right_profile) on y-slices after inflating each piece by pad_mm."""
    strip_h = float(data["W"])
    n_slices = int(math.ceil(strip_h / slice_mm))
    left = np.full(n_slices, np.inf, dtype=np.float64)
    right = np.full(n_slices, -np.inf, dtype=np.float64)

    for it in block["items"]:
        geom = sb.shape_at(data, it)
        inflated = geom.buffer(pad_mm, quad_segs=8)
        geoms = list(inflated.geoms) if hasattr(inflated, "geoms") else [inflated]
        for g in geoms:
            coords = np.asarray(g.exterior.coords, dtype=np.float64)
            if coords.shape[0] >= 2:
                _polygon_profile_into(coords, slice_mm, left, right)

    return left, right


def rotate_block_180(data: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    """Rotate a normalized block 180 deg around its center (length/2, W/2), staying inside [0, length] x [0, W]."""
    w = float(block["length"])
    strip_h = float(data["W"])
    pieces = data["pieces"]
    rot_items = []
    for it in block["items"]:
        iid = int(it["item_id"])
        tr = it["transformation"]
        tx, ty = float(tr["translation"][0]), float(tr["translation"][1])
        if "radius" in pieces[iid]:
            new_rot = 0.0
        else:
            new_rot = (float(tr["rotation"]) + 180.0) % 360.0
        rot_items.append(
            {
                "item_id": iid,
                "transformation": {
                    "rotation": new_rot,
                    "translation": [w - tx, strip_h - ty],
                },
            }
        )
    return {"k": int(block["k"]), "items": rot_items, "length": w}


def flipped_profile_180(left: np.ndarray, right: np.ndarray, length: float) -> tuple[np.ndarray, np.ndarray]:
    """Exact profile of a block rotated 180 deg around (length/2, W/2)."""
    return (float(length) - right[::-1], float(length) - left[::-1])


def pairwise_shift(right_p: np.ndarray, left_q: np.ndarray) -> float:
    """Minimum x-shift of Q relative to P so inflated Q lies strictly right of inflated P on every slice."""
    both = np.isfinite(right_p) & np.isfinite(left_q)
    if not np.any(both):
        return 0.0
    return float(np.max(right_p[both] - left_q[both]))


def _prepare_block_variants(
    data: dict[str, Any],
    blocks: list[dict[str, Any]],
    slice_mm: float = SLICE_MM,
    pad_mm: float = PROFILE_PAD_MM,
) -> list[dict[str, Any]]:
    """Precompute 0-deg and 180-deg blocks and edge profiles for each distinct block type."""
    variants = []
    for b in blocks:
        l0, r0 = compute_block_profile(data, b, slice_mm=slice_mm, pad_mm=pad_mm)
        b180 = rotate_block_180(data, b)
        l180, r180 = compute_block_profile(data, b180, slice_mm=slice_mm, pad_mm=pad_mm)
        variants.append(
            {
                "k": int(b["k"]),
                "length": float(b["length"]),
                "blocks": (b, b180),
                "left": (l0, l180),
                "right": (r0, r180),
            }
        )
    return variants


def optimize_order_and_orient(
    type_counts: list[int],
    variants: list[dict[str, Any]],
) -> list[tuple[int, int]]:
    """Choose block order and 0/180 orientation minimizing total strip length.

    Uses exact DP over multiset counts when total blocks M <= 12, and greedy
    cumulative-profile placement when M > 12.
    Returns list of (type_idx, orient_idx) where orient_idx in {0, 1}.
    """
    total_m = sum(type_counts)
    if total_m == 0:
        return []
    n_types = len(variants)
    if total_m == 1:
        t0 = next(i for i, c in enumerate(type_counts) if c > 0)
        return [(t0, 0)]

    # Precompute pairwise shift matrix S[(t1, o1), (t2, o2)]
    n_states = n_types * 2
    shift_mat = np.zeros((n_states, n_states), dtype=np.float64)
    lengths = np.zeros(n_states, dtype=np.float64)
    for t1 in range(n_types):
        for o1 in (0, 1):
            u = 2 * t1 + o1
            lengths[u] = variants[t1]["length"]
            for t2 in range(n_types):
                for o2 in (0, 1):
                    v = 2 * t2 + o2
                    shift_mat[u, v] = max(0.0, pairwise_shift(variants[t1]["right"][o1], variants[t2]["left"][o2]))

    if total_m <= 12:
        # Exact multiset DP: state = (remaining_or_used_counts_tuple, last_u) -> min start_x of last block
        # Total length when ending at last_u is start_x(last_u) + length(last_u).
        target_tuple = tuple(type_counts)
        dp: dict[tuple[tuple[int, ...], int], float] = {}
        parent: dict[tuple[tuple[int, ...], int], tuple[tuple[int, ...], int] | None] = {}

        # Base layer: place 1st block at x = 0.0
        for t in range(n_types):
            if type_counts[t] == 0:
                continue
            used = tuple(1 if i == t else 0 for i in range(n_types))
            for o in (0, 1):
                u = 2 * t + o
                dp[(used, u)] = 0.0
                parent[(used, u)] = None

        # Layer by layer from 1 to total_m - 1
        current_layer: dict[tuple[tuple[int, ...], int], float] = dict(dp)
        for _step in range(1, total_m):
            next_layer: dict[tuple[tuple[int, ...], int], float] = {}
            for (used, u), cost_u in current_layer.items():
                for t_next in range(n_types):
                    if used[t_next] >= target_tuple[t_next]:
                        continue
                    new_used = used[:t_next] + (used[t_next] + 1,) + used[t_next + 1 :]
                    for o_next in (0, 1):
                        v = 2 * t_next + o_next
                        new_cost = cost_u + float(shift_mat[u, v])
                        key = (new_used, v)
                        prev_cost = next_layer.get(key)
                        if prev_cost is None or new_cost < prev_cost:
                            next_layer[key] = new_cost
                            parent[key] = (used, u)
            current_layer = next_layer

        best_key = min(current_layer.keys(), key=lambda key: current_layer[key] + float(lengths[key[1]]))
        seq_rev: list[tuple[int, int]] = []
        cur: tuple[tuple[int, ...], int] | None = best_key
        while cur is not None:
            u = cur[1]
            seq_rev.append((u // 2, u % 2))
            cur = parent[cur]
        seq_rev.reverse()
        return seq_rev

    # M > 12: greedy cumulative-profile placement trying each distinct starting (type, orient)
    best_seq: list[tuple[int, int]] | None = None
    best_total_len = math.inf
    avail_types = [t for t in range(n_types) if type_counts[t] > 0]

    for start_t in avail_types:
        for start_o in (0, 1):
            rem = list(type_counts)
            rem[start_t] -= 1
            seq = [(start_t, start_o)]
            cum_right = variants[start_t]["right"][start_o].copy()
            cur_end = variants[start_t]["length"]

            for _ in range(total_m - 1):
                best_cand = None
                best_score = (math.inf, math.inf)
                for t in avail_types:
                    if rem[t] <= 0:
                        continue
                    for o in (0, 1):
                        dx = max(0.0, pairwise_shift(cum_right, variants[t]["left"][o]))
                        new_end = max(cur_end, dx + variants[t]["length"])
                        # Minimize incremental extension, then dx
                        score = (new_end - cur_end, dx)
                        if score < best_score:
                            best_score = score
                            best_cand = (t, o, dx, new_end)
                assert best_cand is not None
                t_c, o_c, dx_c, end_c = best_cand
                rem[t_c] -= 1
                seq.append((t_c, o_c))
                cum_right = np.maximum(cum_right, variants[t_c]["right"][o_c] + dx_c)
                cur_end = end_c

            if cur_end < best_total_len:
                best_total_len = cur_end
                best_seq = seq

    assert best_seq is not None
    return best_seq


def place_profile_sequence(
    data: dict[str, Any],
    order_seq: list[tuple[int, int]],
    variants: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float]:
    """Place an ordered sequence of (type_idx, orient_idx) using exact cumulative right profile."""
    if not order_seq:
        return [], 0.0

    placed: list[dict[str, Any]] = []
    cum_right: np.ndarray | None = None
    max_extent = 0.0

    for t_idx, o_idx in order_seq:
        v = variants[t_idx]
        blk = v["blocks"][o_idx]
        l_prof = v["left"][o_idx]
        r_prof = v["right"][o_idx]
        if cum_right is None:
            dx = 0.0
            cum_right = r_prof.copy()
        else:
            dx = max(0.0, pairwise_shift(cum_right, l_prof))
            cum_right = np.maximum(cum_right, r_prof + dx)

        for it in blk["items"]:
            tr = it["transformation"]
            placed.append(
                {
                    "item_id": int(it["item_id"]),
                    "transformation": {
                        "rotation": float(tr["rotation"]),
                        "translation": [float(tr["translation"][0]) + dx, float(tr["translation"][1])],
                    },
                }
            )
        max_extent = max(max_extent, dx + float(v["length"]))

    # Compute exact geometric x extent of placed pieces
    min_x = math.inf
    max_x = -math.inf
    pieces = data["pieces"]
    for it in placed:
        p = pieces[it["item_id"]]
        tr = it["transformation"]
        if "radius" in p:
            cx, r = float(tr["translation"][0]), float(p["radius"])
            min_x = min(min_x, cx - r)
            max_x = max(max_x, cx + r)
        else:
            pts = core.transform(p["vertices"], tr["rotation"], tr["translation"])
            min_x = min(min_x, float(np.min(pts[:, 0])))
            max_x = max(max_x, float(np.max(pts[:, 0])))

    if math.isfinite(min_x) and min_x < 0.0:
        shift = -min_x
        for it in placed:
            it["transformation"]["translation"][0] += shift
        max_x += shift
        min_x = 0.0

    exact_len = float(max_x - min_x) if (math.isfinite(min_x) and math.isfinite(max_x)) else float(max_extent)
    return placed, exact_len


def _knapsack_counts(data: dict[str, Any], blocks: list[dict[str, Any]], target_n: int | None = None) -> list[int] | None:
    """Return block counts per type using sblocks knapsack (max kits or exact target_n)."""
    if target_n is None:
        seq = sb.compose(data, blocks)
    else:
        seq = sb.compose_exact(blocks, target_n)
    if not seq:
        return None
    counts = [0] * len(blocks)
    id_map = {id(b): i for i, b in enumerate(blocks)}
    for b in seq:
        counts[id_map[id(b)]] += 1
    return counts


def compose_blocks_c2(
    data: dict[str, Any],
    blocks: list[dict[str, Any]],
    variants: list[dict[str, Any]],
    target_n: int | None = None,
    fallback_budget: float = 5.0,
    deadline: float | None = None,
) -> tuple[list[dict[str, Any]] | None, float, int, str]:
    """Compose blocks using C2 numpy edge-profile, falling back to 5s shapely slide if invalid.

    Returns (placed_items, length, n_kits, method_used).
    """
    counts = _knapsack_counts(data, blocks, target_n=target_n)
    if counts is None:
        return None, math.inf, 0, "none"

    n_kits = sum(c * blocks[i]["k"] for i, c in enumerate(counts))
    order_seq = optimize_order_and_orient(counts, variants)
    placed, length = place_profile_sequence(data, order_seq, variants)

    # Verify via unchanged checker + margin audit (on widened sheet if target_n exceeds L)
    check_L = float(data["L"]) if target_n is None else max(float(data["L"]), math.ceil(length + 10.0))
    check_data = data if check_L == float(data["L"]) else dict(data, L=int(check_L))
    doc = st.warm_doc(check_data, placed, n_kits)
    out = sb.to_output(check_data, doc)
    ok, verdict, _ = check_with_margin(check_data, out)
    if ok and verdict.get("n") == n_kits:
        return placed, length, n_kits, "profile"

    # Fallback: legacy shapely sliding capped strictly at fallback_budget (5s)
    seq = []
    for i, c in enumerate(counts):
        seq.extend([blocks[i]] * c)
    seq.sort(key=lambda b: -b["length"])
    now = time.perf_counter()
    slide_lim = now + fallback_budget
    if deadline is not None:
        slide_lim = min(slide_lim, deadline)
    placed_fb = sb.place_blocks(data, seq, slide_lim, extra=0.01)
    doc_fb = st.warm_doc(check_data, placed_fb, n_kits)
    fb_len = float(sw.extents(check_data, doc_fb))
    out_fb = sb.to_output(check_data, doc_fb)
    ok_fb, verdict_fb, _ = check_with_margin(check_data, out_fb)
    if ok_fb and verdict_fb.get("n") == n_kits:
        return placed_fb, fb_len, n_kits, "shapely_fallback"

    return None, math.inf, 0, "failed"


# ---------------------------------------------------------------------------
# C3: Conditional n+1 (and n+2) compression with C4 exact geometry
# ---------------------------------------------------------------------------

def should_run_c3(strip_length: float, sheet_length: float, max_excess: float = C3_MAX_EXCESS) -> tuple[bool, float]:
    """Return (should_compress, excess) where excess = strip_length / sheet_length - 1."""
    if not math.isfinite(strip_length) or sheet_length <= 0.0:
        return False, math.inf
    excess = float(strip_length) / float(sheet_length) - 1.0
    return (excess <= max_excess + 1e-12), excess


def _run_c3_attempt(
    data: dict[str, Any],
    blocks: list[dict[str, Any]],
    variants: list[dict[str, Any]],
    target_n: int,
    seconds: float,
    seed: int,
    folder: Path,
    deadline: float,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Prepare n+1 strip via C2 profile and compress to L with C4 exact geometry."""
    L = float(data["L"])
    placed, length, n_kits, c2_method = compose_blocks_c2(
        data, blocks, variants, target_n=target_n, fallback_budget=3.0, deadline=deadline
    )
    if placed is None or n_kits != target_n:
        return None, {"target": target_n, "ran": False, "reason": "cannot_compose_target"}

    run_ok, excess = should_run_c3(length, L)
    event: dict[str, Any] = {
        "target": target_n,
        "start_width": round(length, 3),
        "excess": round(excess, 6),
        "c2_method": c2_method,
        "ran": False,
        "exact_geom": True,
    }

    # If profile composition ALREADY fits within L, no Sparrow call needed!
    if length <= L + 1e-6:
        sdoc = st.warm_doc(data, placed, target_n)
        out = sb.to_output(data, sdoc)
        ok, verdict, _ = check_with_margin(data, out)
        if ok and verdict.get("n") == target_n:
            event.update(ran=False, direct_profile_fit=True, fit=True, valid=True, n=target_n)
            return out, event

    if not run_ok:
        event["reason"] = f"excess>{C3_MAX_EXCESS:.2%}"
        return None, event

    sdoc = st.warm_doc(data, placed, target_n)
    res, info = run_sparrow_deadline(
        sdoc,
        folder,
        seconds=seconds,
        seed=seed,
        workers=3,
        target_width=L,
        shrink_step=SHRINK,
        exact_geom=True,
    )
    event["ran"] = True
    event.update(info)
    if res is None:
        event.update(fit=False, end_width=None)
        return None, event

    end_w = float(res["solution"]["strip_width"])
    event["end_width"] = round(end_w, 3)
    if end_w > L + 1e-6:
        event["fit"] = False
        return None, event

    out = sb.to_output(data, res)
    ok, verdict, _ = check_with_margin(data, out)
    event.update(fit=True, valid=ok, n=int(verdict.get("n", 0)))
    if ok and verdict.get("n", 0) >= target_n:
        return out, event
    return None, event


# ---------------------------------------------------------------------------
# Full parity.py solve pipeline
# ---------------------------------------------------------------------------

def solve(
    data: dict[str, Any],
    budget: float = 105.0,
    seed: int = 42,
    workdir: Path | str | None = None,
    output_path: Path | str | None = None,
    c1_mode: str = DEFAULT_C1_MODE,
    max_pieces: int = 96,
) -> tuple[dict[str, Any], dict[str, Any]]:
    start = time.perf_counter()
    # Hard safety cap: internal budget <= 105s (keeping wall <= 110s under 120s hard limit)
    internal_budget = min(105.0, float(budget) - 2.0) if float(budget) > 105.0 else float(budget)
    final_reserve = 5.0
    hard_deadline = start + internal_budget
    work_deadline = hard_deadline - final_reserve

    folder = Path(workdir or "work")
    folder.mkdir(parents=True, exist_ok=True)
    out_p = Path(output_path) if output_path is not None else None

    timings: dict[str, float] = {}
    log: dict[str, Any] = {"c1_mode": c1_mode, "c4_exact_geom": True}

    # 1. Phase 0 -> <= 10s: safe baseline + immediate atomic write
    t_base0 = time.perf_counter()
    best, best_v, best_audit = safe_baseline(data)
    best_n = int(best_v.get("n", 0))
    src = "baseline"
    atomic_write_json(out_p, best)
    timings["baseline_s"] = round(time.perf_counter() - t_base0, 3)
    log["baseline"] = {"n": best_n, "valid": bool(best_v.get("valid")), "margin_ok": bool(best_audit.get("margin_ok"))}

    def update_incumbent(cand: dict[str, Any], cand_src: str) -> bool:
        nonlocal best, best_v, best_audit, best_n, src
        ok, v, aud = check_with_margin(data, cand)
        if ok and int(v.get("n", 0)) > best_n:
            best, best_v, best_audit = cand, v, aud
            best_n = int(v["n"])
            src = cand_src
            atomic_write_json(out_p, best)
            return True
        return False

    # Compute candidate k values (k = 1..4)
    npk = sum(int(p["quantity"]) for p in data["pieces"])
    ub = math.floor(float(data["L"]) * float(data["W"]) / core.kit_area(data))
    ks = [k for k in range(1, 5) if k * npk <= max_pieces and k <= ub] or [1]
    log["ks"] = ks

    # 2. Phase C1 (~60s mark for 105s budget, leaving >= 35s for C2 + C3 + 5s final)
    c3_reserve = C3_MIN_SECONDS if internal_budget >= 80.0 else internal_budget * 0.35
    c1_target_end = min(start + min(60.0, internal_budget * 0.57), work_deadline - c3_reserve - 5.0)
    t_c1_0 = time.perf_counter()
    blocks_by_k: dict[int, dict[str, Any]] = {}
    c1_events: list[dict[str, Any]] = []
    if c1_target_end - t_c1_0 >= 5.0:
        blocks_by_k, ev1 = build_blocks_c1(data, ks, c1_target_end, seed, folder, mode=c1_mode, round_tag="r1")
        c1_events.extend(ev1)
    timings["c1_r1_s"] = round(time.perf_counter() - t_c1_0, 3)

    # 3. Phase C2 (~5s max): edge-profile block composition
    t_c2_0 = time.perf_counter()
    blocks = [blocks_by_k[k] for k in sorted(blocks_by_k)]
    variants: list[dict[str, Any]] = []
    c2_info: dict[str, Any] = {}

    def run_c2_and_adopt(tag: str) -> list[dict[str, Any]]:
        nonlocal blocks, variants
        blocks = [blocks_by_k[k] for k in sorted(blocks_by_k)]
        if not blocks:
            return []
        variants = _prepare_block_variants(data, blocks)
        placed, comp_len, comp_n, method = compose_blocks_c2(
            data, blocks, variants, target_n=None, fallback_budget=5.0, deadline=work_deadline
        )
        c2_info[tag] = {"n": comp_n, "length": round(comp_len, 2) if math.isfinite(comp_len) else None, "method": method}
        if placed is not None and comp_len <= float(data["L"]) + 1e-6:
            doc = st.warm_doc(data, placed, comp_n)
            update_incumbent(sb.to_output(data, doc), "c2_blocks")
        # Also check if profile interlocking directly fits best_n + 1 without Sparrow!
        if best_n + 1 <= ub:
            p_plus, len_plus, n_plus, m_plus = compose_blocks_c2(
                data, blocks, variants, target_n=best_n + 1, fallback_budget=2.0, deadline=work_deadline
            )
            if p_plus is not None and n_plus == best_n + 1 and len_plus <= float(data["L"]) + 1e-6:
                doc_p = st.warm_doc(data, p_plus, n_plus)
                if update_incumbent(sb.to_output(data, doc_p), "c2_profile_plus1"):
                    c2_info[f"{tag}_plus1"] = {"n": n_plus, "length": round(len_plus, 2), "method": m_plus}
        return variants

    if blocks:
        run_c2_and_adopt("r1")
    timings["c2_s"] = round(time.perf_counter() - t_c2_0, 3)
    log["c2"] = c2_info

    # 4. Phase C3 (conditional n+1 with C4 exact geometry; if excess > 2%, reallocate to C1!)
    t_c3_0 = time.perf_counter()
    c3_events: list[dict[str, Any]] = []
    c3_ran = False
    c1_extended = False

    if blocks and best_n + 1 <= ub:
        rem = work_deadline - time.perf_counter()
        # Check excess for best_n + 1
        p_n1, len_n1, n_n1, _ = compose_blocks_c2(
            data, blocks, variants, target_n=best_n + 1, fallback_budget=2.0, deadline=work_deadline
        )
        can_c3, excess_n1 = should_run_c3(len_n1, float(data["L"]))
        log["c3_initial_excess"] = round(excess_n1, 6) if math.isfinite(excess_n1) else None

        if not can_c3 and rem >= 12.0:
            # Spec: if excess > 2%, do NOT run C3; reallocate remaining time to C1!
            c1_extended = True
            t_ext0 = time.perf_counter()
            ext_deadline = work_deadline - 5.0
            blocks_by_k, ev2 = build_blocks_c1(
                data, ks, ext_deadline, seed, folder, mode=c1_mode, existing_blocks=blocks_by_k, round_tag="r2"
            )
            c1_events.extend(ev2)
            timings["c1_r2_s"] = round(time.perf_counter() - t_ext0, 3)
            run_c2_and_adopt("r2")
            c3_events.append(
                {
                    "target": best_n + 1,
                    "ran": False,
                    "reallocated_to_c1": True,
                    "excess": round(excess_n1, 6) if math.isfinite(excess_n1) else None,
                }
            )
        elif can_c3 and rem >= 8.0:
            # Give C3 >= 30s (all remaining work_deadline time; if n+1 fits early, try n+2 if >= 15s left)
            attempt_idx = 0
            while best_n + 1 <= ub:
                rem_now = work_deadline - time.perf_counter()
                min_needed = 8.0 if attempt_idx == 0 else C3_N2_MIN_SECONDS
                if rem_now < min_needed:
                    break
                target = best_n + 1
                out_c3, ev = _run_c3_attempt(
                    data,
                    blocks,
                    variants,
                    target,
                    seconds=rem_now,
                    seed=seed + 500 + attempt_idx,
                    folder=folder / f"c3_{attempt_idx}",
                    deadline=work_deadline,
                )
                c3_events.append(ev)
                if ev.get("ran"):
                    c3_ran = True
                attempt_idx += 1
                if out_c3 is not None and update_incumbent(out_c3, "c3_grow"):
                    continue
                break

    timings["c3_s"] = round(time.perf_counter() - t_c3_0, 3)
    log["c1_events"] = c1_events
    log["c1_extended"] = c1_extended
    log["blocks"] = [
        {"k": b["k"], "length": round(b["length"], 2), "kits_per_m": round(1000.0 * b["k"] / b["length"], 4)}
        for b in blocks
    ]
    log["c3"] = c3_events
    log["c3_ran"] = c3_ran

    # Fallback when baseline + C1 produced 0 kits (e.g. diagonal piece > W at 0/90 deg),
    # matching e2e_solver.py's timed_original_default fallback.
    if not best.get("placements"):
        rem_fb = hard_deadline - time.perf_counter() - 2.0
        if rem_fb > 5.0:
            try:
                import solver_v2 as default_solver  # noqa: E402

                cand_fb, _ = default_solver.solve(
                    data,
                    profile="gap102",
                    budget=rem_fb,
                    seed=seed,
                    workdir=folder / "default_fallback",
                    threads=3,
                    rot_mode="hybrid",
                )
                if update_incumbent(cand_fb, "timed_original_default"):
                    log["default_fallback"] = {"n": best_n}
            except Exception as exc:  # noqa: BLE001
                log["default_fallback_error"] = str(exc)

    # 5. Last 5s: micro-jitter, margin audit, unchanged checker, final atomic write
    t_fin0 = time.perf_counter()
    jitter_info: dict[str, Any] = {"applied": False}
    if src != "baseline" and best.get("placements"):
        try:
            cand_j, jitter_info = safety.micro_jitter(data, best, seed, deadline=hard_deadline - 1.0)
            ok_j, vj, aud_j = check_with_margin(data, cand_j)
            if ok_j and int(vj.get("n", 0)) == best_n:
                best, best_v, best_audit = cand_j, vj, aud_j
        except Exception as exc:  # noqa: BLE001
            jitter_info = {"applied": False, "error": str(exc)}

    ok_final, best_v, best_audit = check_with_margin(data, best)
    if not ok_final:
        best, best_v, best_audit = safe_baseline(data)
        src = "baseline_fallback"
    atomic_write_json(out_p, best)
    timings["final_s"] = round(time.perf_counter() - t_fin0, 3)
    elapsed = time.perf_counter() - start
    timings["total_s"] = round(elapsed, 3)

    meta = dict(
        best_v,
        source=src,
        c1_mode=c1_mode,
        c3_ran=c3_ran,
        c1_extended=c1_extended,
        c4_exact_geom=True,
        timings=timings,
        jitter=jitter_info,
        margin=best_audit,
        elapsed=elapsed,
        log=log,
    )
    return best, meta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--budget", type=float, default=105.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--c1-mode", default=DEFAULT_C1_MODE, choices=["A", "B", "C", "D"])
    parser.add_argument("--max-block-pieces", type=int, default=96)
    args = parser.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    best, meta = solve(
        data,
        budget=args.budget,
        seed=args.seed,
        workdir=out.parent / "work",
        output_path=out,
        c1_mode=args.c1_mode,
        max_pieces=args.max_block_pieces,
    )
    atomic_write_json(out, best)
    out.with_suffix(".metrics.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in meta.items() if k != "log"}, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
