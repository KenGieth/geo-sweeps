"""Aggregate results/t1b/T1B_ROWS.jsonl (with T1 reference rows) into results/t1b/T1B_SUMMARY.md."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

T1B_VARIANTS = ("V0p", "V2p", "V3p", "V2p-60")
T1_REF_VARIANTS = ("V0", "V2")
BOOTSTRAP_ITERS = 10_000
BOOTSTRAP_SEED = 0


def paired_bootstrap_ci(
    deltas: list[float] | np.ndarray,
    n_resamples: int = BOOTSTRAP_ITERS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, float | int]:
    arr = np.asarray(deltas, dtype=np.float64)
    n = int(arr.size)
    if n == 0:
        return {"n": 0, "mean": float("nan"), "median": float("nan"), "ci_low": float("nan"), "ci_high": float("nan")}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(n_resamples, n))
    means = arr[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {
        "n": n,
        "mean": float(arr.mean()),
        "median": float(np.median(arr)),
        "ci_low": float(lo),
        "ci_high": float(hi),
    }


def compute_t1b_summary(
    t1b_rows: list[dict[str, Any]],
    t1_rows: list[dict[str, Any]],
    ref_excess_by_case: dict[str, float] | None = None,
) -> dict[str, Any]:
    by_cv: dict[tuple[str, str], dict[str, Any]] = {}
    cases_set: set[str] = set()
    for r in t1_rows:
        by_cv[(str(r["case"]), str(r["variant"]))] = r
    for r in t1b_rows:
        cid = str(r["case"])
        cases_set.add(cid)
        by_cv[(cid, str(r["variant"]))] = r
    cases = sorted(cases_set)

    low_exc_cases: set[str] = set()
    for cid in cases:
        exc = None
        if ref_excess_by_case and cid in ref_excess_by_case:
            exc = ref_excess_by_case[cid]
        else:
            r0 = by_cv.get((cid, "V0p")) or by_cv.get((cid, "V0"))
            if r0 is not None and r0.get("initial_excess") is not None:
                exc = float(r0["initial_excess"])
        if exc is not None and exc <= 0.01 + 1e-12:
            low_exc_cases.add(cid)

    # Section 1: V0p, V2p, V3p, V2p-60 alongside T1 V0 and V2
    per_var: dict[str, dict[str, Any]] = {}
    for var in (*T1B_VARIANTS, *T1_REF_VARIANTS):
        sub = [by_cv[(c, var)] for c in cases if (c, var) in by_cv]
        saved = np.asarray([float(r["saved_mm"]) for r in sub], dtype=np.float64)
        fits_all = sum(1 for r in sub if r["fits"])
        fits_low = sum(1 for r in sub if r["fits"] and r["case"] in low_exc_cases)
        valid_cnt = sum(1 for r in sub if r["valid"])
        killed_cnt = sum(1 for r in sub if r["killed_or_timeout"])
        per_var[var] = {
            "n_cases": len(sub),
            "mean_saved_mm": float(saved.mean()) if saved.size else float("nan"),
            "median_saved_mm": float(np.median(saved)) if saved.size else float("nan"),
            "fits_all": fits_all,
            "fits_low_exc": fits_low,
            "n_low_exc": len(low_exc_cases),
            "valid_cnt": valid_cnt,
            "valid_pct": (100.0 * valid_cnt / len(sub)) if sub else 0.0,
            "killed_cnt": killed_cnt,
        }

    # Section 2: Paired saved_mm deltas: V2p - V2, V3p - V3, V2p - V0
    pairs = [("V2p", "V2"), ("V3p", "V3"), ("V2p", "V0")]
    deltas: dict[str, dict[str, Any]] = {}
    for a_var, b_var in pairs:
        ds = []
        wins = ties = losses = 0
        for cid in cases:
            ra = by_cv.get((cid, a_var))
            rb = by_cv.get((cid, b_var))
            if ra is not None and rb is not None:
                d = float(ra["saved_mm"]) - float(rb["saved_mm"])
                ds.append(d)
                if d > 1e-6:
                    wins += 1
                elif d < -1e-6:
                    losses += 1
                else:
                    ties += 1
        boot = paired_bootstrap_ci(ds)
        boot.update(wins=wins, ties=ties, losses=losses)
        deltas[f"{a_var} − {b_var}"] = boot

    # Section 3: Count of cases with init_loss == 0 per T1b variant
    init_loss_stats: dict[str, dict[str, Any]] = {}
    for var in T1B_VARIANTS:
        sub = [by_cv[(c, var)] for c in cases if (c, var) in by_cv]
        measured = [r for r in sub if r.get("init_loss") is not None]
        zero_cnt = sum(1 for r in measured if float(r["init_loss"]) == 0.0)
        nonzero = [
            {"case": r["case"], "init_loss": r["init_loss"], "init_loss_str": r.get("init_loss_str")}
            for r in measured
            if float(r["init_loss"]) > 0.0
        ]
        init_loss_stats[var] = {
            "n_cases": len(sub),
            "n_measured": len(measured),
            "n_zero": zero_cnt,
            "nonzero": nonzero,
        }

    return {
        "n_cases": len(cases),
        "n_low_exc": len(low_exc_cases),
        "per_var": per_var,
        "deltas": deltas,
        "init_loss": init_loss_stats,
    }


def render_t1b_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# T1b Compression Benchmark Summary (`pad_warm`: V0p, V2p, V3p, V2p-60)")
    lines.append("")
    lines.append(
        f"Cases: {summary['n_cases']} (subgroup excess ≤ 1%: {summary['n_low_exc']} cases, reused from T1 prep) | "
        f"3 CPU, seed 42 | Bootstrap: {BOOTSTRAP_ITERS:,} resamples, seed {BOOTSTRAP_SEED}."
    )
    lines.append("")

    # Section 1
    lines.append("## 1. Kết quả từng biến thể (đối chiếu với V0, V2 của T1)")
    lines.append("")
    lines.append("| Biến thể | Số ca | TB `saved_mm` | Trung vị `saved_mm` | Tổng `fits` | `fits` (excess ≤ 1%) | Hợp lệ | Bị kill/timeout |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for var in ("V0 (T1)", "V2 (T1)", "V0p", "V2p", "V3p", "V2p-60"):
        key = var.split(" ")[0]
        s = summary["per_var"][key]
        lines.append(
            f"| {var} | {s['n_cases']} | {s['mean_saved_mm']:+.2f} mm | {s['median_saved_mm']:+.2f} mm | "
            f"{s['fits_all']}/{s['n_cases']} | {s['fits_low_exc']}/{s['n_low_exc']} | "
            f"{s['valid_cnt']}/{s['n_cases']} ({s['valid_pct']:.1f}%) | {s['killed_cnt']} |"
        )
    lines.append("")

    # Section 2
    lines.append("## 2. Chênh `saved_mm` ghép cặp theo ca (bootstrap 10.000 lần, seed 0)")
    lines.append("")
    lines.append("| So sánh | Số ca | TB Δ (mm) | Trung vị Δ (mm) | CI 95% bootstrap | W / T / L |")
    lines.append("|---|---:|---:|---:|---|---:|")
    for label, d in summary["deltas"].items():
        lines.append(
            f"| {label} | {d['n']} | {d['mean']:+.2f} | {d['median']:+.2f} | "
            f"[{d['ci_low']:+.2f}, {d['ci_high']:+.2f}] | {d['wins']} / {d['ties']} / {d['losses']} |"
        )
    lines.append("")

    # Section 3
    lines.append("## 3. Số ca có `init_loss = 0` ở từng biến thể")
    lines.append("")
    lines.append("| Biến thể | Số ca đo được | `init_loss = 0` | Số ca `init_loss > 0` | Chi tiết ca > 0 |")
    lines.append("|---|---:|---:|---:|---|")
    for var in T1B_VARIANTS:
        st = summary["init_loss"][var]
        nz_str = ", ".join(f"{x['case']}({x['init_loss_str']})" for x in st["nonzero"][:8]) if st["nonzero"] else "—"
        if len(st["nonzero"]) > 8:
            nz_str += f" (+{len(st['nonzero']) - 8} more)"
        lines.append(
            f"| {var} | {st['n_measured']}/{st['n_cases']} | **{st['n_zero']}/{st['n_cases']}** | {len(st['nonzero'])} | {nz_str} |"
        )
    lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--t1b-rows", required=True, help="Path to results/t1b/T1B_ROWS.jsonl")
    parser.add_argument("--t1-rows", required=True, help="Path to results/t1/T1_ROWS.jsonl")
    parser.add_argument("--out", required=True, help="Path to write results/t1b/T1B_SUMMARY.md")
    parser.add_argument("--ref33-rows", default=None)
    parser.add_argument("--dev40-rows", default=None)
    args = parser.parse_args()

    ref_exc: dict[str, float] = {}
    for p_str in (args.ref33_rows, args.dev40_rows):
        if p_str and Path(p_str).exists():
            for line in Path(p_str).read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("method", "parity") == "parity" and r.get("c3_initial_excess") is not None:
                    ref_exc[str(r["case_id"])] = float(r["c3_initial_excess"])

    t1b_rows = [json.loads(l) for l in Path(args.t1b_rows).read_text(encoding="utf-8").splitlines() if l.strip()]
    t1_rows = [json.loads(l) for l in Path(args.t1_rows).read_text(encoding="utf-8").splitlines() if l.strip()]

    summary = compute_t1b_summary(t1b_rows, t1_rows, ref_excess_by_case=ref_exc or None)
    md = render_t1b_markdown(summary)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
