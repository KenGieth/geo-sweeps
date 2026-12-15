"""Step 2 of T1: run one compression variant (V0, V1, V2, or V3) for 35s wall on 3 CPUs from a shared prep bundle."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Any

import psutil

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import t1_common as tc  # noqa: E402
from t1_common import parity, st  # noqa: E402

WALL_BUDGET_S = 35.0
SHRINK_STEP = 0.002


def _read_log_text(run_dir: Path) -> str:
    log_file = run_dir / "output" / "log.txt"
    proc_log = run_dir / "process.log"
    parts = []
    if log_file.exists():
        parts.append(log_file.read_text(encoding="utf-8", errors="replace"))
    elif proc_log.exists():
        parts.append(proc_log.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def _run_sparrow_raw(
    sparrow_exe: Path,
    doc: dict[str, Any],
    folder: Path,
    e_arg: int,
    c_arg: int,
    seed: int,
    workers: int,
    wall_limit_s: float,
    target_width: float | None = None,
    shrink_step: float | None = None,
    exact_geom: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any], str]:
    """Run Sparrow CLI with explicit -e/-c arguments and strict SIGINT -> SIGKILL wall cap."""
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "input.json").write_text(json.dumps(doc), encoding="utf-8")

    env = {k: v for k, v in os.environ.items() if not k.startswith("SPARROW_")}
    if target_width is not None:
        env["SPARROW_TARGET_WIDTH"] = repr(float(target_width))
    if shrink_step is not None:
        env["SPARROW_SHRINK_STEP"] = repr(float(shrink_step))
    if exact_geom:
        env["SPARROW_EXACT_GEOM"] = "1"

    cmd = [
        str(sparrow_exe.resolve()),
        "-i",
        "input.json",
        "-e",
        str(int(e_arg)),
        "-c",
        str(int(c_arg)),
        "-s",
        str(int(seed)),
        "--workers",
        str(int(workers)),
    ]

    t0 = time.perf_counter()
    sent_sig = False
    hard_killed = False
    rc: int | str = -1
    sigint_at = max(0.5, float(wall_limit_s) - 1.5)

    with (folder / "process.log").open("w", encoding="utf-8") as logf:
        proc = subprocess.Popen(cmd, cwd=folder, env=env, stdout=logf, stderr=subprocess.STDOUT)
        try:
            proc.wait(timeout=sigint_at)
            rc = int(proc.returncode)
        except subprocess.TimeoutExpired:
            sent_sig = True
            try:
                proc.send_signal(signal.SIGINT)
            except OSError:
                pass
            rem = max(0.2, min(1.5, float(wall_limit_s) - (time.perf_counter() - t0)))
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

    wall_s = time.perf_counter() - t0
    inst_name = str(doc.get("name", "kit"))
    out_file = folder / "output" / f"final_{inst_name}.json"
    result = None
    if out_file.exists() and not hard_killed:
        try:
            result = st.unnest(json.loads(out_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            result = None

    log_txt = _read_log_text(folder)
    info = {
        "wall_s": round(wall_s, 3),
        "returncode": rc,
        "stop_signal_sent": sent_sig,
        "hard_killed": hard_killed,
        "output_exists": out_file.exists(),
    }
    return result, info, log_txt


def run_v0(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V0: exact parity.py C3 (-e 31 -c 0, --workers 3, target=L, shrink=0.002, exact_geom=True)."""
    t0 = time.perf_counter()
    L = float(prep["L"])
    doc = copy.deepcopy(prep["warm_doc"])
    res, info, log_txt = _run_sparrow_raw(
        sparrow_exe,
        doc,
        work / "v0",
        e_arg=31,
        c_arg=0,
        seed=seed,
        workers=3,
        wall_limit_s=WALL_BUDGET_S,
        target_width=L,
        shrink_step=SHRINK_STEP,
        exact_geom=True,
    )
    placed = res["solution"]["layout"]["placed_items"] if (res and "solution" in res) else None
    killed = bool(info["hard_killed"] or info["returncode"] != 0)
    parsed = tc.parse_sparrow_log(log_txt)
    return placed, killed, time.perf_counter() - t0, log_txt, {"info": info, "log_stats": parsed}


def run_v1(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V1: like V0 but exact_geom=False for ~29.5s, then last ~5.5s with exact_geom=True."""
    t0 = time.perf_counter()
    L = float(prep["L"])
    target_n = int(prep["target_n"])
    start_len = float(prep["start_len"])
    doc1 = copy.deepcopy(prep["warm_doc"])

    res1, info1, log1 = _run_sparrow_raw(
        sparrow_exe,
        doc1,
        work / "v1_s1",
        e_arg=25,
        c_arg=0,
        seed=seed,
        workers=3,
        wall_limit_s=29.5,
        target_width=L,
        shrink_step=SHRINK_STEP,
        exact_geom=False,
    )
    elapsed1 = time.perf_counter() - t0
    rem_s2 = max(4.5, min(6.0, WALL_BUDGET_S - elapsed1))

    # Build Stage 2 warm-start doc from Stage 1's output if available, else original warm_doc
    if res1 and "solution" in res1 and res1["solution"].get("layout", {}).get("placed_items"):
        doc2 = copy.deepcopy(res1)
        doc2["name"] = "kit"
    else:
        doc2 = copy.deepcopy(prep["warm_doc"])

    e2 = max(1, int(rem_s2) - 2)
    res2, info2, log2 = _run_sparrow_raw(
        sparrow_exe,
        doc2,
        work / "v1_s2",
        e_arg=e2,
        c_arg=0,
        seed=seed,
        workers=3,
        wall_limit_s=rem_s2,
        target_width=L,
        shrink_step=SHRINK_STEP,
        exact_geom=True,
    )

    placed1 = res1["solution"]["layout"]["placed_items"] if (res1 and "solution" in res1) else None
    placed2 = res2["solution"]["layout"]["placed_items"] if (res2 and "solution" in res2) else None

    # Prefer Stage 2 if valid; if Stage 2 failed/killed or worsened, fall back to Stage 1 if valid
    ev2 = tc.evaluate_solution_strip(data, placed2, target_n, start_len, seed=seed) if placed2 else None
    ev1 = tc.evaluate_solution_strip(data, placed1, target_n, start_len, seed=seed) if placed1 else None
    chosen = None
    if ev2 and ev2["valid"] and (not ev1 or not ev1["valid"] or ev2["end_len"] <= ev1["end_len"]):
        chosen = placed2
    elif ev1 and ev1["valid"]:
        chosen = placed1
    else:
        chosen = placed2 or placed1

    killed = bool(info1["hard_killed"] or info2["hard_killed"])
    combined_log = f"=== STAGE 1 (exact_geom=False) ===\n{log1}\n\n=== STAGE 2 (exact_geom=True) ===\n{log2}\n"
    p1 = tc.parse_sparrow_log(log1)
    p2 = tc.parse_sparrow_log(log2)
    first_feas = p1["first_feasible_s"]
    if first_feas is None and p2["first_feasible_s"] is not None:
        first_feas = int(round(elapsed1)) + int(p2["first_feasible_s"])
    parsed = dict(p2)
    parsed["first_feasible_s"] = first_feas
    parsed["stage1_diag"] = p1["diag_reason"]
    parsed["stage2_diag"] = p2["diag_reason"]
    return chosen, killed, time.perf_counter() - t0, combined_log, {"info1": info1, "info2": info2, "log_stats": parsed}


def run_v2(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V2: compress-only (-e 0 -c 33, --workers 3) starting from start_len."""
    t0 = time.perf_counter()
    doc = copy.deepcopy(prep["warm_doc"])
    doc["solution"]["strip_width"] = float(max(float(prep["start_len"]), float(doc["solution"]["strip_width"])))
    res, info, log_txt = _run_sparrow_raw(
        sparrow_exe,
        doc,
        work / "v2",
        e_arg=0,
        c_arg=33,
        seed=seed,
        workers=3,
        wall_limit_s=WALL_BUDGET_S,
        target_width=None,
        shrink_step=None,
        exact_geom=False,
    )
    placed = res["solution"]["layout"]["placed_items"] if (res and "solution" in res) else None
    killed = bool(info["hard_killed"] or info["returncode"] != 0)
    parsed = tc.parse_sparrow_log(log_txt)
    return placed, killed, time.perf_counter() - t0, log_txt, {"info": info, "log_stats": parsed}


def run_v3(
    sparrow_exe: Path,
    data: dict[str, Any],
    prep: dict[str, Any],
    work: Path,
    seed: int,
) -> tuple[list[dict[str, Any]] | None, bool, float, str, dict[str, Any]]:
    """V3: split strip into 3 regions at block boundaries, compress each in parallel (--workers 1, -e 0 -c 33), recombine with C2 profile."""
    t0 = time.perf_counter()
    regions = tc.split_strip_into_3_regions(data, prep["warm_doc"], prep["blocks_meta"])

    def _compress_one(reg: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, Any], str]:
        r_idx = int(reg["region_index"])
        res, info, log_txt = _run_sparrow_raw(
            sparrow_exe,
            reg["doc"],
            work / f"v3_r{r_idx}",
            e_arg=0,
            c_arg=32,
            seed=seed + r_idx,
            workers=1,
            wall_limit_s=33.8,
            target_width=None,
            shrink_step=None,
            exact_geom=False,
        )
        # Validate and convert compressed region back to a normalized block; keep orig_block if worse or invalid
        chosen_blk = reg["orig_block"]
        if res is not None:
            blk = parity._validate_and_wrap_block(data, int(reg["k"]), res)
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

    killed = any(bool(results_by_idx[i][1]["hard_killed"]) for i in sorted(results_by_idx))
    logs = []
    first_feas_vals = []
    reg_diags = []
    for i in sorted(results_by_idx):
        _, info_i, log_i = results_by_idx[i]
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
        "diag_reason": "; ".join(reg_diags),
        "region_lengths": [round(float(b["length"]), 3) for b in ordered_blocks],
        "region_orig_lengths": [round(float(r["orig_length"]), 3) for r in regions],
    }
    return placed, killed, time.perf_counter() - t0, combined_log, {"log_stats": parsed}


RUNNERS = {
    "V0": run_v0,
    "V1": run_v1,
    "V2": run_v2,
    "V3": run_v3,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="Path to cohort plan JSON")
    parser.add_argument("--prep", required=True, help="Path to Step 1 prep JSON bundle")
    parser.add_argument("--variant", required=True, choices=["V0", "V1", "V2", "V3"])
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
    work = Path(f"_t1_work_{prep['case_id']}_{args.variant}")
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
        "log_path": f"results/t1/logs/{prep['case_id']}_{args.variant}.log",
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
        f"[T1 {args.variant}] {prep['case_id']} start={prep['start_len']:.2f} end={row['end_len']:.2f} "
        f"saved={row['saved_mm']:+.2f}mm fits={row['fits']} valid={row['valid']} killed={row['killed_or_timeout']} "
        f"wall={row['wall_s']}s first_feas={row['first_feasible_s']}s diag={log_stats.get('diag_reason')}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
