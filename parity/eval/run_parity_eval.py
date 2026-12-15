"""Run Part 3 parity evaluation (DEV40 paired with control90, or REF33 parity-only) on one case."""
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
        verdict = {"valid": False, "n": 0, "WA": float(data["L"] * data["W"]), "utilization": 0.0, "errors": [{"code": "MISSING", "message": "output.json missing"}]}
    score = scored_verdict(parse_instance(data), verdict, execution)
    try:
        audit = margin_audit(data, json.loads(out_path.read_text(encoding="utf-8")), required=1.0001) if out_path.exists() else {"checker_valid": False, "margin_ok": False}
    except (OSError, ValueError) as exc:
        audit = {"checker_valid": False, "margin_ok": False, "error": str(exc)}
    return {
        **score,
        "valid": bool(verdict.get("valid", False)),
        "margin_ok": bool(audit.get("margin_ok", False)),
        "minimum_gap_lower_bound_mm": audit.get("minimum_gap_lower_bound_mm"),
        "checker_errors": verdict.get("errors", [])[:5],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True, choices=["dev40", "reference"])
    parser.add_argument("--plan", required=True, help="Path to plan JSON")
    parser.add_argument("--case-index", type=int, required=True, help="0-based index into plan['cases']")
    parser.add_argument("--sparrow-parity", required=True, help="Path to C4-patched Sparrow binary")
    parser.add_argument("--c1-mode", default="A", choices=["A", "B", "C", "D"])
    parser.add_argument("--out", required=True, help="Output JSONL path")
    args = parser.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    case = plan["cases"][args.case_index]
    assert case.get("split") != "test_locked", "Refusing to run locked case"

    cpus = sorted(psutil.Process().cpu_affinity())[:3]
    assert len(cpus) == 3, f"Expected 3 CPUs, got {cpus}"

    inp_path = ROOT / plan["data_dir"] / case["file"]
    assert inp_path.exists(), f"Input missing: {inp_path}"
    if case.get("input_sha256"):
        assert sha256_file(inp_path) == case["input_sha256"], f"SHA mismatch for {case['id']}"

    methods = ["control90", "parity"] if args.cohort == "dev40" else ["parity"]
    if len(methods) == 2 and (args.case_index % 2 == 1):
        methods = ["parity", "control90"]

    rows: list[dict[str, Any]] = []
    work_base = ROOT / "_parity_eval_work" / case["id"]
    if work_base.exists():
        shutil.rmtree(work_base, ignore_errors=True)

    for method in methods:
        work = work_base / method
        work.mkdir(parents=True, exist_ok=True)
        out_json = work / "output.json"

        env_backup = dict(os.environ)
        try:
            os.environ["SBLOCK_SHRINK"] = ".002"
            if method == "control90":
                os.environ["PS_NATIVE_EXE"] = str((ROOT / "lib/m_warm/bin/rebuilt_irregular").resolve())
                os.environ["SPARROW_BLOCK_EXE"] = str((ROOT / "budget31v2/native/sparrow_deadline").resolve())
                os.environ["SPARROW_GROW_EXE"] = str((ROOT / "budget31v2/native/sparrow_deadline").resolve())
                os.environ.pop("SPARROW_PARITY_EXE", None)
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
                    "42",
                ]
            else:
                os.environ["PS_NATIVE_EXE"] = str((ROOT / "lib/m_warm/bin/rebuilt_irregular").resolve())
                os.environ["SPARROW_PARITY_EXE"] = str(Path(args.sparrow_parity).resolve())
                os.environ["SPARROW_BLOCK_EXE"] = str(Path(args.sparrow_parity).resolve())
                os.environ["SPARROW_GROW_EXE"] = str(Path(args.sparrow_parity).resolve())
                cmd = [
                    sys.executable,
                    str((ROOT / "lib/m_arch/parity.py").resolve()),
                    "--input",
                    str(inp_path.resolve()),
                    "--output",
                    str(out_json.resolve()),
                    "--budget",
                    "120",
                    "--seed",
                    "42",
                    "--c1-mode",
                    args.c1_mode,
                ]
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
            "cohort": args.cohort,
            "case_index": args.case_index,
            "case_id": case["id"],
            "source": case.get("source"),
            "family": case.get("family"),
            "split": case.get("split"),
            "method": method,
            "seed": 42,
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
            "c1_mode": meta.get("c1_mode"),
            "c3_ran": meta.get("c3_ran"),
            "c1_extended": meta.get("c1_extended"),
            "c4_exact_geom": meta.get("c4_exact_geom"),
            "source_stage": meta.get("source"),
            "timings": meta.get("timings"),
            "c3_initial_excess": meta.get("log", {}).get("c3_initial_excess") if isinstance(meta.get("log"), dict) else None,
            "c2_info": meta.get("log", {}).get("c2") if isinstance(meta.get("log"), dict) else None,
            "cpus": cpus,
            "hostname": platform.node(),
            "repository": os.environ.get("GITHUB_REPOSITORY"),
            "run_id": os.environ.get("GITHUB_RUN_ID"),
        }
        rows.append(row)
        print(
            f"[EVAL {args.cohort}] {case['id']} {method}: n={row['n']} valid={row['valid']} "
            f"margin_ok={row['margin_ok']} wall={row['wall_seconds']}s c3_ran={row['c3_ran']} timings={row['timings']}",
            flush=True,
        )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    shutil.rmtree(work_base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
