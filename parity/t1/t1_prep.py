"""Step 1 of T1: run parity C1+C2 once per case (~60s, 3 CPU, seed 42) to save the shared n+1 warm-start strip."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time

import psutil

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import t1_common as tc  # noqa: E402
from t1_common import core, parity, sb, st, sw  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True, choices=["reference", "dev40"])
    parser.add_argument("--plan", required=True, help="Path to plan JSON")
    parser.add_argument("--case-index", type=int, required=True, help="0-based index into plan['cases']")
    parser.add_argument("--sparrow-parity", required=True, help="Path to C4-patched Sparrow binary")
    parser.add_argument("--out", required=True, help="Path to write prep JSON bundle")
    parser.add_argument("--c1-seconds", type=float, default=57.0, help="Time budget for C1 block building (~60s total)")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    # Pin 3 deterministic CPUs
    proc = psutil.Process()
    avail = sorted(proc.cpu_affinity())
    cpus = avail[:3]
    assert len(cpus) == 3, f"Expected 3 CPUs, got {cpus}"
    proc.cpu_affinity(cpus)

    os.environ["SPARROW_PARITY_EXE"] = str(Path(args.sparrow_parity).resolve())
    os.environ["SPARROW_BLOCK_EXE"] = str(Path(args.sparrow_parity).resolve())
    os.environ["SPARROW_GROW_EXE"] = str(Path(args.sparrow_parity).resolve())
    os.environ["SBLOCK_SHRINK"] = ".002"

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    case = plan["cases"][args.case_index]
    assert case.get("split") != "test_locked", "Refusing to access locked case"

    # Locate data file relative to plan/repo root
    root = Path(args.plan).resolve().parents[2]
    inp_path = root / plan["data_dir"] / case["file"]
    assert inp_path.exists(), f"Input not found: {inp_path}"
    if case.get("input_sha256"):
        assert sha256_file(inp_path) == case["input_sha256"], f"SHA mismatch for {case['id']}"

    data = json.loads(inp_path.read_text(encoding="utf-8-sig"))
    L = float(data["L"])
    W = float(data["W"])

    t0 = time.perf_counter()
    work = Path("_t1_prep_work") / case["id"]
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    # Match parity.py exactly: baseline -> C1 (mode A, --workers 3) -> C2 -> target_n = best_n + 1
    _, base_v, _ = parity.safe_baseline(data)
    best_n = int(base_v.get("n", 0))

    npk = sum(int(p["quantity"]) for p in data["pieces"])
    ub = math.floor(L * W / core.kit_area(data))
    ks = [k for k in range(1, 5) if k * npk <= 96 and k <= ub] or [1]

    c1_deadline = time.perf_counter() + float(args.c1_seconds)
    blocks_by_k, _ = parity.build_blocks_c1(data, ks, c1_deadline, args.seed, work, mode="A", round_tag="r1")
    blocks = [blocks_by_k[k] for k in sorted(blocks_by_k)]
    assert blocks, f"C1 produced no blocks for {case['id']}"

    variants = parity._prepare_block_variants(data, blocks)
    placed_n, len_n, comp_n, _ = parity.compose_blocks_c2(data, blocks, variants, target_n=None, fallback_budget=5.0)
    if placed_n is not None and len_n <= L + 1e-6:
        doc_n = st.warm_doc(data, placed_n, comp_n)
        ok_n, v_n, _ = parity.check_with_margin(data, sb.to_output(data, doc_n))
        if ok_n and int(v_n["n"]) > best_n:
            best_n = int(v_n["n"])

    # Match parity.py: if profile interlocking already fits best_n + 1 inside L, adopt it first
    while best_n + 1 <= ub:
        p_plus, len_plus, n_plus, _ = parity.compose_blocks_c2(
            data, blocks, variants, target_n=best_n + 1, fallback_budget=2.0
        )
        if p_plus is not None and n_plus == best_n + 1 and len_plus <= L + 1e-6:
            doc_p = st.warm_doc(data, p_plus, n_plus)
            ok_p, v_p, _ = parity.check_with_margin(data, sb.to_output(data, doc_p))
            if ok_p and int(v_p["n"]) == best_n + 1:
                best_n = best_n + 1
                continue
        break

    target_n = best_n + 1
    warm_doc, start_len, blocks_meta, c2_method = tc.compose_n1_with_block_meta(data, blocks, variants, target_n)
    initial_excess = float(start_len) / L - 1.0
    prep_wall = time.perf_counter() - t0

    bundle = {
        "case_id": case["id"],
        "cohort": args.cohort,
        "case_index": int(args.case_index),
        "L": int(data["L"]),
        "W": int(data["W"]),
        "base_n": int(best_n),
        "target_n": int(target_n),
        "start_len": round(float(start_len), 6),
        "initial_excess": round(float(initial_excess), 8),
        "c2_method": c2_method,
        "prep_wall_s": round(float(prep_wall), 3),
        "cpus": cpus,
        "blocks_meta": blocks_meta,
        "warm_doc": warm_doc,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(bundle), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    print(
        f"[T1 PREP] {case['id']} ({args.cohort}:{args.case_index}) base_n={best_n} target_n={target_n} "
        f"start_len={start_len:.2f} excess={initial_excess*100:+.3f}% blocks={len(blocks_meta)} wall={prep_wall:.1f}s",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
