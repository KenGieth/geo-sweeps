"""Aggregate results/t1c/T1C_ROWS.jsonl (with T1b reference rows) into results/t1c/T1C_SUMMARY.md."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

T1C_VARIANTS = ("V2p-exact", "V2p-s1005", "V2p-s1005-60")
T1B_REF_VARIANTS = ("V2p", "V2p-60")
PROBE_NAMES = ("P-simpl", "P-exact", "P-s1005")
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


def _conclude_hypothesis(diag: dict[str, Any]) -> str:
    """Data-only factual summary of H-a vs H-b from measured gap distribution and 3 probes."""
    n = int(diag["n_cases"])
    strips_lt_102 = int(diag["n_strips_below_1.02"])
    strips_lt_100 = int(diag["n_strips_below_1.0"])
    z_simpl = int(diag["probes"]["P-simpl"]["n_zero"])
    z_exact = int(diag["probes"]["P-exact"]["n_zero"])
    z_s1005 = int(diag["probes"]["P-s1005"]["n_zero"])
    med_simpl = diag["probes"]["P-simpl"]["median_loss"]
    med_exact = diag["probes"]["P-exact"]["median_loss"]
    med_s1005 = diag["probes"]["P-s1005"]["median_loss"]

    ha_signal = strips_lt_102 > 0
    hb_signal = (z_exact > z_simpl) or (med_exact is not None and med_simpl is not None and med_exact < 0.25 * med_simpl)

    parts: list[str] = []
    if ha_signal and hb_signal:
        parts.append("**Cả H-a và H-b đều xuất hiện trên số đo**")
    elif hb_signal and not ha_signal:
        parts.append("**H-b là nguyên nhân chính trên số đo**")
    elif ha_signal and not hb_signal:
        parts.append("**H-a là nguyên nhân chính trên số đo**")
    else:
        parts.append("**Cả H-a và H-b đều chưa đưa toàn bộ 30/30 ca về `init_loss = 0`**")

    parts.append(
        f"(H-a: {strips_lt_102}/{n} dải có cặp khe thật < 1.02 mm, {strips_lt_100}/{n} dải < 1.0 mm, "
        f"`true_min_gap` min={diag['true_min_gap_min']:.6f} mm, trung vị={diag['true_min_gap_median']:.6f} mm; "
        f"H-b: `P-simpl` {z_simpl}/{n} ca bằng 0 [trung vị {med_simpl:.1f}], "
        f"`P-exact` {z_exact}/{n} ca bằng 0 [trung vị {med_exact:.1f}], "
        f"`P-s1005` {z_s1005}/{n} ca bằng 0 [trung vị {med_s1005:.1f}])."
    )
    return " ".join(parts)


def compute_t1c_summary(
    t1c_rows: list[dict[str, Any]],
    t1b_rows: list[dict[str, Any]],
    diag_rows: list[dict[str, Any]] | None = None,
    ref_excess_by_case: dict[str, float] | None = None,
) -> dict[str, Any]:
    by_cv: dict[tuple[str, str], dict[str, Any]] = {}
    cases_set: set[str] = set()
    for r in t1b_rows:
        by_cv[(str(r["case"]), str(r["variant"]))] = r
    for r in t1c_rows:
        cid = str(r["case"])
        cases_set.add(cid)
        by_cv[(cid, str(r["variant"]))] = r
    cases = sorted(cases_set)

    # Extract per-case diagnostic records (either explicit diag_rows or embedded on t1c_rows)
    diag_by_case: dict[str, dict[str, Any]] = {}
    if diag_rows:
        for d in diag_rows:
            diag_by_case[str(d["case"])] = d
    else:
        for r in t1c_rows:
            cid = str(r["case"])
            if cid not in diag_by_case and r.get("diag_step1") is not None:
                diag_by_case[cid] = r["diag_step1"]

    low_exc_cases: set[str] = set()
    for cid in cases:
        exc = None
        if ref_excess_by_case and cid in ref_excess_by_case:
            exc = ref_excess_by_case[cid]
        else:
            r0 = by_cv.get((cid, "V2p-s1005")) or by_cv.get((cid, "V2p-exact")) or by_cv.get((cid, "V2p"))
            if r0 is not None and r0.get("initial_excess") is not None:
                exc = float(r0["initial_excess"])
        if exc is not None and exc <= 0.01 + 1e-12:
            low_exc_cases.add(cid)

    # Section 1: Diagnostics (Step 1 + Step 2)
    diag_list = [diag_by_case[c] for c in cases if c in diag_by_case]
    tmg = np.asarray([float(d["true_min_gap"]) for d in diag_list if d.get("true_min_gap") is not None], dtype=np.float64)
    mwg = np.asarray([float(d["min_wall_gap"]) for d in diag_list if d.get("min_wall_gap") is not None], dtype=np.float64)
    strips_lt_102 = sum(1 for d in diag_list if int(d.get("n_pairs_below_1.02", 0)) > 0)
    strips_lt_100 = sum(1 for d in diag_list if int(d.get("n_pairs_below_1.0", 0)) > 0)
    total_pairs_lt_102 = sum(int(d.get("n_pairs_below_1.02", 0)) for d in diag_list)
    total_pairs_lt_100 = sum(int(d.get("n_pairs_below_1.0", 0)) for d in diag_list)

    probe_summary: dict[str, dict[str, Any]] = {}
    for pname in PROBE_NAMES:
        vals = []
        nz = []
        for d in diag_list:
            p = (d.get("probes") or {}).get(pname)
            if p is not None and p.get("init_loss") is not None:
                v = float(p["init_loss"])
                vals.append(v)
                if v > 0.0:
                    nz.append({"case": d["case"], "init_loss": v, "init_loss_str": p.get("init_loss_str")})
        arr = np.asarray(vals, dtype=np.float64)
        probe_summary[pname] = {
            "n_measured": len(vals),
            "n_zero": sum(1 for v in vals if v == 0.0),
            "n_nonzero": len(nz),
            "median_loss": float(np.median(arr)) if arr.size else None,
            "max_loss": float(np.max(arr)) if arr.size else None,
            "nonzero": nz,
        }

    diag_summary = {
        "n_cases": len(diag_list),
        "true_min_gap_min": float(np.min(tmg)) if tmg.size else float("nan"),
        "true_min_gap_median": float(np.median(tmg)) if tmg.size else float("nan"),
        "true_min_gap_max": float(np.max(tmg)) if tmg.size else float("nan"),
        "min_wall_gap_min": float(np.min(mwg)) if mwg.size else float("nan"),
        "min_wall_gap_median": float(np.median(mwg)) if mwg.size else float("nan"),
        "n_strips_below_1.02": strips_lt_102,
        "n_strips_below_1.0": strips_lt_100,
        "total_pairs_below_1.02": total_pairs_lt_102,
        "total_pairs_below_1.0": total_pairs_lt_100,
        "probes": probe_summary,
    }
    diag_summary["conclusion"] = _conclude_hypothesis(diag_summary) if diag_list else "N/A"

    # Section 2: Results table (V2p, V2p-60 from T1b alongside V2p-exact, V2p-s1005, V2p-s1005-60)
    per_var: dict[str, dict[str, Any]] = {}
    for var in (*T1B_REF_VARIANTS, *T1C_VARIANTS):
        sub = [by_cv[(c, var)] for c in cases if (c, var) in by_cv]
        saved = np.asarray([float(r["saved_mm"]) for r in sub], dtype=np.float64)
        fits_all = sum(1 for r in sub if r["fits"])
        fits_low = sum(1 for r in sub if r["fits"] and r["case"] in low_exc_cases)
        valid_cnt = sum(1 for r in sub if r["valid"])
        killed_cnt = sum(1 for r in sub if r["killed_or_timeout"])
        jitter_cnt = sum(1 for r in sub if r.get("jitter_applied"))
        pre_gaps = [float(r["min_gap_before_jitter"]) for r in sub if r.get("min_gap_before_jitter") is not None]
        post_gaps = [float(r["min_gap_after_jitter"]) for r in sub if r.get("min_gap_after_jitter") is not None and r["valid"]]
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
            "jitter_applied_cnt": jitter_cnt,
            "min_gap_before_min": min(pre_gaps) if pre_gaps else None,
            "min_gap_after_valid_min": min(post_gaps) if post_gaps else None,
        }

    # Section 3: Paired saved_mm deltas: V2p-s1005 - V2p, V2p-exact - V2p
    pairs = [("V2p-s1005", "V2p"), ("V2p-exact", "V2p")]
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

    return {
        "n_cases": len(cases),
        "n_low_exc": len(low_exc_cases),
        "diag": diag_summary,
        "per_var": per_var,
        "deltas": deltas,
    }


def render_t1c_markdown(summary: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# T1c Summary: Chẩn đoán chồng lấn giả & Nén lại (`V2p-exact`, `V2p-s1005`, `V2p-s1005-60`)")
    lines.append("")
    lines.append(
        f"Cases: {summary['n_cases']} (subgroup excess ≤ 1%: {summary['n_low_exc']} cases, reused from T1 prep) | "
        f"3 CPU, seed 42 | Bootstrap: {BOOTSTRAP_ITERS:,} resamples, seed {BOOTSTRAP_SEED}."
    )
    lines.append("")

    # Section 1: Chẩn đoán
    d = summary["diag"]
    lines.append("## 1. Chẩn đoán (Bước 1 & Bước 2)")
    lines.append("")
    lines.append("### Phân bố khe thật (Shapely, tọa độ gốc chưa pad) trên 30 dải `prep`")
    lines.append("")
    lines.append("| Chỉ số | Giá trị |")
    lines.append("|---|---:|")
    lines.append(f"| `true_min_gap` nhỏ nhất (min) | {d['true_min_gap_min']:.6f} mm |")
    lines.append(f"| `true_min_gap` trung vị (median) | {d['true_min_gap_median']:.6f} mm |")
    lines.append(f"| `true_min_gap` lớn nhất (max) | {d['true_min_gap_max']:.6f} mm |")
    lines.append(f"| `min_wall_gap` (min / trung vị) | {d['min_wall_gap_min']:.6f} / {d['min_wall_gap_median']:.6f} mm |")
    lines.append(f"| Số dải có cặp khe < 1.02 mm (tổng số cặp) | {d['n_strips_below_1.02']}/{d['n_cases']} ({d['total_pairs_below_1.02']} cặp) |")
    lines.append(f"| Số dải có cặp khe < 1.00 mm (tổng số cặp) | {d['n_strips_below_1.0']}/{d['n_cases']} ({d['total_pairs_below_1.0']} cặp) |")
    lines.append("")
    lines.append("### Bảng `init_loss = 0` theo 3 probe (1 s, trên doc đã `pad_warm`)")
    lines.append("")
    lines.append("| Probe | Hình | `min_item_separation` | Đo được | `init_loss = 0` | Trung vị `init_loss` | Max `init_loss` |")
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    probe_meta = {
        "P-simpl": ("đơn giản hóa (V2p)", "1.021"),
        "P-exact": ("chính xác (C4)", "1.021"),
        "P-s1005": ("đơn giản hóa (V2p)", "1.005"),
    }
    for pname in PROBE_NAMES:
        ps = d["probes"][pname]
        geom_lbl, sep_lbl = probe_meta[pname]
        med_s = f"{ps['median_loss']:.1f}" if ps["median_loss"] is not None else "N/A"
        max_s = f"{ps['max_loss']:.1f}" if ps["max_loss"] is not None else "N/A"
        lines.append(
            f"| {pname} | {geom_lbl} | {sep_lbl} | {ps['n_measured']}/{d['n_cases']} | "
            f"**{ps['n_zero']}/{d['n_cases']}** | {med_s} | {max_s} |"
        )
    lines.append("")
    lines.append(f"**Kết luận (dựa trên số đo):** {d['conclusion']}")
    lines.append("")

    # Section 2: Bảng kết quả
    lines.append("## 2. Kết quả từng biến thể (đối chiếu với V2p, V2p-60 của T1b)")
    lines.append("")
    lines.append("| Biến thể | Số ca | TB `saved_mm` | Trung vị `saved_mm` | Tổng `fits` | `fits` (excess ≤ 1%) | Hợp lệ | Bị kill/timeout |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for var in ("V2p (T1b)", "V2p-60 (T1b)", "V2p-exact", "V2p-s1005", "V2p-s1005-60"):
        key = var.split(" ")[0]
        s = summary["per_var"][key]
        lines.append(
            f"| {var} | {s['n_cases']} | {s['mean_saved_mm']:+.2f} mm | {s['median_saved_mm']:+.2f} mm | "
            f"{s['fits_all']}/{s['n_cases']} | {s['fits_low_exc']}/{s['n_low_exc']} | "
            f"{s['valid_cnt']}/{s['n_cases']} ({s['valid_pct']:.1f}%) | {s['killed_cnt']} |"
        )
    lines.append("")
    jitter_notes = []
    for var in T1C_VARIANTS:
        s = summary["per_var"][var]
        pre_s = f"{s['min_gap_before_min']:.6f}" if s["min_gap_before_min"] is not None else "N/A"
        post_s = f"{s['min_gap_after_valid_min']:.6f}" if s["min_gap_after_valid_min"] is not None else "N/A"
        jitter_notes.append(f"`{var}`: jitter kích hoạt {s['jitter_applied_cnt']}/{s['n_cases']} ca, min gap pre={pre_s} mm, post(valid)={post_s} mm")
    lines.append("Ghi chú jitter/khe: " + "; ".join(jitter_notes) + ".")
    lines.append("")

    # Section 3: Chênh saved_mm ghép cặp
    lines.append("## 3. Chênh `saved_mm` ghép cặp theo ca (bootstrap 10.000 lần, seed 0)")
    lines.append("")
    lines.append("| So sánh | Số ca | TB Δ (mm) | Trung vị Δ (mm) | CI 95% bootstrap | W / T / L |")
    lines.append("|---|---:|---:|---:|---|---:|")
    for label, dl in summary["deltas"].items():
        lines.append(
            f"| {label} | {dl['n']} | {dl['mean']:+.2f} | {dl['median']:+.2f} | "
            f"[{dl['ci_low']:+.2f}, {dl['ci_high']:+.2f}] | {dl['wins']} / {dl['ties']} / {dl['losses']} |"
        )
    lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--t1c-rows", required=True, help="Path to results/t1c/T1C_ROWS.jsonl")
    parser.add_argument("--t1b-rows", required=True, help="Path to results/t1b/T1B_ROWS.jsonl")
    parser.add_argument("--out", required=True, help="Path to write results/t1c/T1C_SUMMARY.md")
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

    t1c_rows = [json.loads(l) for l in Path(args.t1c_rows).read_text(encoding="utf-8").splitlines() if l.strip()]
    t1b_rows = [json.loads(l) for l in Path(args.t1b_rows).read_text(encoding="utf-8").splitlines() if l.strip()]

    summary = compute_t1c_summary(t1c_rows, t1b_rows, ref_excess_by_case=ref_exc or None)
    md = render_t1c_markdown(summary)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
