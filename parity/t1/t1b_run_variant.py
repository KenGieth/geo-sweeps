"""Run one T1b compression variant (V0p, V2p, V3p, V2p-60) from the shared T1 prep bundle with pad_warm."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any

import psutil

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import t1_common as tc  # noqa: E402
from t1_common import parity  # noqa: E402
from t1_run_variant import SHRINK_STEP, _run_sparrow_raw  # noqa: E402


def _probe_init_loss(
    sparrow_exe: Path,
    padded_doc: dict[str, Any],
    probe_dir: Path,
    exact_geom: bool,
) -> tuple[float | None, str | None]:
    """Read-only post-hoc 1s probe to read Sparrow's own [SEP] initial loss (compression_phase logs SEP at Debug)."""
    _, _, log_txt = _run_sparrow_raw(
        sparrow_exe,
        padded_doc,
        probe_dir,
        e_arg=1,
        c_arg=0,
        seed=42,
        workers=1,
        wall_limit_s=4.0,
        target_width=None,
        shrink_step=None,
        exact_geom=exact_geom,
    )
    parsed = tc.parse_sparrow_log(log_txt)
    shutil.rmtree(probe_dir, ignore_errors=True)
    return parsed.get("init_loss"), parsed.get("init_loss_str")


def run_v0p(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V0p: V0 + pad_warm (35s wall, 3 CPU, exact_geom=True, target_width = L + 2*sep)."""
    t0 = time.perf_counter()
    L = float(prep["L"])
    sep = float(prep["warm_doc"].get("min_item_separation", parity.SEP))
    padded_doc = tc.pad_warm(prep["warm_doc"], sep=sep)

    res, info, log_txt = _run_sparrow_raw(
        sparrow_exe,
        padded_doc,
        work / "v0p",
        e_arg=31,
        c_arg=0,
        seed=seed,
        workers=3,
        wall_limit_s=35.0,
        target_width=L + 2.0 * sep,
        shrink_step=SHRINK_STEP,
        exact_geom=True,
    )
    wall_s = time.perf_counter() - t0
    placed_padded = res["solution"]["layout"]["placed_items"] if (res and "solution" in res) else None
    placed = tc.unpad_warm(placed_padded, sep=sep) if placed_padded else None
    killed = bool(info["hard_killed"] or info["returncode"] != 0)
    parsed = tc.parse_sparrow_log(log_txt)
    return placed, killed, wall_s, log_txt, {"info": info, "log_stats": parsed, "sep": sep}


def run_v2p_common(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
    c_arg: int,
    wall_limit_s: float,
    tag: str,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V2p (35s, -c 33) or V2p-60 (60s, -c 58): compress-only + pad_warm."""
    t0 = time.perf_counter()
    base_doc = copy.deepcopy(prep["warm_doc"])
    base_doc["solution"]["strip_width"] = float(max(float(prep["start_len"]), float(base_doc["solution"]["strip_width"])))
    sep = float(base_doc.get("min_item_separation", parity.SEP))
    padded_doc = tc.pad_warm(base_doc, sep=sep)

    res, info, log_txt = _run_sparrow_raw(
        sparrow_exe,
        padded_doc,
        work / tag,
        e_arg=0,
        c_arg=c_arg,
        seed=seed,
        workers=3,
        wall_limit_s=wall_limit_s,
        target_width=None,
        shrink_step=None,
        exact_geom=False,
    )
    wall_s = time.perf_counter() - t0
    placed_padded = res["solution"]["layout"]["placed_items"] if (res and "solution" in res) else None
    placed = tc.unpad_warm(placed_padded, sep=sep) if placed_padded else None
    killed = bool(info["hard_killed"] or info["returncode"] != 0)
    parsed = tc.parse_sparrow_log(log_txt)

    # Post-hoc read-only probe for exact init_loss (outside timed wall_s)
    if parsed.get("init_loss") is None:
        il, il_s = _probe_init_loss(sparrow_exe, padded_doc, work / f"{tag}_probe", exact_geom=False)
        parsed["init_loss"] = il
        parsed["init_loss_str"] = il_s

    return placed, killed, wall_s, log_txt, {"info": info, "log_stats": parsed, "sep": sep}


def run_v2p(sparrow_exe: Path, data: dict[str, Any], prep: dict[str, Any], work: Path, seed: int):
    return run_v2p_common(sparrow_exe, data, prep, work, seed, c_arg=33, wall_limit_s=35.0, tag="v2p")


def run_v2p60(sparrow_exe: Path, data: dict[str, Any], prep: dict[str, Any], work: Path, seed: int):
    return run_v2p_common(sparrow_exe, data, prep, work, seed, c_arg=58, wall_limit_s=60.0, tag="v2p60")


def run_v3p(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V3p: split strip into 3 regions using pad_warm ONLY (no SEG_WALL_PAD_MM), compress in parallel, unpad, recombine with C2."""
    t0 = time.perf_counter()
    sep = float(prep["warm_doc"].get("min_item_separation", parity.SEP))
    regions = tc.split_strip_into_3_regions(data, prep["warm_doc"], prep["blocks_meta"], use_pad_warm=True)

    def _compress_one(reg: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, Any], str]:
        r_idx = int(reg["region_index"])
        res, info, log_txt = _run_sparrow_raw(
            sparrow_exe,
            reg["doc"],
            work / f"v3p_r{r_idx}",
            e_arg=0,
            c_arg=32,
            seed=seed + r_idx,
            workers=1,
            wall_limit_s=33.8,
            target_width=None,
            shrink_step=None,
            exact_geom=False,
        )
        chosen_blk = reg["orig_block"]
        if res is not None and "solution" in res:
            unpadded_items = tc.unpad_warm(res["solution"]["layout"]["placed_items"], sep=sep)
            unpadded_res = copy.deepcopy(res)
            unpadded_res["strip_height"] = float(data["W"])
            unpadded_res["solution"]["layout"]["placed_items"] = unpadded_items
            blk = parity._validate_and_wrap_block(data, int(reg["k"]), unpadded_res)
            if blk is not None and blk["length"] < chosen_blk["length"]:
                chosen_blk = {"k": int(blk["k"]), "items": blk["items"], "length": float(blk["length"])}
        return r_idx, chosen_blk, info, log_txt

    results_by_idx: dict[int, tuple[dict[str, Any], dict[str, Any], str]] = {}
    with ThreadPoolExecutor(max_workers=min(3, max(1, len(regions)))) as pool:
        futs = [pool.submit(_compress_one, reg) for reg in regions]
        for fut in as_completed(futs):
            r_idx, blk, info, log_txt = fut.result()
            results_by_idx[r_idx] = (blk, info, log_txt)

    ordered_blocks = [results_by_idx[i][0] for i in sorted(results_by_idx)]
    placed, _ = tc.recombine_regions_c2(data, ordered_blocks)
    wall_s = time.perf_counter() - t0

    # Post-hoc parallel probe for exact init_loss across the 3 padded segments (outside timed wall_s)
    seg_losses: list[float] = []
    seg_loss_strs: list[str] = []
    with ThreadPoolExecutor(max_workers=min(3, max(1, len(regions)))) as pool:
        p_futs = {
            pool.submit(_probe_init_loss, sparrow_exe, reg["doc"], work / f"v3p_probe_r{reg['region_index']}", False): int(
                reg["region_index"]
            )
            for reg in regions
        }
        p_res = {p_futs[f]: f.result() for f in as_completed(p_futs)}
    for i in sorted(p_res):
        il, il_s = p_res[i]
        if il is not None:
            seg_losses.append(il)
        seg_loss_strs.append(str(il_s))

    total_init_loss = sum(seg_losses) if len(seg_losses) == len(regions) else None

    killed = any(bool(results_by_idx[i][1]["hard_killed"]) for i in sorted(results_by_idx))
    logs = []
    first_feas_vals = []
    reg_diags = []
    for i in sorted(results_by_idx):
        _, _, log_i = results_by_idx[i]
        p_i = tc.parse_sparrow_log(log_i)
        if p_i["first_feasible_s"] is not None:
            first_feas_vals.append(int(p_i["first_feasible_s"]))
        reg_diags.append(
            f"r{i}(k={ordered_blocks[i]['k']}:{regions[i]['orig_length']:.1f}->{ordered_blocks[i]['length']:.1f},{p_i['diag_reason']})"
        )
        logs.append(f"=== REGION {i} (k={ordered_blocks[i]['k']}) ===\n{log_i}")

    combined_log = "\n\n".join(logs) + "\n"
    parsed = {
        "first_feasible_s": min(first_feas_vals) if first_feas_vals else None,
        "init_loss": total_init_loss,
        "init_loss_str": "+".join(seg_loss_strs),
        "diag_reason": "; ".join(reg_diags),
        "region_lengths": [round(float(b["length"]), 3) for b in ordered_blocks],
        "region_orig_lengths": [round(float(r["orig_length"]), 3) for r in regions],
    }
    return placed, killed, wall_s, combined_log, {"log_stats": parsed, "sep": sep}


RUNNERS = {
    "V0p": run_v0p,
    "V2p": run_v2p,
    "V3p": run_v3p,
    "V2p-60": run_v2p60,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="Path to cohort plan JSON")
    parser.add_argument("--prep", required=True, help="Path to Step 1 prep JSON bundle (reused from T1)")
    parser.add_argument("--variant", required=True, choices=["V0p", "V2p", "V3p", "V2p-60"])
    parser.add_argument("--sparrow-parity", required=True, help="Path to C4-patched Sparrow binary")
    parser.add_argument("--out", required=True, help="Output JSONL row path")
    parser.add_argument("--log-out", required=True, help="Path to save Sparrow log.txt")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    proc = psutil.Process()
    avail = sorted(proc.cpu_affinity())
    cpus = avail[:3]
    assert len(cpus) == 3, f"Expected 3 CPUs, got {cpus}"
    proc.cpu_affinity(cpus)

    prep = json.loads(Path(args.prep).read_text(encoding="utf-8"))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    case = plan["cases"][int(prep["case_index"])]
    assert case["id"] == prep["case_id"], f"Case mismatch: {case['id']} vs {prep['case_id']}"

    root = Path(args.plan).resolve().parents[2]
    inp_path = root / plan["data_dir"] / case["file"]
    data = json.loads(inp_path.read_text(encoding="utf-8-sig"))

    sparrow_exe = Path(args.sparrow_parity)
    work = Path(f"_t1b_work_{prep['case_id']}_{args.variant}")
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    placed, killed, wall_s, log_txt, extra = RUNNERS[args.variant](sparrow_exe, data, prep, work, args.seed)
    eval_res = tc.evaluate_solution_strip(
        data,
        placed,
        target_n=int(prep["target_n"]),
        start_len=float(prep["start_len"]),
        seed=args.seed,
    )

    log_out_path = Path(args.log_out)
    log_out_path.parent.mkdir(parents=True, exist_ok=True)
    log_out_path.write_text(log_txt, encoding="utf-8")

    log_stats = extra.get("log_stats", {})
    reason = eval_res["reason"]
    if reason is None and eval_res["saved_mm"] <= 0.0:
        reason = log_stats.get("diag_reason")
    elif reason is not None and log_stats.get("diag_reason"):
        reason = f"{reason} | {log_stats['diag_reason']}"

    row = {
        "case": prep["case_id"],
        "cohort": prep["cohort"],
        "case_index": int(prep["case_index"]),
        "variant": args.variant,
        "target_n": int(prep["target_n"]),
        "L": int(prep["L"]),
        "start_len": float(prep["start_len"]),
        "initial_excess": float(prep["initial_excess"]),
        "end_len": float(eval_res["end_len"]),
        "saved_mm": float(eval_res["saved_mm"]),
        "fits": bool(eval_res["fits"]),
        "valid": bool(eval_res["valid"]),
        "min_gap_lb": eval_res["min_gap_lb"],
        "killed_or_timeout": bool(killed),
        "wall_s": round(float(wall_s), 3),
        "first_feasible_s": log_stats.get("first_feasible_s"),
        "init_loss": log_stats.get("init_loss"),
        "init_loss_str": log_stats.get("init_loss_str"),
        "log_path": f"results/t1b/logs/{prep['case_id']}_{args.variant}.log",
        "reason": reason,
        "diag": log_stats,
        "cpus": cpus,
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)

    print(
        f"[T1B {args.variant}] {prep['case_id']} init_loss={row['init_loss']} ({row['init_loss_str']}) "
        f"start={prep['start_len']:.2f} end={row['end_len']:.2f} saved={row['saved_mm']:+.2f}mm "
        f"fits={row['fits']} valid={row['valid']} killed={row['killed_or_timeout']} wall={row['wall_s']}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
