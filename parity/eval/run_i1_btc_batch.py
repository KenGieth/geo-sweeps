"""Run paired default (solver/solve.py) vs parity_i1 on a batch of BTC790 or BTC210 cases."""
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


def _allowed_shas(case: dict[str, Any]) -> set[str]:
    return {s for s in (case.get("input_sha256"), case.get("canonical_input_sha256")) if s}


def _find_input_file(data_dir: Path, case: dict[str, Any]) -> Path:
    allowed = _allowed_shas(case)
    p = data_dir / case["file"]
    if p.exists() and (not allowed or sha256_file(p) in allowed):
        return p
    # Fallback search by filename when dataset-v1.tar.enc extracts under data/test_locked/
    matches = list(ROOT.rglob(case["file"]))
    for m in matches:
        if m.is_file() and (not allowed or sha256_file(m) in allowed):
            return m
    raise FileNotFoundError(f"Input missing for {case['id']} ({case['file']}) under {data_dir}")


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
        os.environ["PS_NATIVE_EXE"] = str((ROOT / "lib/m_warm/bin/rebuilt_irregular").resolve())
        if method == "default":
            # Exact mirror of solver/solve.py: solver_v2 --profile gap102 --rot-mode hybrid --budget 105 --seed 42 --threads 3
            for k in ("SPARROW_I1_EXE", "SPARROW_PARITY_EXE", "SPARROW_BLOCK_EXE", "SPARROW_GROW_EXE", "SBLOCK_SHRINK"):
                os.environ.pop(k, None)
            cmd = [
                sys.executable,
                str((ROOT / "lib/m_arch/solver_v2.py").resolve()),
                "--input",
                str(inp_path.resolve()),
                "--output",
                str(out_json.resolve()),
                "--profile",
                "gap102",
                "--rot-mode",
                "hybrid",
                "--budget",
                "105",
                "--seed",
                str(seed),
                "--threads",
                "3",
            ]
        elif method == "parity_i1":
            exe_str = str(sparrow_i1.resolve())
            os.environ["SBLOCK_SHRINK"] = ".002"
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
        else:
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
        "source_stage": meta.get("source"),
        "c3_ran": meta.get("c3_ran"),
        "timings": meta.get("timings"),
        "cpus": cpus,
        "hostname": platform.node(),
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
    }
    print(
        f"[BTC {cohort}] #{case_index:03d} {case['id']} {method:9s}: n={row['n']:2d} util={row['utilization']*100:5.2f}% "
        f"valid={row['valid']} margin={row['margin_ok']} wall={row['wall_seconds']:6.2f}s",
        flush=True,
    )
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True, choices=["btc790", "btc210"])
    parser.add_argument("--plan", required=True)
    parser.add_argument("--indices", required=True, help="Comma-separated 0-based indices into cohort cases")
    parser.add_argument("--sparrow-i1", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--allow-locked", action="store_true")
    args = parser.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    if args.cohort == "btc790":
        cases = plan["cases"]
        assert len(cases) == 790
        assert all(c.get("split") != "test_locked" for c in cases)
        data_dir = ROOT / plan["data_dir"]
    else:
        assert args.allow_locked, "Refusing to run btc210 locked cohort without --allow-locked"
        cases = [c for c in plan["cases"] if c.get("source") == "BTC"]
        assert len(cases) == 210
        assert all(c.get("split") == "test_locked" for c in cases)
        data_dir = ROOT / plan["data_dir"]

    cpus = sorted(psutil.Process().cpu_affinity())[:3]
    assert len(cpus) == 3, f"Expected 3 CPUs, got {cpus}"

    indices = [int(tok.strip()) for tok in args.indices.split(",") if tok.strip()]
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()

    sparrow_i1 = Path(args.sparrow_i1)
    for ci in indices:
        case = cases[ci]
        inp_path = _find_input_file(data_dir, case)
        allowed_shas = _allowed_shas(case)
        if allowed_shas:
            assert sha256_file(inp_path) in allowed_shas, f"SHA mismatch for {case['id']}"

        methods = ["default", "parity_i1"] if (ci % 2 == 0) else ["parity_i1", "default"]
        work_base = ROOT / "_i1_btc_work" / f"{args.cohort}_{ci}"
        if work_base.exists():
            shutil.rmtree(work_base, ignore_errors=True)

        case_rows = [
            _run_one_method(m, case, ci, args.cohort, inp_path, sparrow_i1, args.seed, cpus, work_base / m)
            for m in methods
        ]
        with out_path.open("a", encoding="utf-8") as f:
            for r in case_rows:
                f.write(json.dumps(r) + "\n")
        shutil.rmtree(work_base, ignore_errors=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
