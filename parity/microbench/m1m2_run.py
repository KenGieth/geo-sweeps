"""Run Part 1 (M1/M2) microbench configs A, B, C, D for one or more BTC cases.

M1 (3 CPU x ~70s):
  A: k=2,3,4 sequential, --workers 3, 23s each (E=18, C=5)
  B: k=2,3,4 parallel (3 procs), --workers 1, 70s each (E=56, C=14)
M2 (3 CPU x ~70s):
  C: 9 runs (k=2,3,4 x 3 seeds), --workers 1, 23s each (E=18, C=5), 3 parallel; keep best per k
  D: 18 runs (k=2,3,4 x 6 seeds), --workers 1, 8s each (E=6, C=2), 3 parallel;
     keep top 3 by Lk/k, warm-start each with -e 0 -c 15 --workers 1 in parallel.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

import psutil

try:
    from experiments.microbench.make_instance import MIN_ITEM_SEPARATION, build_sparrow_instance
    from experiments.microbench.measure import measure_solution
except ImportError:
    from make_instance import MIN_ITEM_SEPARATION, build_sparrow_instance  # type: ignore[no-redef]
    from measure import measure_solution  # type: ignore[no-redef]

K_VALUES = (2, 3, 4)
BASE_SEED = 42


def pin_three_cpus() -> list[int]:
    """Pin current process (and spawned children) to 3 deterministic CPUs if available."""
    proc = psutil.Process()
    try:
        avail = sorted(proc.cpu_affinity())
        chosen = avail[:3] if len(avail) >= 3 else avail
        proc.cpu_affinity(chosen)
        return chosen
    except (AttributeError, OSError):
        return []


def split_ec(total_t: int, compress_only: bool = False) -> tuple[int, int]:
    if compress_only:
        return 0, int(total_t)
    e = int(round(0.8 * total_t))
    c = int(total_t) - e
    return e, c


def _run_sparrow_task(
    sparrow_bin: Path,
    case_data: dict[str, Any],
    k: int,
    payload: dict[str, Any],
    explore_s: int,
    compress_s: int,
    seed: int,
    workers: int,
    run_dir: Path,
    keep_solution: bool = False,
) -> dict[str, Any]:
    """Run one Sparrow subprocess and return measured metrics (plus optional solution dict)."""
    if run_dir.exists():
        shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True, exist_ok=True)

    inst_name = str(payload["name"])
    input_path = run_dir / "input.json"
    input_path.write_text(json.dumps(payload), encoding="utf-8")

    cmd = [
        str(sparrow_bin.resolve()),
        "-i",
        str(input_path.resolve()),
        "-e",
        str(explore_s),
        "-c",
        str(compress_s),
        "-s",
        str(seed),
        "--workers",
        str(workers),
    ]

    total_t = explore_s + compress_s
    t0 = time.monotonic()
    rc = -1
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(run_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=max(30, total_t + 90),
            check=False,
        )
        rc = int(proc.returncode)
    except subprocess.TimeoutExpired:
        rc = 124
    wall_s = time.monotonic() - t0

    sol_path = run_dir / "output" / f"final_{inst_name}.json"
    valid = False
    lk: float | None = None
    density: float | None = None
    sol_obj: dict[str, Any] | None = None

    if rc == 0 and sol_path.exists():
        try:
            loaded = json.loads(sol_path.read_text(encoding="utf-8"))
            measured = measure_solution(case_data, loaded, k)
            valid = bool(measured["valid"])
            lk = measured["Lk"]
            density = measured["density"]
            if valid and keep_solution:
                sol_obj = loaded
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] measure failed {inst_name} s={seed}: {exc}", file=sys.stderr)

    shutil.rmtree(run_dir, ignore_errors=True)
    len_per_kit = (float(lk) / k) if (valid and lk is not None and lk > 0.0) else None
    return {
        "k": int(k),
        "seed": int(seed),
        "valid": bool(valid),
        "Lk": None if lk is None else round(float(lk), 6),
        "len_per_kit": None if len_per_kit is None else round(float(len_per_kit), 6),
        "density": None if density is None else round(float(density), 8),
        "rc": int(rc),
        "wall_s": round(float(wall_s), 3),
        "solution": sol_obj,
    }


def _summarize_config_runs(
    case_id: str,
    config: str,
    runs: list[dict[str, Any]],
    wall_s: float,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    per_k: dict[str, dict[str, Any]] = {}
    best_lpk: float | None = None
    best_k: int | None = None

    for k in K_VALUES:
        valid_k = [r for r in runs if r["k"] == k and r["valid"] and r["len_per_kit"] is not None]
        if valid_k:
            best_r = min(valid_k, key=lambda r: float(r["len_per_kit"]))
            per_k[str(k)] = {
                "Lk": best_r["Lk"],
                "len_per_kit": best_r["len_per_kit"],
                "density": best_r["density"],
                "seed": best_r["seed"],
                "n_valid": len(valid_k),
            }
            if best_lpk is None or float(best_r["len_per_kit"]) < best_lpk:
                best_lpk = float(best_r["len_per_kit"])
                best_k = k
        else:
            per_k[str(k)] = {"Lk": None, "len_per_kit": None, "density": None, "seed": None, "n_valid": 0}

    row: dict[str, Any] = {
        "case": case_id,
        "config": config,
        "best_len_per_kit": None if best_lpk is None else round(best_lpk, 6),
        "best_k": best_k,
        "valid": best_lpk is not None,
        "n_valid_runs": sum(1 for r in runs if r["valid"]),
        "n_total_runs": len(runs),
        "wall_s": round(float(wall_s), 3),
        "per_k": per_k,
    }
    if extra:
        row.update(extra)
    return row


def run_config_a(sparrow_bin: Path, case_id: str, case_data: dict[str, Any], work_root: Path) -> dict[str, Any]:
    """A: k=2,3,4 sequential, --workers 3, 23s each (E=18, C=5)."""
    t0 = time.monotonic()
    e_s, c_s = split_ec(23)
    runs: list[dict[str, Any]] = []
    for k in K_VALUES:
        payload = build_sparrow_instance(case_data, k, f"{case_id}_A_k{k}", min_item_separation=MIN_ITEM_SEPARATION)
        res = _run_sparrow_task(
            sparrow_bin, case_data, k, payload, e_s, c_s, BASE_SEED + k, 3, work_root / f"A_k{k}"
        )
        res.pop("solution", None)
        runs.append(res)
    return _summarize_config_runs(case_id, "A", runs, time.monotonic() - t0)


def run_config_b(sparrow_bin: Path, case_id: str, case_data: dict[str, Any], work_root: Path) -> dict[str, Any]:
    """B: k=2,3,4 parallel (3 procs), --workers 1, 70s each (E=56, C=14)."""
    t0 = time.monotonic()
    e_s, c_s = split_ec(70)
    runs: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = []
        for k in K_VALUES:
            payload = build_sparrow_instance(case_data, k, f"{case_id}_B_k{k}", min_item_separation=MIN_ITEM_SEPARATION)
            futs.append(
                pool.submit(
                    _run_sparrow_task,
                    sparrow_bin,
                    case_data,
                    k,
                    payload,
                    e_s,
                    c_s,
                    BASE_SEED + k,
                    1,
                    work_root / f"B_k{k}",
                )
            )
        for fut in as_completed(futs):
            res = fut.result()
            res.pop("solution", None)
            runs.append(res)
    return _summarize_config_runs(case_id, "B", runs, time.monotonic() - t0)


def run_config_c(sparrow_bin: Path, case_id: str, case_data: dict[str, Any], work_root: Path) -> dict[str, Any]:
    """C: 9 runs (k=2,3,4 x 3 seeds), --workers 1, 23s each (E=18, C=5), 3 parallel at a time."""
    t0 = time.monotonic()
    e_s, c_s = split_ec(23)
    tasks = []
    for s_idx in range(3):
        for k in K_VALUES:
            seed = BASE_SEED + k + 10 * s_idx
            payload = build_sparrow_instance(
                case_data, k, f"{case_id}_C_k{k}_s{s_idx}", min_item_separation=MIN_ITEM_SEPARATION
            )
            tasks.append((k, seed, s_idx, payload))

    runs: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(
                _run_sparrow_task,
                sparrow_bin,
                case_data,
                k,
                payload,
                e_s,
                c_s,
                seed,
                1,
                work_root / f"C_k{k}_s{s_idx}",
            )
            for k, seed, s_idx, payload in tasks
        ]
        for fut in as_completed(futs):
            res = fut.result()
            res.pop("solution", None)
            runs.append(res)
    return _summarize_config_runs(case_id, "C", runs, time.monotonic() - t0)


def run_config_d(sparrow_bin: Path, case_id: str, case_data: dict[str, Any], work_root: Path) -> dict[str, Any]:
    """D: 18 runs (k=2,3,4 x 6 seeds), 8s each (E=6, C=2), 3 parallel; top 3 warm-started with -e 0 -c 15."""
    t0 = time.monotonic()
    e1, c1 = split_ec(8)
    stage1_tasks = []
    for s_idx in range(6):
        for k in K_VALUES:
            seed = BASE_SEED + k + 10 * s_idx
            payload = build_sparrow_instance(
                case_data, k, f"{case_id}_D1_k{k}_s{s_idx}", min_item_separation=MIN_ITEM_SEPARATION
            )
            stage1_tasks.append((k, seed, s_idx, payload))

    stage1_runs: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(
                _run_sparrow_task,
                sparrow_bin,
                case_data,
                k,
                payload,
                e1,
                c1,
                seed,
                1,
                work_root / f"D1_k{k}_s{s_idx}",
                True,
            )
            for k, seed, s_idx, payload in stage1_tasks
        ]
        for fut in as_completed(futs):
            stage1_runs.append(fut.result())

    valid_s1 = [r for r in stage1_runs if r["valid"] and r["len_per_kit"] is not None and r["solution"] is not None]
    valid_s1.sort(key=lambda r: float(r["len_per_kit"]))
    top3 = valid_s1[:3]
    s1_best = float(top3[0]["len_per_kit"]) if top3 else None

    # Stage 2: compress-only warm start (-e 0 -c 15) on top 3 in parallel
    e2, c2 = split_ec(15, compress_only=True)
    stage2_runs: list[dict[str, Any]] = []
    if top3:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = []
            for rank, cand in enumerate(top3):
                warm_payload = json.loads(json.dumps(cand["solution"]))
                warm_payload["name"] = f"{case_id}_D2_r{rank}_k{cand['k']}"
                futs.append(
                    pool.submit(
                        _run_sparrow_task,
                        sparrow_bin,
                        case_data,
                        int(cand["k"]),
                        warm_payload,
                        e2,
                        c2,
                        int(cand["seed"]) + 1000,
                        1,
                        work_root / f"D2_r{rank}",
                        False,
                    )
                )
            for fut in as_completed(futs):
                res = fut.result()
                res.pop("solution", None)
                stage2_runs.append(res)

    all_runs = []
    for r in stage1_runs:
        rcopy = dict(r)
        rcopy.pop("solution", None)
        all_runs.append(rcopy)
    all_runs.extend(stage2_runs)

    s2_valid = [r for r in stage2_runs if r["valid"] and r["len_per_kit"] is not None]
    s2_best = min((float(r["len_per_kit"]) for r in s2_valid), default=None)
    extra = {
        "d_stage1_best": None if s1_best is None else round(s1_best, 6),
        "d_stage2_best": None if s2_best is None else round(s2_best, 6),
        "d_top3_ks": [int(c["k"]) for c in top3],
    }
    return _summarize_config_runs(case_id, "D", all_runs, time.monotonic() - t0, extra=extra)


CONFIG_RUNNERS = {
    "A": run_config_a,
    "B": run_config_b,
    "C": run_config_c,
    "D": run_config_d,
}


def run_case(sparrow_bin: Path, case_id: str, case_path: Path, work_root: Path, case_index: int = 0) -> list[dict[str, Any]]:
    case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
    order = ["A", "B", "C", "D"]
    shift = case_index % len(order)
    rotated = order[shift:] + order[:shift]
    rows: list[dict[str, Any]] = []
    for cfg in rotated:
        row = CONFIG_RUNNERS[cfg](sparrow_bin, case_id, case_data, work_root / case_id)
        rows.append(row)
        print(
            f"[M1M2] {case_id} cfg={cfg} best_lpk={row['best_len_per_kit']} "
            f"best_k={row['best_k']} valid={row['n_valid_runs']}/{row['n_total_runs']} wall={row['wall_s']}s",
            flush=True,
        )
    shutil.rmtree(work_root / case_id, ignore_errors=True)
    rows.sort(key=lambda r: r["config"])
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sparrow", required=True, help="Path to Sparrow 6186a79 binary")
    parser.add_argument("--data-dir", required=True, help="Directory containing <case>.json files")
    parser.add_argument("--case", required=True, help="Case ID (e.g. set_000000)")
    parser.add_argument("--case-index", type=int, default=0, help="Case index for config order rotation")
    parser.add_argument("--out", required=True, help="Output JSONL path")
    parser.add_argument("--work-dir", default="_work_m1m2", help="Temporary working directory")
    args = parser.parse_args()

    cpus = pin_three_cpus()
    print(f"[M1M2] case={args.case} pinned_cpus={cpus}", flush=True)

    sparrow_bin = Path(args.sparrow)
    case_path = Path(args.data_dir) / f"{args.case}.json"
    work_root = Path(args.work_dir)
    work_root.mkdir(parents=True, exist_ok=True)

    rows = run_case(sparrow_bin, args.case, case_path, work_root, case_index=args.case_index)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for r in rows:
            r["cpus"] = cpus
            f.write(json.dumps(r) + "\n")

    shutil.rmtree(work_root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
