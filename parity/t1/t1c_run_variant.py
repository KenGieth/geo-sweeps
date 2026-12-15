"""Run one T1c compression variant (V2p-exact, V2p-s1005, V2p-s1005-60) from the shared T1 prep bundle."""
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
from t1_common import parity  # noqa: E402
from t1_run_variant import _run_sparrow_raw  # noqa: E402
from t1b_run_variant import _probe_init_loss  # noqa: E402


def run_v2p_variant(
    sparrow_exe: Path,
    prep: dict[str, Any],
    work: Path,
    seed: int,
    *,
    c_arg: int,
    wall_limit_s: float,
    exact_geom: bool,
    override_sep: float | None,
    tag: str,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """Run compress-only V2p with optional exact geometry or min_item_separation override + pad_warm."""
    t0 = time.perf_counter()
    base_doc = copy.deepcopy(prep["warm_doc"])
    base_doc["solution"]["strip_width"] = float(
        max(float(prep["start_len"]), float(base_doc["solution"]["strip_width"]))
    )
    if override_sep is not None:
        base_doc = tc.set_doc_separation(base_doc, override_sep)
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
        exact_geom=exact_geom,
    )
    wall_s = time.perf_counter() - t0
    placed_padded = res["solution"]["layout"]["placed_items"] if (res and "solution" in res) else None
    placed = tc.unpad_warm(placed_padded, sep=sep) if placed_padded else None
    killed = bool(info["hard_killed"] or info["returncode"] != 0)
    parsed = tc.parse_sparrow_log(log_txt)

    # Read-only post-hoc 1s probe for init_loss (outside timed wall_s)
    if parsed.get("init_loss") is None:
        il, il_s = _probe_init_loss(sparrow_exe, padded_doc, work / f"{tag}_probe", exact_geom=exact_geom)
        parsed["init_loss"] = il
        parsed["init_loss_str"] = il_s

    return placed, killed, wall_s, log_txt, {"info": info, "log_stats": parsed, "sep": sep, "exact_geom": exact_geom}


def run_v2p_exact(sparrow_exe: Path, prep: dict[str, Any], work: Path, seed: int):
    return run_v2p_variant(
        sparrow_exe,
        prep,
        work,
        seed,
        c_arg=33,
        wall_limit_s=35.0,
        exact_geom=True,
        override_sep=None,
        tag="v2p_exact",
    )


def run_v2p_s1005(sparrow_exe: Path, prep: dict[str, Any], work: Path, seed: int):
    return run_v2p_variant(
        sparrow_exe,
        prep,
        work,
        seed,
        c_arg=33,
        wall_limit_s=35.0,
        exact_geom=False,
        override_sep=1.005,
        tag="v2p_s1005",
    )


def run_v2p_s1005_60(sparrow_exe: Path, prep: dict[str, Any], work: Path, seed: int):
    return run_v2p_variant(
        sparrow_exe,
        prep,
        work,
        seed,
        c_arg=58,
        wall_limit_s=60.0,
        exact_geom=False,
        override_sep=1.005,
        tag="v2p_s1005_60",
    )


RUNNERS = {
    "V2p-exact": run_v2p_exact,
    "V2p-s1005": run_v2p_s1005,
    "V2p-s1005-60": run_v2p_s1005_60,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="Path to cohort plan JSON")
    parser.add_argument("--prep", required=True, help="Path to Step 1 prep JSON bundle (reused from T1)")
    parser.add_argument("--variant", required=True, choices=["V2p-exact", "V2p-s1005", "V2p-s1005-60"])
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
    work = Path(f"_t1c_work_{prep['case_id']}_{args.variant}")
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    placed, killed, wall_s, log_txt, extra = RUNNERS[args.variant](sparrow_exe, prep, work, args.seed)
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
        "min_item_separation": float(extra["sep"]),
        "exact_geom": bool(extra["exact_geom"]),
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
        "log_path": f"results/t1c/logs/{prep['case_id']}_{args.variant}.log",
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
        f"[T1C {args.variant}] {prep['case_id']} init_loss={row['init_loss']} ({row['init_loss_str']}) "
        f"start={prep['start_len']:.2f} end={row['end_len']:.2f} saved={row['saved_mm']:+.2f}mm "
        f"fits={row['fits']} valid={row['valid']} gap_pre={row['min_gap_before_jitter']} "
        f"gap_post={row['min_gap_after_jitter']} jitter={row['jitter_applied']} wall={row['wall_s']}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
