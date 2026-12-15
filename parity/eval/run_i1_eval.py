"""Run Part C evaluation (REF33x3 paired with control90, DEV40 paired, or REF33 ablation) on one task."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
from typing import Any

import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT / "budget31"),
    str(ROOT / "lib" / "m_check"),
    str(ROOT / "lib" / "m_arch"),
]
from benchmark_fair import run_process, scored_verdict  # noqa: E402
from checker import check_files, parse_instance  # noqa: E402
from safety import margin_audit  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def grade_output(inp_path: Path, out_path: Path, execution: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(inp_path.read_text(encoding="utf-8-sig"))
    if out_path.exists():
        verdict = check_files(inp_path, out_path)
    else:
        verdict = {
            "valid": False,
            "n": 0,
            "WA": float(data["L"] * data["W"]),
            "utilization": 0.0,
            "errors": [{"code": "MISSING", "message": "output.json missing"}],
        }
    score = scored_verdict(parse_instance(data), verdict, execution)
    try:
        audit = (
            margin_audit(data, json.loads(out_path.read_text(encoding="utf-8")), required=1.0001)
            if out_path.exists()
            else {"checker_valid": False, "margin_ok": False}
        )
    except (OSError, ValueError) as exc:
        audit = {"checker_valid": False, "margin_ok": False, "error": str(exc)}
    return {
        **score,
        "valid": bool(verdict.get("valid", False)),
        "margin_ok": bool(audit.get("margin_ok", False)),
        "minimum_gap_lower_bound_mm": audit.get("minimum_gap_lower_bound_mm"),
        "checker_errors": verdict.get("errors", [])[:5],
    }


def _run_one_method(
    method: str,
    case: dict[str, Any],
    case_index: int,
    cohort: str,
    inp_path: Path,
    sparrow_i1: Path,
    seed: int,
    cpus: list[int],
    work: Path,
) -> dict[str, Any]:
    work.mkdir(parents=True, exist_ok=True)
    out_json = work / "output.json"

    env_backup = dict(os.environ)
    try:
        os.environ["SBLOCK_SHRINK"] = ".002"
        os.environ["PS_NATIVE_EXE"] = str((ROOT / "lib/m_warm/bin/rebuilt_irregular").resolve())
        if method == "control90":
            os.environ["SPARROW_BLOCK_EXE"] = str((ROOT / "budget31v2/native/sparrow_deadline").resolve())
            os.environ["SPARROW_GROW_EXE"] = str((ROOT / "budget31v2/native/sparrow_deadline").resolve())
            os.environ.pop("SPARROW_PARITY_EXE", None)
            os.environ.pop("SPARROW_I1_EXE", None)
            cmd = [
                sys.executable,
                str((ROOT / "lib/m_arch/e2e_solver.py").resolve()),
                "--input",
                str(inp_path.resolve()),
                "--output",
                str(out_json.resolve()),
                "--budget",
                "120",
                "--seed",
                str(seed),
            ]
        else:
            exe_str = str(sparrow_i1.resolve())
            os.environ["SPARROW_I1_EXE"] = exe_str
            os.environ["SPARROW_PARITY_EXE"] = exe_str
            os.environ["SPARROW_BLOCK_EXE"] = exe_str
            os.environ["SPARROW_GROW_EXE"] = exe_str
            cmd = [
                sys.executable,
                str((ROOT / "lib/m_arch/parity_i1.py").resolve()),
                "--input",
                str(inp_path.resolve()),
                "--output",
                str(out_json.resolve()),
                "--budget",
                "120",
                "--seed",
                str(seed),
                "--c1-mode",
                "A",
            ]
            if method == "no_i1a":
                cmd.append("--no-i1a")
            elif method == "no_i1b":
                cmd.append("--no-i1b")
            elif method == "no_i1c":
                cmd.append("--no-i1c")
            elif method == "no_i1d":
                cmd.append("--no-i1d")
            elif method != "parity_i1":
                raise ValueError(f"Unknown method: {method}")

        execution = run_process(cmd, 120, cpus, work / "process.log")
    finally:
        os.environ.clear()
        os.environ.update(env_backup)

    graded = grade_output(inp_path, out_json, execution)
    metrics_path = out_json.with_suffix(".metrics.json")
    meta: dict[str, Any] = {}
    if metrics_path.exists():
        try:
            meta = json.loads(metrics_path.read_text(encoding="utf-8"))
        except ValueError:
            meta = {}

    row = {
        "cohort": cohort,
        "case_index": case_index,
        "case_id": case["id"],
        "source": case.get("source"),
        "family": case.get("family"),
        "split": case.get("split"),
        "method": method,
        "seed": seed,
        "budget_seconds": 120,
        "n": int(graded["n"]),
        "WA": float(graded["WA"]),
        "utilization": float(graded["utilization"]),
        "accepted": bool(graded["accepted"]),
        "valid": bool(graded["valid"]),
        "margin_ok": bool(graded["margin_ok"]),
        "minimum_gap_lower_bound_mm": graded["minimum_gap_lower_bound_mm"],
        "checker_errors": graded["checker_errors"],
        "wall_seconds": round(float(execution["wall_seconds"]), 3),
        "execution_status": execution["status"],
        "returncode": execution["returncode"],
        "flags": meta.get("flags"),
        "c3_ran": meta.get("c3_ran"),
        "c1_extended": meta.get("c1_extended"),
        "source_stage": meta.get("source"),
        "timings": meta.get("timings"),
        "c3_initial_excess": meta.get("log", {}).get("c3_initial_excess") if isinstance(meta.get("log"), dict) else None,
        "c3_events": meta.get("log", {}).get("c3") if isinstance(meta.get("log"), dict) else None,
        "cpus": cpus,
        "hostname": platform.node(),
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
    }
    print(
        f"[I1 {cohort}] {case['id']} s={seed} {method}: n={row['n']} valid={row['valid']} "
        f"margin_ok={row['margin_ok']} wall={row['wall_seconds']}s c3_ran={row['c3_ran']} stage={row['source_stage']}",
        flush=True,
    )
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True, choices=["dev40", "reference"])
    parser.add_argument("--mode", required=True, choices=["paired", "ablation"])
    parser.add_argument("--plan", required=True)
    parser.add_argument("--task", required=True, help="For paired: 'case_index-seed'; for ablation: 'case_index-method'")
    parser.add_argument("--sparrow-i1", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    parts = args.task.split("-", 1)
    assert len(parts) == 2, f"Invalid task format: {args.task}"
    case_index = int(parts[0])
    if args.mode == "paired":
        seed = int(parts[1])
        methods = ["control90", "parity_i1"] if ((case_index + seed) % 2 == 0) else ["parity_i1", "control90"]
    else:
        seed = 42
        methods = [parts[1]]

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    case = plan["cases"][case_index]
    assert case.get("split") != "test_locked", "Refusing to run locked case"

    cpus = sorted(psutil.Process().cpu_affinity())[:3]
    assert len(cpus) == 3, f"Expected 3 CPUs, got {cpus}"

    inp_path = ROOT / plan["data_dir"] / case["file"]
    assert inp_path.exists(), f"Input missing: {inp_path}"
    if case.get("input_sha256"):
        assert sha256_file(inp_path) == case["input_sha256"], f"SHA mismatch for {case['id']}"

    work_base = ROOT / "_i1_eval_work" / f"{case['id']}_{args.task}"
    if work_base.exists():
        shutil.rmtree(work_base, ignore_errors=True)

    rows = [
        _run_one_method(m, case, case_index, args.cohort, inp_path, Path(args.sparrow_i1), seed, cpus, work_base / m)
        for m in methods
    ]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    shutil.rmtree(work_base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
