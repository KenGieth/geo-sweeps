"""Part A (I2): Jump-to-target compression at fixed width L on the 30 reused T1 prep strips."""
from __future__ import annotations

import argparse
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
from t1_run_variant import _run_sparrow_raw  # noqa: E402

I2_SEP = 1.005
I2_SPARROW_MODE = "fixed_width_target_width(-e 33 -c 0, SPARROW_TARGET_WIDTH=L+2*sep)"


def run_i2(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int = 42,
    wall_limit_s: float = 35.0,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """Run I2 jump_to_target(L) + pad_warm(1.005) + fixed-width separation at L."""
    t0 = time.perf_counter()
    L = float(prep["L"])
    base_doc = copy.deepcopy(prep["warm_doc"])
    base_doc["solution"]["strip_width"] = float(
        max(float(prep["start_len"]), float(base_doc["solution"]["strip_width"]))
    )
    base_doc = tc.set_doc_separation(base_doc, I2_SEP)
    jumped_doc, jump_info = tc.jump_to_target(
        base_doc,
        L,
        data=data,
        blocks_meta=prep.get("blocks_meta"),
    )
    padded_doc = tc.pad_warm(jumped_doc, sep=I2_SEP)
    target_w = L + 2.0 * I2_SEP
    padded_doc["solution"]["strip_width"] = target_w

    e_arg = max(1, int(round(wall_limit_s)) - 2)
    res, info, log_txt = _run_sparrow_raw(
        sparrow_exe,
        padded_doc,
        work / "i2",
        e_arg=e_arg,
        c_arg=0,
        seed=seed,
        workers=3,
        wall_limit_s=wall_limit_s,
        target_width=target_w,
        shrink_step=None,
        exact_geom=False,
    )
    wall_s = time.perf_counter() - t0
    placed_padded = res["solution"]["layout"]["placed_items"] if (res and "solution" in res) else None
    placed = tc.unpad_warm(placed_padded, sep=I2_SEP) if placed_padded else None
    killed = bool(info["hard_killed"] or info["returncode"] != 0)
    parsed = tc.parse_sparrow_log(log_txt)
    return placed, killed, wall_s, log_txt, {
        "info": info,
        "log_stats": parsed,
        "jump_info": jump_info,
        "sep": I2_SEP,
        "sparrow_mode": I2_SPARROW_MODE,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="Path to cohort plan JSON")
    parser.add_argument("--prep", required=True, help="Path to Step 1 prep JSON bundle (reused from T1)")
    parser.add_argument("--sparrow-parity", required=True, help="Path to C4-patched Sparrow binary")
    parser.add_argument("--out", required=True, help="Output JSONL row path")
    parser.add_argument("--log-out", required=True, help="Path to save Sparrow log.txt")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--wall-limit", type=float, default=35.0)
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

    work = Path(f"_i2_work_{prep['case_id']}")
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    placed, killed, wall_s, log_txt, extra = run_i2(
        Path(args.sparrow_parity),
        data,
        prep,
        work,
        seed=args.seed,
        wall_limit_s=args.wall_limit,
    )
    eval_res = tc.evaluate_solution_strip(
        data,
        placed,
        target_n=int(prep["target_n"]),
        start_len=float(prep["start_len"]),
        seed=args.seed,
        allow_jitter_rescue=True,
    )

    log_out_path = Path(args.log_out)
    log_out_path.parent.mkdir(parents=True, exist_ok=True)
    log_out_path.write_text(log_txt, encoding="utf-8")

    log_stats = extra.get("log_stats", {})
    reason = eval_res["reason"]
    if reason is None and not eval_res["fits"]:
        reason = log_stats.get("diag_reason")
    elif reason is not None and log_stats.get("diag_reason"):
        reason = f"{reason} | {log_stats['diag_reason']}"

    row = {
        "case": prep["case_id"],
        "cohort": prep["cohort"],
        "case_index": int(prep["case_index"]),
        "variant": "I2",
        "target_n": int(prep["target_n"]),
        "L": int(prep["L"]),
        "start_len": float(prep["start_len"]),
        "initial_excess": float(prep["initial_excess"]),
        "min_item_separation": I2_SEP,
        "sparrow_mode": extra["sparrow_mode"],
        "jump_info": extra["jump_info"],
        "end_len": float(eval_res["end_len"]),
        "saved_mm": float(eval_res["saved_mm"]),
        "fits": bool(eval_res["fits"]),
        "valid": bool(eval_res["valid"]),
        "min_gap_lb": eval_res["min_gap_lb"],
        "min_gap_before_jitter": eval_res["min_gap_before_jitter"],
        "min_gap_after_jitter": eval_res["min_gap_after_jitter"],
        "jitter_applied": bool(eval_res["jitter_applied"]),
        "killed_or_timeout": bool(killed),
        "wall_s": round(float(wall_s), 3),
        "first_feasible_s": log_stats.get("first_feasible_s"),
        "init_loss": log_stats.get("init_loss"),
        "init_loss_str": log_stats.get("init_loss_str"),
        "final_loss": log_stats.get("final_loss"),
        "final_loss_str": log_stats.get("final_loss_str"),
        "log_path": f"results/i1/logs/{prep['case_id']}_I2.log",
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
        f"[I2] {prep['case_id']} mode={extra['jump_info']['method']} deficit={extra['jump_info'].get('deficit', 0):.2f} "
        f"init_loss={row['init_loss_str']} final_loss={row['final_loss_str']} "
        f"fits={row['fits']} valid={row['valid']} end={row['end_len']:.2f} wall={row['wall_s']}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
