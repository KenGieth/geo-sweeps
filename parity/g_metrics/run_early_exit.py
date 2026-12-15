"""Paired benchmark runner for G-METRICS (A=default, B=--early-exit-excess 0.02, C=--early-exit-excess 0.01)."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
import psutil


VARIANTS: list[tuple[str, list[str]]] = [
    ("A", []),
    ("B", ["--early-exit-excess", "0.02"]),
    ("C", ["--early-exit-excess", "0.01"]),
]


def _stop_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for proc in children + [parent]:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(children + [parent], timeout=3)


def _run_solver(
    cmd: list[str],
    budget: float,
    cpus: list[int],
    cwd: Path,
    stdout_path: Path,
    stderr_path: Path,
) -> dict:
    start = time.perf_counter()
    timed_out = False
    crashed = False
    with (
        stdout_path.open("w", encoding="utf-8", errors="replace") as out_fh,
        stderr_path.open("w", encoding="utf-8", errors="replace") as err_fh,
    ):
        proc = subprocess.Popen(cmd, stdout=out_fh, stderr=err_fh, cwd=str(cwd))
        try:
            try:
                handle = psutil.Process(proc.pid)
                handle.cpu_affinity(cpus)
                actual_cpus = sorted(handle.cpu_affinity())
                if actual_cpus != cpus:
                    raise RuntimeError(f"CPU affinity mismatch {actual_cpus} != {cpus}")
            except psutil.NoSuchProcess:
                pass
            remaining = max(0.001, budget - (time.perf_counter() - start))
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                _stop_tree(proc.pid)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                timed_out = True
        except BaseException:
            _stop_tree(proc.pid)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            raise
    wall_s = time.perf_counter() - start
    exit_code = proc.returncode
    if timed_out or wall_s > budget:
        timed_out = True
        crashed = False
        status = "TIMEOUT"
    elif exit_code != 0:
        timed_out = False
        crashed = True
        status = "CRASH"
    else:
        timed_out = False
        crashed = False
        status = "OK"
    return {
        "status": status,
        "crashed": crashed,
        "timeout": timed_out,
        "exit_code": exit_code,
        "wall_s": round(float(wall_s), 3),
        "cpus_pinned": len(cpus),
    }


def _grade(inp: Path, data: dict, out_file: Path, exec_info: dict, check_files_fn, margin_audit_fn) -> dict:
    checker_valid = False
    margin_ok = False
    min_gap_lb = None
    raw_n = 0
    raw_util = 0.0
    checker_errors: list[str] = []

    if out_file.exists():
        try:
            v = check_files_fn(inp, out_file)
            checker_valid = bool(v.get("valid", False))
            raw_n = int(v.get("n", 0))
            raw_util = float(v.get("utilization", 0.0))
            checker_errors = [str(e) for e in v.get("errors", [])[:5]]
        except Exception as exc:
            checker_errors = [f"checker_exception: {exc}"]
        if checker_valid:
            try:
                out_data = json.loads(out_file.read_text(encoding="utf-8-sig"))
                aud = margin_audit_fn(data, out_data, required=1.0001)
                margin_ok = bool(aud.get("margin_ok", False))
                lb = aud.get("minimum_gap_lower_bound_mm")
                min_gap_lb = None if lb is None else round(float(lb), 6)
                if not margin_ok and not checker_errors:
                    checker_errors = [f"margin_audit_failed: min_gap_lb={min_gap_lb}"]
            except Exception as exc:
                margin_ok = False
                checker_errors.append(f"margin_audit_exception: {exc}")
    else:
        checker_errors = ["missing_output_file"]

    valid = (exec_info["status"] == "OK") and checker_valid and margin_ok
    scored_n = raw_n if valid else 0
    scored_util = raw_util if valid else 0.0
    return {
        "n": scored_n,
        "utilization": round(scored_util, 6),
        "valid": valid,
        "checker_valid": checker_valid,
        "margin_ok": margin_ok,
        "min_gap_lb_mm": min_gap_lb,
        "raw_n": raw_n,
        "raw_utilization": round(raw_util, 6),
        "checker_errors": checker_errors,
    }


def _parse_stdout_and_metrics(stdout_path: Path, metrics_path: Path) -> dict:
    stdout_obj = None
    stdout_lines = [ln.strip() for ln in stdout_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    if stdout_lines:
        try:
            cand = json.loads(stdout_lines[-1])
            if isinstance(cand, dict):
                stdout_obj = cand
        except Exception:
            stdout_obj = None

    metrics_obj = None
    if metrics_path.is_file():
        try:
            cand = json.loads(metrics_path.read_text(encoding="utf-8"))
            if isinstance(cand, dict):
                metrics_obj = cand
        except Exception:
            metrics_obj = None

    src_obj = stdout_obj if stdout_obj is not None else (metrics_obj or {})
    stdout_matches_metrics = False
    if stdout_obj is not None and metrics_obj is not None:
        check_keys = (
            "n_after_c2r1",
            "excess_n1_after_c2r1",
            "next_branch",
            "n_final",
            "t_reach_final_n",
            "early_exit_excess",
            "early_exit_triggered",
        )
        stdout_matches_metrics = all(stdout_obj.get(k) == metrics_obj.get(k) for k in check_keys)

    return {
        "source": src_obj.get("source"),
        "workers": src_obj.get("workers"),
        "sparrow_ok": src_obj.get("sparrow_ok"),
        "n_after_c2r1": src_obj.get("n_after_c2r1"),
        "excess_n1_after_c2r1": src_obj.get("excess_n1_after_c2r1"),
        "next_branch": src_obj.get("next_branch"),
        "n_final": src_obj.get("n_final"),
        "t_reach_final_n": src_obj.get("t_reach_final_n"),
        "early_exit_excess": src_obj.get("early_exit_excess"),
        "early_exit_triggered": src_obj.get("early_exit_triggered"),
        "c3_ran": src_obj.get("c3_ran"),
        "c1_extended": src_obj.get("c1_extended"),
        "timings": src_obj.get("timings"),
        "stdout_json_ok": stdout_obj is not None,
        "metrics_json_ok": metrics_obj is not None,
        "stdout_matches_metrics": stdout_matches_metrics,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", required=True, help="Comma-separated BTC case IDs")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--budget", type=float, default=120.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--cpus", type=int, default=3)
    args = ap.parse_args()

    pkg = Path(args.pkg).resolve()
    data_dir = Path(args.data_dir).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(pkg / "checker"))
    sys.path.insert(0, str(pkg / "solver"))
    from checker import check_files, load_json_text, parse_instance  # noqa: E402
    from safety import margin_audit  # noqa: E402

    avail = sorted(psutil.Process().cpu_affinity())
    if len(avail) < args.cpus:
        raise RuntimeError(f"Runner has only {len(avail)} CPUs, need {args.cpus}")
    cpus = avail[: args.cpus]
    psutil.Process().cpu_affinity(cpus)

    items = [x.strip() for x in args.items.split(",") if x.strip()]
    rows_path = out_dir / "rows.jsonl"
    rows: list[dict] = []

    for pos, cid in enumerate(items):
        inp = data_dir / f"{cid}.json"
        if not inp.is_file():
            raise FileNotFoundError(f"Missing input {cid}: {inp}")

        data = load_json_text(inp.read_text(encoding="utf-8-sig"))
        inst = parse_instance(data)
        upper_bound_u = int(math.floor(data["L"] * data["W"] / inst.kit_area))

        # Balanced rotation of (A, B, C) order per case on the same runner
        rot = pos % 3
        ordered = VARIANTS[rot:] + VARIANTS[:rot]

        for order_pos, (ver_name, extra_args) in enumerate(ordered, start=1):
            work_tmp = out_dir / f"_tmp_{cid}_{ver_name}"
            if work_tmp.exists():
                shutil.rmtree(work_tmp)
            work_tmp.mkdir(parents=True, exist_ok=True)
            out_file = work_tmp / "out.json"
            stdout_file = work_tmp / "stdout.log"
            stderr_file = work_tmp / "stderr.log"

            cmd = [
                sys.executable,
                str(pkg / "solver" / "solve.py"),
                "--input",
                str(inp),
                "--output",
                str(out_file),
                "--budget",
                str(int(args.budget)),
                "--seed",
                str(args.seed),
                *extra_args,
            ]
            exec_info = _run_solver(cmd, args.budget, cpus, pkg, stdout_file, stderr_file)
            grade = _grade(inp, data, out_file, exec_info, check_files, margin_audit)
            diag = _parse_stdout_and_metrics(stdout_file, out_file.with_suffix(".metrics.json"))

            row = {
                "case_id": cid,
                "variant": ver_name,
                "extra_args": extra_args,
                "run_order": order_pos,
                "seed": args.seed,
                "budget_s": args.budget,
                "cpus": args.cpus,
                "repo": args.repo,
                "slot": args.slot,
                "n": grade["n"],
                "raw_n": grade["raw_n"],
                "utilization": grade["utilization"],
                "valid": grade["valid"],
                "checker_valid": grade["checker_valid"],
                "margin_ok": grade["margin_ok"],
                "min_gap_lb_mm": grade["min_gap_lb_mm"],
                "upper_bound_U": upper_bound_u,
                "checker_errors": grade["checker_errors"],
                "wall_s": exec_info["wall_s"],
                "exit_code": exec_info["exit_code"],
                "status": exec_info["status"],
                "crashed": exec_info["crashed"],
                "timeout": exec_info["timeout"],
                **diag,
            }
            rows.append(row)
            print(
                json.dumps(
                    {
                        k: row[k]
                        for k in (
                            "case_id",
                            "variant",
                            "n",
                            "valid",
                            "wall_s",
                            "n_after_c2r1",
                            "excess_n1_after_c2r1",
                            "next_branch",
                            "t_reach_final_n",
                            "early_exit_triggered",
                            "stdout_matches_metrics",
                        )
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            shutil.rmtree(work_tmp, ignore_errors=True)

        with rows_path.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
