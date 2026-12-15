"""Parity I1 solver: parity.py + 4 individually toggleable changes (I1a, I1b, I1c, I1d).

Does NOT modify parity.py, solver/, checker/, or safety.py.

Flags (all ON by default, individually toggleable via kwargs or CLI --[no-]i1a..d):
- I1a: STEP3 tuned Sparrow parameters (e2e26/tune_configs/selected.json) applied ONLY to C1 block building.
- I1b: Pad strip_height = W + 2*sep (and warm items by +sep) during C1 block building, unpad by -sep on readback,
       verify all pieces lie within [0, W] via unchanged checker + margin >= 1.0001 mm.
- I1c: Full-budget utilization targeting ~105s wall (internal_budget <= 109s, final_reserve=3s, hard cap <= 110s),
       giving all extra seconds to C3 compression while preserving early atomic output writes.
- I1d: New C3 compression using the Part A winner (V2p-s1005: compress-only -e 0, pad_warm, min_item_separation=1.005,
       micro-jitter when gap < 1.0001 mm), keeping excess <= 2% trigger and using all remaining time.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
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

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT))
import parity  # noqa: E402
import safety  # noqa: E402
import sblocks as sb  # noqa: E402
import sparrow_tile as st  # noqa: E402
import sparrow_warm as sw  # noqa: E402

core, judge = sw.core, sw.judge

SEP = parity.SEP
SHRINK = parity.SHRINK
C3_MAX_EXCESS = parity.C3_MAX_EXCESS
C3_MIN_SECONDS = parity.C3_MIN_SECONDS
C3_N2_MIN_SECONDS = parity.C3_N2_MIN_SECONDS
DEFAULT_C1_MODE = parity.DEFAULT_C1_MODE
I1D_SEP = 1.005
C3_HARD_END_S = 103.0
C3_MIN_RUN_S = 5.0
FINAL_HARD_END_S = 107.0

# Exact STEP3 selected parameter set (e2e26/tune_configs/selected.json, sha256 d392e806...)
STEP3_TUNE_PARAMS: dict[str, int | float] = {
    "expl_patience": 200,
    "expl_strikes": 3,
    "expl_samples": 50,
    "expl_focused": 45,
    "expl_descents": 3,
    "cmpr_patience": 45,
    "cmpr_strikes": 5,
    "cmpr_samples": 50,
    "cmpr_focused": 25,
    "cmpr_descents": 3,
    "shrink_step": 0.001,
    "cmpr_shrink_max": 0.00188030155,
    "cmpr_shrink_min": 1e-05,
    "pool_stddev": 0.25,
    "large_cutoff": 0.75,
    "poles0": 64,
    "poles1": 16,
    "poles2": 8,
    "pole_area": 0.5,
    "proxy_epsilon": 0.005,
    "gls_max_inc": 1.60227785,
    "gls_min_inc": 1.1149717,
    "gls_decay": 0.95,
}


def _sparrow_exe(for_grow: bool = False) -> str:
    if for_grow:
        for env_key in ("SPARROW_I1_EXE", "SPARROW_PARITY_EXE", "SPARROW_GROW_EXE", "SPARROW_BLOCK_EXE"):
            val = os.environ.get(env_key)
            if val and Path(val).exists():
                return val
    else:
        for env_key in ("SPARROW_I1_EXE", "SPARROW_PARITY_EXE", "SPARROW_BLOCK_EXE", "SPARROW_GROW_EXE"):
            val = os.environ.get(env_key)
            if val and Path(val).exists():
                return val
    return str(ROOT / "bin" / "sparrow_i1")


# ---------------------------------------------------------------------------
# I1b & I1d padding / unpadding helpers (pure geometry, no Sparrow call)
# ---------------------------------------------------------------------------

def pad_doc_warm(doc: dict[str, Any], sep: float) -> dict[str, Any]:
    """Expand strip_height by +2*sep and (if solution exists) shift items by (+sep, +sep) and strip_width by +2*sep."""
    out = copy.deepcopy(doc)
    s = float(sep)
    if "strip_height" in out:
        out["strip_height"] = float(out["strip_height"]) + 2.0 * s
    sol = out.get("solution")
    if isinstance(sol, dict):
        if "strip_width" in sol:
            sol["strip_width"] = float(sol["strip_width"]) + 2.0 * s
        layout = sol.get("layout")
        if isinstance(layout, dict) and isinstance(layout.get("placed_items"), list):
            for item in layout["placed_items"]:
                tr = item["transformation"]["translation"]
                tr[0] = float(tr[0]) + s
                tr[1] = float(tr[1]) + s
    return out


def unpad_placed_items(placed_items: list[dict[str, Any]], sep: float) -> list[dict[str, Any]]:
    """Inverse of pad_doc_warm on placed_items: shift every item translation by (-sep, -sep)."""
    s = float(sep)
    out = []
    for item in placed_items:
        it2 = copy.deepcopy(item)
        tr = it2["transformation"]["translation"]
        tr[0] = float(tr[0]) - s
        tr[1] = float(tr[1]) - s
        out.append(it2)
    return out


def unpad_sparrow_result(res: dict[str, Any] | None, strip_h: float, sep: float) -> dict[str, Any] | None:
    """Shift a padded Sparrow result back by (-sep, -sep) and restore real strip_height = W."""
    if res is None or "solution" not in res:
        return None
    out = copy.deepcopy(res)
    out["strip_height"] = float(strip_h)
    sol = out["solution"]
    if "strip_width" in sol:
        sol["strip_width"] = max(0.0, float(sol["strip_width"]) - 2.0 * float(sep))
    layout = sol.get("layout")
    if isinstance(layout, dict) and isinstance(layout.get("placed_items"), list):
        layout["placed_items"] = unpad_placed_items(layout["placed_items"], sep)
    return out


def check_items_within_y_bounds(
    data: dict[str, Any],
    placed_items: list[dict[str, Any]],
    tol: float = 1e-6,
) -> tuple[bool, float, float]:
    """Return (all_within_0_W, min_y, max_y) for placed_items in unpadded coordinates."""
    if not placed_items:
        return False, math.inf, -math.inf
    pieces = data["pieces"]
    min_y = math.inf
    max_y = -math.inf
    for it in placed_items:
        p = pieces[int(it["item_id"])]
        tr = it["transformation"]
        if "radius" in p:
            cy, r = float(tr["translation"][1]), float(p["radius"])
            min_y = min(min_y, cy - r)
            max_y = max(max_y, cy + r)
        else:
            pts = core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
            min_y = min(min_y, float(np.min(pts[:, 1])))
            max_y = max(max_y, float(np.max(pts[:, 1])))
    strip_h = float(data["W"])
    ok = bool(math.isfinite(min_y) and math.isfinite(max_y) and min_y >= -tol and max_y <= strip_h + tol)
    return ok, float(min_y), float(max_y)


def _normalize_x_and_align_y(
    data: dict[str, Any],
    placed_items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float, float, float]:
    """Shift x so min_x == 0 and rigidly align y into [0, W] when total height <= W + 1e-6."""
    items = copy.deepcopy(placed_items)
    pieces = data["pieces"]
    min_x, max_x = math.inf, -math.inf
    min_y, max_y = math.inf, -math.inf
    for it in items:
        p = pieces[int(it["item_id"])]
        tr = it["transformation"]
        if "radius" in p:
            cx, cy, r = float(tr["translation"][0]), float(tr["translation"][1]), float(p["radius"])
            min_x, max_x = min(min_x, cx - r), max(max_x, cx + r)
            min_y, max_y = min(min_y, cy - r), max(max_y, cy + r)
        else:
            pts = core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
            min_x, max_x = min(min_x, float(np.min(pts[:, 0]))), max(max_x, float(np.max(pts[:, 0])))
            min_y, max_y = min(min_y, float(np.min(pts[:, 1]))), max(max_y, float(np.max(pts[:, 1])))

    if not math.isfinite(min_x):
        return items, math.inf, min_y, max_y

    dx = -min_x
    strip_h = float(data["W"])
    dy = 0.0
    if (max_y - min_y) <= strip_h + 1e-6:
        if min_y < 0.0:
            dy = -min_y
        elif max_y > strip_h:
            dy = strip_h - max_y
    if dx != 0.0 or dy != 0.0:
        for it in items:
            tr = it["transformation"]["translation"]
            tr[0] = float(tr[0]) + dx
            tr[1] = float(tr[1]) + dy
        min_x += dx
        max_x += dx
        min_y += dy
        max_y += dy
    return items, float(max_x - min_x), float(min_y), float(max_y)


# ---------------------------------------------------------------------------
# Sparrow subprocess runner (adds optional --tune-file for I1a & compress buffer for I1c)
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
    tune_params: dict[str, Any] | None = None,
    compress_io_reserve: int = 2,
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
        e_arg = max(1, int(run_s) - 4)
        c_arg = 0
    elif compress_only:
        e_arg = 0
        c_arg = max(1, int(run_s) - int(compress_io_reserve))
    else:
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
    if tune_params is not None:
        tune_path = folder / "tune.json"
        tune_path.write_text(json.dumps(tune_params, sort_keys=True), encoding="utf-8")
        cmd.extend(["--tune-file", str(tune_path.resolve())])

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
        "tuned": tune_params is not None,
    }
    return result, info


# ---------------------------------------------------------------------------
# C1 block construction with I1a (STEP3 tune) + I1b (pad_warm strip height)
# ---------------------------------------------------------------------------

def _make_one_block_i1(
    data: dict[str, Any],
    k: int,
    seconds: float,
    seed: int,
    folder: Path,
    workers: int = 1,
    warm_doc: dict[str, Any] | None = None,
    compress_only: bool = False,
    use_i1a: bool = True,
    use_i1b: bool = True,
) -> dict[str, Any] | None:
    if seconds < 4.0:
        return None
    base_doc = copy.deepcopy(warm_doc) if warm_doc is not None else sw.instance_doc(data, k)
    sep = float(base_doc.get("min_item_separation", SEP))
    call_doc = pad_doc_warm(base_doc, sep) if use_i1b else base_doc
    res, _ = run_sparrow_deadline(
        call_doc,
        folder,
        seconds=seconds,
        seed=seed,
        workers=workers,
        compress_only=compress_only,
        tune_params=STEP3_TUNE_PARAMS if use_i1a else None,
    )
    if res is None:
        return None
    if use_i1b:
        res = unpad_sparrow_result(res, strip_h=float(data["W"]), sep=sep)
        if res is None:
            return None
        # Validate boundary against [0, W] (after tile_from_result rigid normalization, checked inside _validate_and_wrap_block)
        raw_items = res.get("solution", {}).get("layout", {}).get("placed_items") or []
        norm_items, _, _, _ = _normalize_x_and_align_y(data, raw_items)
        y_ok, _, _ = check_items_within_y_bounds(data, norm_items, tol=1e-6)
        if not y_ok:
            return None
        res["solution"]["layout"]["placed_items"] = norm_items
    return parity._validate_and_wrap_block(data, k, res)


def build_blocks_c1_i1(
    data: dict[str, Any],
    ks: list[int],
    c1_deadline: float,
    seed: int,
    folder: Path,
    mode: str = DEFAULT_C1_MODE,
    existing_blocks: dict[int, dict[str, Any]] | None = None,
    round_tag: str = "r1",
    use_i1a: bool = True,
    use_i1b: bool = True,
) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    """Run C1 block construction with I1a/I1b options, mirroring parity.build_blocks_c1."""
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
        seed_off = 0 if round_tag == "r1" else 100
        for idx, k in enumerate(ks):
            left = c1_deadline - time.perf_counter()
            per = left / (len(ks) - idx)
            if per < 4.0:
                break
            warm = best_by_k[k].get("raw_solution") if (round_tag != "r1" and k in best_by_k) else None
            try:
                blk = _make_one_block_i1(
                    data,
                    k,
                    per,
                    seed + seed_off + idx,
                    folder / f"c1_{round_tag}_A_k{k}",
                    workers=3,
                    warm_doc=warm,
                    use_i1a=use_i1a,
                    use_i1b=use_i1b,
                )
                record(blk, k, f"{round_tag}_A")
            except Exception:  # noqa: BLE001
                record(None, k, f"{round_tag}_A")
    elif mode == "B":
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {
                pool.submit(
                    _make_one_block_i1,
                    data,
                    k,
                    max(4.0, c1_deadline - time.perf_counter()),
                    seed + 100 * (0 if round_tag == "r1" else 1) + k,
                    folder / f"c1_{round_tag}_B_k{k}",
                    1,
                    best_by_k[k].get("raw_solution") if (round_tag != "r1" and k in best_by_k) else None,
                    False,
                    use_i1a,
                    use_i1b,
                ): k
                for k in ks[:3]
            }
            for fut in as_completed(futs):
                k = futs[fut]
                try:
                    record(fut.result(), k, f"{round_tag}_B")
                except Exception:  # noqa: BLE001
                    record(None, k, f"{round_tag}_B")
    else:
        raise ValueError(f"Unsupported C1 mode: {mode}")

    return best_by_k, events


# ---------------------------------------------------------------------------
# C3 compression: I1d (V2p-s1005) when use_i1d=True, legacy parity C3 when False
# ---------------------------------------------------------------------------

def _validate_and_jitter_candidate(
    data: dict[str, Any],
    placed_items: list[dict[str, Any]],
    target_n: int,
    seed: int,
    deadline: float | None = None,
    required_margin: float = 1.0001,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Validate unpadded candidate on exact sheet L x W; run safety.micro_jitter if gap < 1.0001."""
    if deadline is not None and time.perf_counter() >= deadline:
        return None, {"fit": False, "valid": False, "reason": "final_deadline_exceeded"}

    L = float(data["L"])
    norm_items, end_len, _, _ = _normalize_x_and_align_y(data, placed_items)
    if end_len > L + 1e-6:
        return None, {"fit": False, "valid": False, "end_width": round(end_len, 3)}

    y_ok, _, _ = check_items_within_y_bounds(data, norm_items, tol=1e-6)
    if not y_ok:
        return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "reason": "y_boundary"}

    if deadline is not None and time.perf_counter() >= deadline:
        return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "reason": "final_deadline_exceeded"}

    sdoc = st.warm_doc(data, norm_items, target_n)
    out = sb.to_output(data, sdoc)
    ok0, v0, aud0 = parity.check_with_margin(data, out, required_margin=required_margin)
    if deadline is not None and time.perf_counter() >= deadline:
        return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "reason": "final_deadline_exceeded"}
    if ok0 and int(v0.get("n", 0)) >= target_n:
        return out, {
            "fit": True,
            "valid": True,
            "n": int(v0["n"]),
            "end_width": round(end_len, 3),
            "jitter_rescued": False,
            "min_gap_lb": aud0.get("minimum_gap_lower_bound_mm"),
        }

    # If checker valid (gap >= 1.0000) but margin < 1.0001, call safety.micro_jitter
    if v0.get("valid") and int(v0.get("n", 0)) >= target_n:
        if deadline is not None and time.perf_counter() >= deadline:
            return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "reason": "final_deadline_exceeded"}
        try:
            cand_j, jmeta = safety.micro_jitter(data, out, seed=seed, deadline=deadline)
            if deadline is not None and time.perf_counter() >= deadline:
                return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "reason": "final_deadline_exceeded"}
            ok_j, vj, aud_j = parity.check_with_margin(data, cand_j, required_margin=required_margin)
            if deadline is not None and time.perf_counter() >= deadline:
                return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "reason": "final_deadline_exceeded"}
            if ok_j and int(vj.get("n", 0)) >= target_n:
                return cand_j, {
                    "fit": True,
                    "valid": True,
                    "n": int(vj["n"]),
                    "end_width": round(end_len, 3),
                    "jitter_rescued": bool(jmeta.get("applied", True)),
                    "min_gap_lb": aud_j.get("minimum_gap_lower_bound_mm"),
                }
        except Exception as exc:  # noqa: BLE001
            return None, {"fit": True, "valid": False, "end_width": round(end_len, 3), "jitter_error": str(exc)}

    return None, {
        "fit": True,
        "valid": False,
        "n": int(v0.get("n", 0)),
        "end_width": round(end_len, 3),
        "checker_errors": (v0.get("errors") or [])[:2],
    }


def _run_c3_attempt_i1(
    data: dict[str, Any],
    blocks: list[dict[str, Any]],
    variants: list[dict[str, Any]],
    target_n: int,
    seconds: float,
    seed: int,
    folder: Path,
    deadline: float,
    final_deadline: float | None = None,
    use_i1d: bool = True,
    use_i1c: bool = True,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Run C3 compression: V2p-s1005 (pad_warm, sep=1.005, -e 0, jitter) if use_i1d else legacy parity C3."""
    L = float(data["L"])
    placed, length, n_kits, c2_method = parity.compose_blocks_c2(
        data, blocks, variants, target_n=target_n, fallback_budget=3.0, deadline=deadline
    )
    if placed is None or n_kits != target_n:
        return None, {"target": target_n, "ran": False, "reason": "cannot_compose_target"}

    run_ok, excess = parity.should_run_c3(length, L)
    event: dict[str, Any] = {
        "target": target_n,
        "start_width": round(length, 3),
        "excess": round(excess, 6),
        "c2_method": c2_method,
        "ran": False,
        "mode": "v2p_s1005" if use_i1d else "parity_c3_c4",
        "exact_geom": not use_i1d,
    }

    if length <= L + 1e-6:
        sdoc = st.warm_doc(data, placed, target_n)
        out = sb.to_output(data, sdoc)
        ok, verdict, _ = parity.check_with_margin(data, out)
        if ok and verdict.get("n") == target_n:
            event.update(ran=False, direct_profile_fit=True, fit=True, valid=True, n=target_n)
            return out, event

    if not run_ok:
        event["reason"] = f"excess>{C3_MAX_EXCESS:.2%}"
        return None, event

    # Enforce hard C3 deadline (<= 103.0s): never open a Sparrow run with < C3_MIN_RUN_S left
    rem_sparrow = min(float(seconds), float(deadline) - time.perf_counter())
    if rem_sparrow < C3_MIN_RUN_S:
        event["reason"] = "c3_deadline_reached"
        return None, event

    if not use_i1d:
        # Exact parity.py C3 behavior
        sdoc = st.warm_doc(data, placed, target_n)
        res, info = run_sparrow_deadline(
            sdoc,
            folder,
            seconds=rem_sparrow,
            seed=seed,
            workers=3,
            target_width=L,
            shrink_step=SHRINK,
            exact_geom=True,
            tune_params=None,
        )
        event["ran"] = True
        event.update(info)
        if res is None:
            event.update(fit=False, end_width=None)
            return None, event
        if final_deadline is not None and time.perf_counter() >= final_deadline:
            event.update(fit=False, valid=False, reason="final_deadline_exceeded")
            return None, event
        end_w = float(res["solution"]["strip_width"])
        event["end_width"] = round(end_w, 3)
        if end_w > L + 1e-6:
            event["fit"] = False
            return None, event
        out = sb.to_output(data, res)
        ok, verdict, _ = parity.check_with_margin(data, out)
        if final_deadline is not None and time.perf_counter() >= final_deadline:
            event.update(fit=True, valid=False, reason="final_deadline_exceeded")
            return None, event
        event.update(fit=True, valid=ok, n=int(verdict.get("n", 0)))
        if ok and verdict.get("n", 0) >= target_n:
            return out, event
        return None, event

    # I1d: V2p-s1005 (compress-only -e 0, pad_warm with sep=1.005, NO --tune-file, micro-jitter rescue)
    sdoc = st.warm_doc(data, placed, target_n)
    sdoc["solution"]["strip_width"] = float(max(length, float(sdoc["solution"]["strip_width"])))
    sdoc["min_item_separation"] = I1D_SEP
    padded_doc = pad_doc_warm(sdoc, sep=I1D_SEP)

    res, info = run_sparrow_deadline(
        padded_doc,
        folder,
        seconds=rem_sparrow,
        seed=seed,
        workers=3,
        target_width=None,
        shrink_step=None,
        compress_only=True,
        exact_geom=False,
        tune_params=None,
        compress_io_reserve=2,
    )
    event["ran"] = True
    event["min_item_separation"] = I1D_SEP
    event.update(info)
    if res is None or "solution" not in res:
        event.update(fit=False, end_width=None)
        return None, event
    if final_deadline is not None and time.perf_counter() >= final_deadline:
        event.update(fit=False, valid=False, reason="final_deadline_exceeded")
        return None, event

    unpadded_items = unpad_placed_items(res["solution"]["layout"]["placed_items"], sep=I1D_SEP)
    out, vinfo = _validate_and_jitter_candidate(
        data,
        unpadded_items,
        target_n=target_n,
        seed=seed,
        deadline=final_deadline,
    )
    event.update(vinfo)
    return out, event


# ---------------------------------------------------------------------------
# Budget helper (pure, unit-testable)
# ---------------------------------------------------------------------------

def compute_deadlines(start: float, budget: float, use_i1c: bool) -> tuple[float, float, float, float]:
    """Return (internal_budget, hard_deadline, work_deadline, c1_target_end).

    With I1c=True on a 120s budget:
      - C3/I1d Sparrow runs MUST finish before work_deadline = start + 103.0s (C3_HARD_END_S);
      - Finalization (readback, jitter, checker, atomic write) MUST finish before hard_deadline = start + 107.0s (FINAL_HARD_END_S);
      - C1 target end remains at start + 60.0s.
    """
    b = float(budget)
    if use_i1c:
        internal_budget = min(FINAL_HARD_END_S, b - 2.0) if b > FINAL_HARD_END_S else b
        c3_cap = min(C3_HARD_END_S, internal_budget - 4.0) if internal_budget >= 15.0 else internal_budget * 0.8
        hard_deadline = start + internal_budget
        work_deadline = start + c3_cap
    else:
        # Exact parity.py budget schedule
        internal_budget = min(105.0, b - 2.0) if b > 105.0 else b
        final_reserve = 5.0 if internal_budget >= 15.0 else min(1.0, internal_budget * 0.2)
        hard_deadline = start + internal_budget
        work_deadline = hard_deadline - final_reserve
    c3_reserve = C3_MIN_SECONDS if internal_budget >= 80.0 else internal_budget * 0.35
    c1_cap = 60.0 if use_i1c else min(60.0, internal_budget * 0.57)
    c1_target_end = min(start + min(c1_cap, internal_budget * 0.57), work_deadline - c3_reserve - 5.0)
    return internal_budget, hard_deadline, work_deadline, c1_target_end


# ---------------------------------------------------------------------------
# Full parity_i1.py solve pipeline
# ---------------------------------------------------------------------------

def solve(
    data: dict[str, Any],
    budget: float = 120.0,
    seed: int = 42,
    workdir: Path | str | None = None,
    output_path: Path | str | None = None,
    c1_mode: str = DEFAULT_C1_MODE,
    max_pieces: int = 96,
    use_i1a: bool = True,
    use_i1b: bool = True,
    use_i1c: bool = True,
    use_i1d: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    start = time.perf_counter()
    internal_budget, hard_deadline, work_deadline, c1_target_end = compute_deadlines(start, budget, use_i1c=use_i1c)

    folder = Path(workdir or "work")
    folder.mkdir(parents=True, exist_ok=True)
    out_p = Path(output_path) if output_path is not None else None

    flags = {"i1a": bool(use_i1a), "i1b": bool(use_i1b), "i1c": bool(use_i1c), "i1d": bool(use_i1d)}
    timings: dict[str, float] = {}
    log: dict[str, Any] = {"c1_mode": c1_mode, "flags": flags, "c4_exact_geom": not use_i1d}

    # 1. Phase 0: safe baseline + immediate atomic write
    t_base0 = time.perf_counter()
    best, best_v, best_audit = parity.safe_baseline(data)
    best_n = int(best_v.get("n", 0))
    src = "baseline"
    parity.atomic_write_json(out_p, best)
    timings["baseline_s"] = round(time.perf_counter() - t_base0, 3)
    log["baseline"] = {"n": best_n, "valid": bool(best_v.get("valid")), "margin_ok": bool(best_audit.get("margin_ok"))}

    def update_incumbent(cand: dict[str, Any], cand_src: str) -> bool:
        nonlocal best, best_v, best_audit, best_n, src
        ok, v, aud = parity.check_with_margin(data, cand)
        if ok and int(v.get("n", 0)) > best_n:
            best, best_v, best_audit = cand, v, aud
            best_n = int(v["n"])
            src = cand_src
            parity.atomic_write_json(out_p, best)
            return True
        return False

    npk = sum(int(p["quantity"]) for p in data["pieces"])
    ub = math.floor(float(data["L"]) * float(data["W"]) / core.kit_area(data))
    ks = [k for k in range(1, 5) if k * npk <= max_pieces and k <= ub] or [1]
    log["ks"] = ks

    # 2. Phase C1 (~60s mark): block building with optional I1a + I1b
    t_c1_0 = time.perf_counter()
    blocks_by_k: dict[int, dict[str, Any]] = {}
    c1_events: list[dict[str, Any]] = []
    if c1_target_end - t_c1_0 >= 5.0:
        blocks_by_k, ev1 = build_blocks_c1_i1(
            data,
            ks,
            c1_target_end,
            seed,
            folder,
            mode=c1_mode,
            round_tag="r1",
            use_i1a=use_i1a,
            use_i1b=use_i1b,
        )
        c1_events.extend(ev1)
    timings["c1_r1_s"] = round(time.perf_counter() - t_c1_0, 3)

    # 3. Phase C2: edge-profile block composition
    t_c2_0 = time.perf_counter()
    blocks = [blocks_by_k[k] for k in sorted(blocks_by_k)]
    variants: list[dict[str, Any]] = []
    c2_info: dict[str, Any] = {}

    def run_c2_and_adopt(tag: str) -> list[dict[str, Any]]:
        nonlocal blocks, variants
        blocks = [blocks_by_k[k] for k in sorted(blocks_by_k)]
        if not blocks:
            return []
        variants = parity._prepare_block_variants(data, blocks)
        placed, comp_len, comp_n, method = parity.compose_blocks_c2(
            data, blocks, variants, target_n=None, fallback_budget=5.0, deadline=work_deadline
        )
        c2_info[tag] = {"n": comp_n, "length": round(comp_len, 2) if math.isfinite(comp_len) else None, "method": method}
        if placed is not None and comp_len <= float(data["L"]) + 1e-6:
            doc = st.warm_doc(data, placed, comp_n)
            update_incumbent(sb.to_output(data, doc), "c2_blocks")
        if best_n + 1 <= ub:
            p_plus, len_plus, n_plus, m_plus = parity.compose_blocks_c2(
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

    # 4. Phase C3: conditional compression (excess <= 2%); reallocate to C1 if excess > 2%
    t_c3_0 = time.perf_counter()
    c3_events: list[dict[str, Any]] = []
    c3_ran = False
    c1_extended = False

    if blocks and best_n + 1 <= ub:
        rem = work_deadline - time.perf_counter()
        p_n1, len_n1, n_n1, _ = parity.compose_blocks_c2(
            data, blocks, variants, target_n=best_n + 1, fallback_budget=2.0, deadline=work_deadline
        )
        can_c3, excess_n1 = parity.should_run_c3(len_n1, float(data["L"]))
        log["c3_initial_excess"] = round(excess_n1, 6) if math.isfinite(excess_n1) else None

        if not can_c3 and rem >= 12.0:
            c1_extended = True
            t_ext0 = time.perf_counter()
            ext_deadline = work_deadline - 4.0
            blocks_by_k, ev2 = build_blocks_c1_i1(
                data,
                ks,
                ext_deadline,
                seed,
                folder,
                mode=c1_mode,
                existing_blocks=blocks_by_k,
                round_tag="r2",
                use_i1a=use_i1a,
                use_i1b=use_i1b,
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
        elif can_c3 and rem >= C3_MIN_RUN_S:
            attempt_idx = 0
            while best_n + 1 <= ub:
                rem_now = work_deadline - time.perf_counter()
                min_needed = C3_MIN_RUN_S if attempt_idx == 0 else max(C3_MIN_RUN_S, C3_N2_MIN_SECONDS)
                if rem_now < min_needed:
                    break
                target = best_n + 1
                out_c3, ev = _run_c3_attempt_i1(
                    data,
                    blocks,
                    variants,
                    target,
                    seconds=rem_now,
                    seed=seed + 500 + attempt_idx,
                    folder=folder / f"c3_{attempt_idx}",
                    deadline=work_deadline,
                    final_deadline=hard_deadline,
                    use_i1d=use_i1d,
                    use_i1c=use_i1c,
                )
                c3_events.append(ev)
                if ev.get("ran"):
                    c3_ran = True
                attempt_idx += 1
                if out_c3 is not None and time.perf_counter() < hard_deadline and update_incumbent(out_c3, "c3_i1d" if use_i1d else "c3_grow"):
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

    # Fallback when baseline + C1 produced 0 kits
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

    # 5. Final reserve (hard stop at hard_deadline = 107.0s):
    # If finalization is not finished by hard_deadline, discard new candidate and keep previously written atomic best.
    t_fin0 = time.perf_counter()
    jitter_info: dict[str, Any] = {"applied": False}
    if src != "baseline" and best.get("placements") and time.perf_counter() < hard_deadline - 1.5:
        try:
            cand_j, jmeta = safety.micro_jitter(data, best, seed, deadline=hard_deadline - 0.5)
            if time.perf_counter() < hard_deadline:
                ok_j, vj, aud_j = parity.check_with_margin(data, cand_j)
                if ok_j and int(vj.get("n", 0)) == best_n and time.perf_counter() < hard_deadline:
                    best, best_v, best_audit = cand_j, vj, aud_j
                    jitter_info = jmeta
                    parity.atomic_write_json(out_p, best)
                else:
                    jitter_info = {"applied": False, "discarded_after_final_deadline": True}
            else:
                jitter_info = {"applied": False, "discarded_after_final_deadline": True}
        except Exception as exc:  # noqa: BLE001
            jitter_info = {"applied": False, "error": str(exc)}

    if time.perf_counter() < hard_deadline:
        ok_final, best_v, best_audit = parity.check_with_margin(data, best)
        if not ok_final:
            best, best_v, best_audit = parity.safe_baseline(data)
            src = "baseline_fallback"
        parity.atomic_write_json(out_p, best)
    elif out_p is not None and not out_p.exists():
        parity.atomic_write_json(out_p, best)
    timings["final_s"] = round(time.perf_counter() - t_fin0, 3)
    elapsed = time.perf_counter() - start
    timings["total_s"] = round(elapsed, 3)

    meta = dict(
        best_v,
        source=src,
        c1_mode=c1_mode,
        flags=flags,
        c3_ran=c3_ran,
        c1_extended=c1_extended,
        c4_exact_geom=not use_i1d,
        internal_budget=internal_budget,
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
    parser.add_argument("--budget", type=float, default=120.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--c1-mode", default=DEFAULT_C1_MODE, choices=["A", "B"])
    parser.add_argument("--max-block-pieces", type=int, default=96)
    parser.add_argument("--i1a", action=argparse.BooleanOptionalAction, default=True, help="Enable I1a STEP3 parameters")
    parser.add_argument("--i1b", action=argparse.BooleanOptionalAction, default=True, help="Enable I1b padded block strip height")
    parser.add_argument("--i1c", action=argparse.BooleanOptionalAction, default=True, help="Enable I1c ~105s wall budget")
    parser.add_argument("--i1d", action=argparse.BooleanOptionalAction, default=True, help="Enable I1d V2p-s1005 C3 compression")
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
        use_i1a=args.i1a,
        use_i1b=args.i1b,
        use_i1c=args.i1c,
        use_i1d=args.i1d,
    )
    parity.atomic_write_json(out, best)
    out.with_suffix(".metrics.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in meta.items() if k != "log"}, default=str), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
