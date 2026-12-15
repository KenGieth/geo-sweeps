"""Aggregate T1_ROWS.jsonl into results/t1/T1_SUMMARY.md."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from typing import Any

import numpy as np

VARIANTS = ("V0", "V1", "V2", "V3")
BOOTSTRAP_ITERS = 10_000
BOOTSTRAP_SEED = 0
_INIT_LOSS_RE = re.compile(r"\[SEP\] separating at width:\s*([0-9.]+) and loss:\s*([^\r\n]+)")
_FIRST_S0_RE = re.compile(r"\[(\d{2}:\d{2}:\d{2})\].*?\(S\)\s+min_l:\s*0")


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


def compute_t1_summary(
    rows: list[dict[str, Any]],
    ref_excess_by_case: dict[str, float] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    by_case_var: dict[tuple[str, str], dict[str, Any]] = {}
    cases_set: set[str] = set()
    for r in rows:
        cid = str(r["case"])
        var = str(r["variant"])
        cases_set.add(cid)
        by_case_var[(cid, var)] = r
    cases = sorted(cases_set)

    # Determine <= 0.01 excess subgroup using recorded c3_initial_excess (from REF33/DEV40 if supplied, else prep initial_excess)
    low_exc_cases: set[str] = set()
    for cid in cases:
        exc = None
        if ref_excess_by_case and cid in ref_excess_by_case:
            exc = ref_excess_by_case[cid]
        else:
            r0 = by_case_var.get((cid, "V0")) or next((by_case_var[(cid, v)] for v in VARIANTS if (cid, v) in by_case_var), None)
            if r0 is not None and r0.get("initial_excess") is not None:
                exc = float(r0["initial_excess"])
        if exc is not None and exc <= 0.01 + 1e-12:
            low_exc_cases.add(cid)

    # Section 1: per-variant metrics
    per_var: dict[str, dict[str, Any]] = {}
    for var in VARIANTS:
        sub = [by_case_var[(c, var)] for c in cases if (c, var) in by_case_var]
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

    # Section 2: paired Δ saved_mm of V1, V2, V3 vs V0 (bootstrap 10,000, seed 0)
    deltas_vs_v0: dict[str, dict[str, Any]] = {}
    for var in ("V1", "V2", "V3"):
        ds = []
        wins = ties = losses = 0
        for cid in cases:
            r0 = by_case_var.get((cid, "V0"))
            rx = by_case_var.get((cid, var))
            if r0 is not None and rx is not None:
                d = float(rx["saved_mm"]) - float(r0["saved_mm"])
                ds.append(d)
                if d > 1e-6:
                    wins += 1
                elif d < -1e-6:
                    losses += 1
                else:
                    ties += 1
        boot = paired_bootstrap_ci(ds)
        boot["wins"] = wins
        boot["ties"] = ties
        boot["losses"] = losses
        deltas_vs_v0[var] = boot

    # Section 3: V0 diagnostic breakdown (saved_mm <= 0 or killed_or_timeout, with log reasons)
    v0_rows = [by_case_var[(c, "V0")] for c in cases if (c, "V0") in by_case_var]
    v0_nonpos = [r for r in v0_rows if float(r["saved_mm"]) <= 0.0]
    v0_killed = [r for r in v0_rows if bool(r["killed_or_timeout"])]
    v0_either = [r for r in v0_rows if float(r["saved_mm"]) <= 0.0 or bool(r["killed_or_timeout"])]
    reason_counts = Counter()
    v0_init_pos = 0
    v0_never_s0 = 0
    for r in v0_rows:
        lp = (repo_root / r["log_path"]) if (repo_root and r.get("log_path")) else None
        if lp and lp.exists():
            txt = lp.read_text(encoding="utf-8", errors="replace")
            m_in = _INIT_LOSS_RE.search(txt)
            m_s0 = _FIRST_S0_RE.search(txt)
            if m_in and m_in.group(2).strip() != "0":
                v0_init_pos += 1
            if not m_s0:
                v0_never_s0 += 1

    v0_details = []
    for r in v0_either:
        diag = r.get("diag") or {}
        rsn = str(r.get("reason") or diag.get("diag_reason") or "unknown")
        bucket = rsn.split("|")[-1].strip().split("(")[0].strip() if "|" in rsn else rsn.split("(")[0].strip()
        reason_counts[bucket] += 1
        init_loss = "-"
        first_s0 = "-"
        lp = (repo_root / r["log_path"]) if (repo_root and r.get("log_path")) else None
        if lp and lp.exists():
            txt = lp.read_text(encoding="utf-8", errors="replace")
            m_in = _INIT_LOSS_RE.search(txt)
            m_s0 = _FIRST_S0_RE.search(txt)
            if m_in:
                init_loss = m_in.group(2).strip()
            first_s0 = m_s0.group(1) if m_s0 else "NEVER"
        v0_details.append(
            {
                "case": r["case"],
                "start_len": r["start_len"],
                "end_len": r["end_len"],
                "saved_mm": r["saved_mm"],
                "valid": r["valid"],
                "killed": r["killed_or_timeout"],
                "wall_s": r["wall_s"],
                "first_feasible_s": r.get("first_feasible_s"),
                "init_loss": init_loss,
                "first_s0": first_s0,
                "reason": rsn,
            }
        )

    return {
        "n_cases": len(cases),
        "n_low_exc": len(low_exc_cases),
        "per_var": per_var,
        "deltas_vs_v0": deltas_vs_v0,
        "v0_diag": {
            "total": len(v0_rows),
            "n_saved_le_0": len(v0_nonpos),
            "n_killed": len(v0_killed),
            "n_either": len(v0_either),
            "n_init_loss_pos": v0_init_pos,
            "n_never_s0": v0_never_s0,
            "reason_counts": dict(reason_counts.most_common()),
            "details": v0_details,
        },
    }


def render_t1_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# T1 Compression Benchmark Summary (V0–V3)")
    lines.append("")
    lines.append(
        f"Cases: {summary['n_cases']} (subgroup excess ≤ 1%: {summary['n_low_exc']} cases) | "
        f"Budget: 35 s wall, 3 CPU, seed 42 | Bootstrap: {BOOTSTRAP_ITERS:,} resamples, seed {BOOTSTRAP_SEED}."
    )
    lines.append("")

    # Section 1
    lines.append("## 1. Kết quả từng biến thể (V0–V3)")
    lines.append("")
    lines.append("| Biến thể | Số ca | TB `saved_mm` | Trung vị `saved_mm` | Tổng `fits` | `fits` (excess ≤ 1%) | Hợp lệ | Bị kill/timeout |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for var in VARIANTS:
        s = summary["per_var"][var]
        lines.append(
            f"| {var} | {s['n_cases']} | {s['mean_saved_mm']:+.2f} mm | {s['median_saved_mm']:+.2f} mm | "
            f"{s['fits_all']}/{s['n_cases']} | {s['fits_low_exc']}/{s['n_low_exc']} | "
            f"{s['valid_cnt']}/{s['n_cases']} ({s['valid_pct']:.1f}%) | {s['killed_cnt']} |"
        )
    lines.append("")

    # Section 2
    lines.append("## 2. Chênh `saved_mm` ghép cặp so với V0 (Vx − V0)")
    lines.append("")
    lines.append("| So sánh | Số ca | TB Δ (mm) | Trung vị Δ (mm) | CI 95% bootstrap (10.000, seed 0) | W / T / L |")
    lines.append("|---|---:|---:|---:|---|---:|")
    for var in ("V1", "V2", "V3"):
        d = summary["deltas_vs_v0"][var]
        lines.append(
            f"| {var} − V0 | {d['n']} | {d['mean']:+.2f} | {d['median']:+.2f} | "
            f"[{d['ci_low']:+.2f}, {d['ci_high']:+.2f}] | {d['wins']} / {d['ties']} / {d['losses']} |"
        )
    lines.append("")

    # Section 3
    v0 = summary["v0_diag"]
    lines.append("## 3. Chẩn đoán riêng V0 (`saved_mm ≤ 0` hoặc bị kill/timeout)")
    lines.append("")
    lines.append(
        f"- Tổng số ca V0: {v0['total']} | `saved_mm ≤ 0`: **{v0['n_saved_le_0']}** | "
        f"Bị kill/timeout: **{v0['n_killed']}** | Hợp (≤ 0 hoặc bị kill): **{v0['n_either']}**."
    )
    if v0["n_init_loss_pos"] or v0["n_never_s0"]:
        lines.append(
            f"- Log V0 trên toàn bộ {v0['total']} ca: **{v0['n_init_loss_pos']}/{v0['total']}** ca có `init_loss > 0` ngay tại `start_len` "
            f"(trước khi thu hẹp bước đầu); **{v0['n_never_s0']}/{v0['total']}** ca không bao giờ gỡ hết `loss = 0` trong 31 s."
        )
    if v0["reason_counts"]:
        lines.append(f"- Phân loại lý do từ `log.txt`: {v0['reason_counts']}")
    lines.append("")
    if v0["details"]:
        lines.append("| Ca | `start_len` | `end_len` | `saved_mm` | `valid` | `killed` | `init_loss` | `first_S0` | Lý do (log) |")
        lines.append("|---|---:|---:|---:|---|---|---|---|---|")
        for item in v0["details"]:
            lines.append(
                f"| {item['case']} | {item['start_len']:.2f} | {item['end_len']:.2f} | {item['saved_mm']:+.2f} | "
                f"{item['valid']} | {item['killed']} | {item['init_loss']} | {item['first_s0']} | {item['reason']} |"
            )
        lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", required=True, help="Path to results/t1/T1_ROWS.jsonl")
    parser.add_argument("--out", required=True, help="Path to write results/t1/T1_SUMMARY.md")
    parser.add_argument("--ref33-rows", default=None, help="Optional REF33_ROWS.jsonl for original c3_initial_excess")
    parser.add_argument("--dev40-rows", default=None, help="Optional DEV40_ROWS.jsonl for original c3_initial_excess")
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

    rows_path = Path(args.rows)
    rows = [json.loads(l) for l in rows_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    repo_root = rows_path.resolve().parents[2] if len(rows_path.resolve().parents) >= 3 else None
    summary = compute_t1_summary(rows, ref_excess_by_case=ref_exc or None, repo_root=repo_root)
    md = render_t1_markdown(summary)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
