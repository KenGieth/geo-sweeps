"""Default solver (15/12/2026): parity_i1 (all I1a-I1d enabled, 103s C3 / 107s final caps, 120s budget).

Usage: python solver/solve.py --input in.json --output out.json [--budget 120] [--seed 42] [--threads 3]
Legacy default (PackingSolver hybrid gap102) is preserved at solver/solve_legacy.py.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

SOLVER_DIR = Path(__file__).resolve().parent
PARITY_I1_DIR = SOLVER_DIR / "parity_i1"
SPARROW_BIN = PARITY_I1_DIR / "bin" / "sparrow_i1"
PS_NATIVE_BIN = SOLVER_DIR / "PS_WARM" / "bin" / "rebuilt_irregular"

if os.name != "nt":
    if SPARROW_BIN.exists():
        bin_str = str(SPARROW_BIN)
        os.environ.setdefault("SPARROW_I1_EXE", bin_str)
        os.environ.setdefault("SPARROW_PARITY_EXE", bin_str)
        os.environ.setdefault("SPARROW_BLOCK_EXE", bin_str)
        os.environ.setdefault("SPARROW_GROW_EXE", bin_str)
    if PS_NATIVE_BIN.exists():
        os.environ.setdefault("PS_NATIVE_EXE", str(PS_NATIVE_BIN))
os.environ.setdefault("SBLOCK_SHRINK", ".002")

sys.path.insert(0, str(SOLVER_DIR))
sys.path.insert(0, str(PARITY_I1_DIR))
import parity_i1  # noqa: E402


def _normalize_args(argv: list[str]) -> list[str]:
    """Accept legacy --threads flag cleanly and apply measured defaults (budget=120, seed=42, all I1 ON)."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--threads":
            i += 2
            continue
        if tok.startswith("--threads="):
            i += 1
            continue
        out.append(tok)
        i += 1
    if "--budget" not in out and not any(a.startswith("--budget=") for a in out):
        out += ["--budget", "120"]
    if "--seed" not in out and not any(a.startswith("--seed=") for a in out):
        out += ["--seed", "42"]
    return out


if __name__ == "__main__":
    sys.argv = [sys.argv[0]] + _normalize_args(sys.argv[1:])
    raise SystemExit(parity_i1.main())
