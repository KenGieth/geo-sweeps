"""T1c Step 1 (Shapely true gap measurement) + Step 2 (3 Sparrow init_loss probes) for one case."""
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
from t1b_run_variant import _probe_init_loss  # noqa: E402


def prepare_base_warm_doc(prep: dict[str, Any]) -> dict[str, Any]:
    """Build the same base unpadded warm doc used by V2p (strip_width >= start_len)."""
    base_doc = copy.deepcopy(prep["warm_doc"])
    base_doc["solution"]["strip_width"] = float(
        max(float(prep["start_len"]), float(base_doc["solution"]["strip_width"]))
    )
    return base_doc


def run_three_probes(
    sparrow_exe: Path,
    base_doc: dict[str, Any],
    work: Path,
) -> dict[str, dict[str, Any]]:
    """Run P-simpl (1.021, simpl), P-exact (1.021, exact), and P-s1005 (1.005, simpl)."""
    sep_orig = float(base_doc.get("min_item_separation", parity.SEP))
    pad_orig = tc.pad_warm(base_doc, sep=sep_orig)

    doc_s1005 = tc.set_doc_separation(base_doc, 1.005)
    pad_s1005 = tc.pad_warm(doc_s1005, sep=1.005)

    specs = [
        ("P-simpl", pad_orig, False, sep_orig),
        ("P-exact", pad_orig, True, sep_orig),
        ("P-s1005", pad_s1005, False, 1.005),
    ]
    out: dict[str, dict[str, Any]] = {}
    for name, pdoc, exact_geom, sep_val in specs:
        t0 = time.perf_counter()
        il, il_s = _probe_init_loss(sparrow_exe, pdoc, work / f"probe_{name}", exact_geom=exact_geom)
        out[name] = {
            "init_loss": il,
            "init_loss_str": il_s,
            "exact_geom": exact_geom,
            "min_item_separation": sep_val,
            "probe_wall_s": round(time.perf_counter() - t0, 3),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="Path to cohort plan JSON")
    parser.add_argument("--prep", required=True, help="Path to Step 1 prep JSON bundle (reused from T1)")
    parser.add_argument("--sparrow-parity", required=True, help="Path to C4-patched Sparrow binary")
    parser.add_argument("--out", required=True, help="Output JSONL diagnostic row path")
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

    base_doc = prepare_base_warm_doc(prep)

    # Step 1: exact Shapely gap measurement on unpadded real coordinates
    t0 = time.perf_counter()
    gap_stats = tc.measure_warm_strip_gaps(data, base_doc)
    step1_s = round(time.perf_counter() - t0, 3)

    # Step 2: 3 Sparrow probes on Actions
    work = Path(f"_t1c_diag_{prep['case_id']}")
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    probes = run_three_probes(Path(args.sparrow_parity), base_doc, work)
    shutil.rmtree(work, ignore_errors=True)

    row = {
        "case": prep["case_id"],
        "cohort": prep["cohort"],
        "case_index": int(prep["case_index"]),
        "target_n": int(prep["target_n"]),
        "L": int(prep["L"]),
        "start_len": float(prep["start_len"]),
        "initial_excess": float(prep["initial_excess"]),
        "warm_sep": float(base_doc.get("min_item_separation", parity.SEP)),
        "true_min_gap": gap_stats["true_min_gap"],
        "min_wall_gap": gap_stats["min_wall_gap"],
        "n_pairs_below_1.02": gap_stats["n_pairs_below_1.02"],
        "n_pairs_below_1.0": gap_stats["n_pairs_below_1.0"],
        "n_items": gap_stats["n_items"],
        "step1_wall_s": step1_s,
        "probes": probes,
        "cpus": cpus,
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    print(
        f"[T1C DIAG] {prep['case_id']} true_min_gap={gap_stats['true_min_gap']:.6f} "
        f"wall={gap_stats['min_wall_gap']:.6f} <1.02={gap_stats['n_pairs_below_1.02']} "
        f"<1.0={gap_stats['n_pairs_below_1.0']} | "
        f"P-simpl={probes['P-simpl']['init_loss_str']} "
        f"P-exact={probes['P-exact']['init_loss_str']} "
        f"P-s1005={probes['P-s1005']['init_loss_str']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
