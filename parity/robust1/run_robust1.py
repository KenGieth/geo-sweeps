"""Unified runner for ROBUST1_SPEC (thanh10, edge3, edge1, btc100, thanh100)."""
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


def _run_solver(cmd: list[str], budget: float, cpus: list[int], cwd: Path, log_path: Path) -> dict:
    start = time.perf_counter()
    timed_out = False
    crashed = False
    actual_cpus = None
    with log_path.open("w", encoding="utf-8", errors="replace") as fh:
        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=str(cwd))
        try:
            try:
                handle = psutil.Process(proc.pid)
                handle.cpu_affinity(cpus)
                actual_cpus = sorted(handle.cpu_affinity())
                if actual_cpus != cpus:
                    raise RuntimeError(f"CPU affinity mismatch {actual_cpus} != {cpus}")
            except psutil.NoSuchProcess:
                actual_cpus = cpus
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


def _extract_metrics_diag(metrics_path: Path) -> dict:
    if not metrics_path.is_file():
        return {}
    try:
        m = json.loads(metrics_path.read_text(encoding="utf-8"))
        lg = m.get("log") or {}
        return {
            "source": m.get("source"),
            "workers": m.get("workers", lg.get("workers")),
            "sparrow_ok": m.get("sparrow_ok", lg.get("sparrow_ok")),
            "c1_reject_reasons": lg.get("c1_reject_reasons") or m.get("c1_reject_reasons") or {},
            "c1_proxy_reject_reasons": lg.get("c1_proxy_reject_reasons") or {},
            "c1_proxy": lg.get("c1_proxy"),
            "legacy_fallback": lg.get("legacy_fallback"),
            "sparrow_check_fallback": lg.get("sparrow_check_fallback"),
            "w_gt_l_swapped": m.get("w_gt_l_swapped", lg.get("w_gt_l_swapped")),
            "reached_ub": lg.get("reached_ub", False),
            "c3_ran": m.get("c3_ran"),
            "c1_extended": m.get("c1_extended"),
            "timings": m.get("timings"),
        }
    except Exception:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", required=True, choices=["thanh10", "edge3", "edge1", "btc100", "thanh100"])
    ap.add_argument("--items", required=True, help="Comma-separated item identifiers")
    ap.add_argument("--cases-json", default="parity/thanh100/cases.json")
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--old-pkg", required=True)
    ap.add_argument("--new-pkg", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--repo", default="")
    ap.add_argument("--budget", type=float, default=120.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--cpus", type=int, default=3)
    ap.add_argument("--paired", type=int, default=1)
    args = ap.parse_args()

    old_pkg = Path(args.old_pkg).resolve()
    new_pkg = Path(args.new_pkg).resolve()
    data_dir = Path(args.data_dir).resolve()
    out_dir = Path(args.out_dir).resolve()
    logs_dir = out_dir / "logs"
    out_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    sys.path[:0] = [str(old_pkg / "checker"), str(old_pkg / "solver")]
    from checker import check_files, load_json_text, parse_instance  # noqa: E402
    from safety import margin_audit  # noqa: E402

    avail = sorted(psutil.Process().cpu_affinity())
    if len(avail) < args.cpus:
        raise RuntimeError(f"Runner has only {len(avail)} CPUs, need {args.cpus}")
    cpus = avail[: args.cpus]
    psutil.Process().cpu_affinity(cpus)

    thanh_cases = None
    if args.suite in ("thanh10", "thanh100"):
        thanh_cases = json.loads(Path(args.cases_json).read_text(encoding="utf-8"))

    items = [x.strip() for x in args.items.split(",") if x.strip()]
    rows_path = out_dir / "rows.jsonl"
    rows: list[dict] = []

    for pos, raw_item in enumerate(items):
        meta_extra: dict = {}
        if args.suite in ("thanh10", "thanh100"):
            idx = int(raw_item)
            entry = thanh_cases[idx]
            inp = data_dir / entry["set"] / entry["file"]
            item_key = f"{entry['set']}/{entry['file']}"
            safe_slug = f"c{idx:03d}"
            meta_extra = {"case_idx": idx, "set": entry["set"], "class": entry["class"], "file": entry["file"]}
        elif args.suite in ("edge3", "edge1"):
            inp = data_dir / raw_item
            item_key = raw_item
            safe_slug = raw_item.replace(".json", "")
            meta_extra = {"file": raw_item}
        else:  # btc100
            cid = raw_item
            inp = data_dir / f"{cid}.json"
            item_key = cid
            safe_slug = cid
            meta_extra = {"case_id": cid}

        if not inp.is_file():
            raise FileNotFoundError(f"Missing input {item_key}: {inp}")

        data = load_json_text(inp.read_text(encoding="utf-8-sig"))
        inst = parse_instance(data)
        upper_bound_u = int(math.floor(data["L"] * data["W"] / inst.kit_area))

        if args.paired:
            versions = [("new", new_pkg), ("old", old_pkg)]
            if pos % 2 == 1:
                versions.reverse()
        else:
            versions = [("new", new_pkg)]

        for order_pos, (ver_name, pkg_path) in enumerate(versions, start=1):
            work_tmp = out_dir / f"_tmp_{safe_slug}_{ver_name}"
            if work_tmp.exists():
                shutil.rmtree(work_tmp)
            work_tmp.mkdir(parents=True, exist_ok=True)
            out_file = work_tmp / "out.json"
            log_file = logs_dir / f"{args.suite}_{safe_slug}_{ver_name}.log"

            cmd = [
                sys.executable,
                str(pkg_path / "solver" / "solve.py"),
                "--input",
                str(inp),
                "--output",
                str(out_file),
                "--seed",
                str(args.seed),
            ]
            exec_info = _run_solver(cmd, args.budget, cpus, pkg_path, log_file)
            grade = _grade(inp, data, out_file, exec_info, check_files, margin_audit)
            diag = _extract_metrics_diag(out_file.with_suffix(".metrics.json"))

            row = {
                "suite": args.suite,
                "item_key": item_key,
                **meta_extra,
                "version": ver_name,
                "cpus": args.cpus,
                "n": grade["n"],
                "utilization": grade["utilization"],
                "valid": grade["valid"],
                "checker_valid": grade["checker_valid"],
                "margin_ok": grade["margin_ok"],
                "min_gap_lb_mm": grade["min_gap_lb_mm"],
                "wall_s": exec_info["wall_s"],
                "exit_code": exec_info["exit_code"],
                "status": exec_info["status"],
                "crashed": exec_info["crashed"],
                "timeout": exec_info["timeout"],
                "upper_bound_U": upper_bound_u,
                "raw_n": grade["raw_n"],
                "checker_errors": grade["checker_errors"],
                "run_order": order_pos,
                "repo": args.repo,
                "log_file": log_file.name,
                **diag,
            }
            if args.suite == "thanh10" and ver_name == "new":
                plogs = {}
                for pl in sorted((work_tmp / "work").rglob("process.log")):
                    plogs[pl.parent.name] = pl.read_text(encoding="utf-8", errors="replace")[-600:]
                (logs_dir / f"{args.suite}_{safe_slug}_plogs.json").write_text(json.dumps(plogs, indent=2), encoding="utf-8")
            rows.append(row)
            print(
                json.dumps(
                    {k: v for k, v in row.items() if k not in ("timings", "c1_proxy")},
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
