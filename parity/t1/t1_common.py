"""Shared geometry, splitting, recombining, grading, and log-parsing utilities for T1."""
from __future__ import annotations

import copy
import importlib.util
import math
from pathlib import Path
import re
import sys
from typing import Any

import numpy as np
from shapely.geometry import Point, Polygon

# Resolve parity/sblocks/safety/checker imports both in private repo and in geo-sweeps
# (avoid top-level `import parity` collision with a `parity/` folder name).
_HERE = Path(__file__).resolve()
_M_ARCH_DIR: Path | None = None
for _cand in (
    _HERE.parents[1] / "e2e_engine" / "lib" / "m_arch",
    _HERE.parents[1] / "lib" / "m_arch",
    _HERE.parents[2] / "lib" / "m_arch",
):
    if (_cand / "parity.py").exists():
        _M_ARCH_DIR = _cand
        if str(_cand) not in sys.path:
            sys.path.insert(0, str(_cand))
        break

assert _M_ARCH_DIR is not None, "Could not locate lib/m_arch/parity.py"
_spec = importlib.util.spec_from_file_location("m_arch_parity", _M_ARCH_DIR / "parity.py")
assert _spec is not None and _spec.loader is not None
parity = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(parity)

import safety  # noqa: E402
import sblocks as sb  # noqa: E402
import sparrow_tile as st  # noqa: E402
import sparrow_warm as sw  # noqa: E402

core, judge = sw.core, sw.judge

SEG_WALL_PAD_MM = 0.55  # > SEP/2 = 0.5105 mm so Sparrow strip inset doesn't clip boundary pieces


def parse_case_entry(line: str) -> tuple[str, int, str]:
    """Parse 'cohort:case_index:case_id' from CASES.txt."""
    parts = line.strip().split(":")
    if len(parts) != 3:
        raise ValueError(f"Expected cohort:index:case_id, got {line!r}")
    return parts[0], int(parts[1]), parts[2]


def load_cases(cases_file: Path) -> list[tuple[str, int, str]]:
    out = []
    for line in cases_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(parse_case_entry(line))
    return out


def compute_exact_x_bounds(data: dict[str, Any], placed_items: list[dict[str, Any]]) -> tuple[float, float]:
    """Return exact geometric (min_x, max_x) over Sparrow placed_items."""
    min_x = math.inf
    max_x = -math.inf
    pieces = data["pieces"]
    for it in placed_items:
        p = pieces[int(it["item_id"])]
        tr = it["transformation"]
        if "radius" in p:
            cx = float(tr["translation"][0])
            r = float(p["radius"])
            min_x = min(min_x, cx - r)
            max_x = max(max_x, cx + r)
        else:
            pts = core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
            min_x = min(min_x, float(np.min(pts[:, 0])))
            max_x = max(max_x, float(np.max(pts[:, 0])))
    return min_x, max_x


def compute_output_x_bounds(data: dict[str, Any], output: dict[str, Any]) -> tuple[float, float]:
    """Return exact geometric (min_x, max_x) over contest-format output placements."""
    min_x = math.inf
    max_x = -math.inf
    pieces_by_id = {p["id"]: p for p in data["pieces"]}
    for q in output.get("placements", []):
        p = pieces_by_id[q["piece_id"]]
        if "radius" in p:
            cx = float(q["center"][0])
            r = float(p["radius"])
            min_x = min(min_x, cx - r)
            max_x = max(max_x, cx + r)
        else:
            pts = np.asarray(q["vertices"], dtype=np.float64)
            min_x = min(min_x, float(np.min(pts[:, 0])))
            max_x = max(max_x, float(np.max(pts[:, 0])))
    return min_x, max_x


def normalize_placed_x(data: dict[str, Any], placed_items: list[dict[str, Any]], left_margin: float = 0.0) -> tuple[list[dict[str, Any]], float]:
    """Shift placed_items horizontally so min_x == left_margin; return (shifted, span_x)."""
    if not placed_items:
        return [], 0.0
    min_x, max_x = compute_exact_x_bounds(data, placed_items)
    shift = float(left_margin) - min_x
    shifted = []
    for it in placed_items:
        tr = it["transformation"]
        shifted.append(
            {
                "item_id": int(it["item_id"]),
                "transformation": {
                    "rotation": float(tr["rotation"]),
                    "translation": [float(tr["translation"][0]) + shift, float(tr["translation"][1])],
                },
            }
        )
    return shifted, float(max_x - min_x)


def compose_n1_with_block_meta(
    data: dict[str, Any],
    blocks: list[dict[str, Any]],
    variants: list[dict[str, Any]],
    target_n: int,
) -> tuple[dict[str, Any], float, list[dict[str, int]], str]:
    """Compose target_n strip using C2 profile and record exact block boundaries for V3."""
    counts = parity._knapsack_counts(data, blocks, target_n=target_n)
    if counts is None:
        raise RuntimeError(f"Cannot compose target_n={target_n} from blocks")

    order_seq = parity.optimize_order_and_orient(counts, variants)
    placed, length = parity.place_profile_sequence(data, order_seq, variants)

    blocks_meta: list[dict[str, int]] = []
    cursor = 0
    for t_idx, o_idx in order_seq:
        blk = variants[t_idx]["blocks"][o_idx]
        n_items = len(blk["items"])
        blocks_meta.append({"k": int(blk["k"]), "start_item_idx": cursor, "count_items": n_items})
        cursor += n_items

    check_L = int(math.ceil(max(float(data["L"]), length + 10.0)))
    wide = dict(data, L=check_L)
    sdoc = st.warm_doc(wide, placed, target_n)
    out = sb.to_output(wide, sdoc)
    ok, verdict, _ = parity.check_with_margin(wide, out)
    if ok and verdict.get("n") == target_n:
        # Store clean warm_doc with exact strip_width = exact length (matching parity.py)
        sdoc["solution"]["strip_width"] = float(sw.extents(data, sdoc))
        return sdoc, float(length), blocks_meta, "profile"

    # Fallback: shapely slide (5s cap) with exact block boundaries preserved
    seq = []
    for i, c in enumerate(counts):
        seq.extend([blocks[i]] * c)
    seq.sort(key=lambda b: -b["length"])
    import time as _time

    placed_fb = sb.place_blocks(data, seq, _time.perf_counter() + 5.0, extra=0.01)
    blocks_meta_fb: list[dict[str, int]] = []
    cursor = 0
    for b in seq:
        n_items = len(b["items"])
        blocks_meta_fb.append({"k": int(b["k"]), "start_item_idx": cursor, "count_items": n_items})
        cursor += n_items

    shifted_fb, length_fb = normalize_placed_x(data, placed_fb, left_margin=0.0)
    sdoc_fb = st.warm_doc(data, shifted_fb, target_n)
    sdoc_fb["solution"]["strip_width"] = float(sw.extents(data, sdoc_fb))
    return sdoc_fb, float(length_fb), blocks_meta_fb, "shapely_fallback"


def choose_3_region_cuts(block_ks: list[int]) -> list[tuple[int, int]]:
    """Split block list into 3 contiguous segments (~1/3 kits each) at block boundaries."""
    m = len(block_ks)
    if m == 0:
        return []
    if m <= 3:
        return [(i, i + 1) for i in range(m)]

    total_k = sum(block_ks)
    target = total_k / 3.0
    prefix = [0]
    for k in block_ks:
        prefix.append(prefix[-1] + k)

    best_score = (math.inf, math.inf)
    best_cuts = (1, 2)
    for i1 in range(1, m - 1):
        s0 = prefix[i1]
        for i2 in range(i1 + 1, m):
            s1 = prefix[i2] - prefix[i1]
            s2 = total_k - prefix[i2]
            max_dev = max(abs(s0 - target), abs(s1 - target), abs(s2 - target))
            sq_dev = (s0 - target) ** 2 + (s1 - target) ** 2 + (s2 - target) ** 2
            score = (max_dev, sq_dev)
            if score < best_score:
                best_score = score
                best_cuts = (i1, i2)

    i1, i2 = best_cuts
    return [(0, i1), (i1, i2), (i2, m)]


def pad_warm(doc: dict[str, Any], sep: float | None = None) -> dict[str, Any]:
    """Expand Sparrow warm-start strip by 2*sep and shift all placed items by (+sep, +sep).

    jagua-rs v2.0.0 both inflates every item by +sep/2 and deflates the strip container by -sep/2
    on all four walls, so total margin needed per wall is sep (+2*sep in height and width) to
    eliminate artificial wall collision (init_loss == 0), matching e2e_proxy_block.padded_warm.
    """
    out = copy.deepcopy(doc)
    s = float(out["min_item_separation"]) if sep is None else float(sep)
    out["strip_height"] = float(out["strip_height"]) + 2.0 * s
    if "solution" in out and isinstance(out["solution"], dict):
        sol = out["solution"]
        if "strip_width" in sol:
            sol["strip_width"] = float(sol["strip_width"]) + 2.0 * s
        layout = sol.get("layout")
        if isinstance(layout, dict) and isinstance(layout.get("placed_items"), list):
            for item in layout["placed_items"]:
                tr = item["transformation"]["translation"]
                tr[0] = float(tr[0]) + s
                tr[1] = float(tr[1]) + s
    return out


def unpad_warm(placed_items: list[dict[str, Any]], sep: float) -> list[dict[str, Any]]:
    """Inverse of pad_warm: shift all placed items by (-sep, -sep)."""
    s = float(sep)
    out = []
    for item in placed_items:
        it2 = copy.deepcopy(item)
        tr = it2["transformation"]["translation"]
        tr[0] = float(tr[0]) - s
        tr[1] = float(tr[1]) - s
        out.append(it2)
    return out


def set_doc_separation(doc: dict[str, Any], sep: float) -> dict[str, Any]:
    """Return a copy of a Sparrow warm doc with min_item_separation updated without touching coordinates."""
    out = copy.deepcopy(doc)
    out["min_item_separation"] = float(sep)
    return out


def jump_to_target(
    doc: dict[str, Any],
    L: float,
    data: dict[str, Any] | None = None,
    blocks_meta: list[dict[str, int]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """I2: Compress a warm-start n+1 strip directly to target width L by shifting blocks across C2 seams.

    Falls back to scaling item x-centers by L / start_len (preserving piece shapes) when seam metadata is unavailable.
    """
    out = copy.deepcopy(doc)
    sol = out.get("solution")
    if not isinstance(sol, dict) or not isinstance(sol.get("layout"), dict):
        return out, {"method": "no_solution", "deficit": 0.0}
    placed = sol["layout"].get("placed_items") or []
    if not placed:
        sol["strip_width"] = float(L)
        return out, {"method": "empty", "deficit": 0.0}

    if data is not None:
        placed, start_len = normalize_placed_x(data, placed, left_margin=0.0)
        sol["layout"]["placed_items"] = placed
    else:
        start_len = float(sol.get("strip_width", L))

    target_L = float(L)
    deficit = float(start_len) - target_L
    if deficit <= 1e-12:
        sol["strip_width"] = target_L
        return out, {"method": "already_fits", "deficit": max(0.0, deficit), "start_len": float(start_len)}

    # Primary path: distribute deficit across inter-block seams proportional to C2 profile gap
    use_seams = (
        data is not None
        and blocks_meta is not None
        and len(blocks_meta) >= 2
        and sum(int(b["count_items"]) for b in blocks_meta) == len(placed)
    )
    if use_seams:
        assert data is not None and blocks_meta is not None
        seg_slices: list[tuple[int, int]] = []
        profiles: list[tuple[np.ndarray, np.ndarray]] = []
        for b in blocks_meta:
            s_idx = int(b["start_item_idx"])
            cnt = int(b["count_items"])
            seg_slices.append((s_idx, s_idx + cnt))
            seg_items = placed[s_idx : s_idx + cnt]
            profiles.append(parity.compute_block_profile(data, {"items": seg_items}))

        weights: list[float] = []
        cum_right = profiles[0][1].copy()
        for idx in range(1, len(profiles)):
            l_prof, r_prof = profiles[idx]
            both = np.isfinite(cum_right) & np.isfinite(l_prof)
            if np.any(both):
                gaps = np.maximum(0.0, l_prof[both] - cum_right[both])
                w = float(np.mean(gaps))
            else:
                w = 1.0
            weights.append(max(w, 1e-6))
            cum_right = np.maximum(cum_right, r_prof)

        w_sum = sum(weights)
        seam_shifts = [deficit * (w / w_sum) for w in weights]
        cum_shift = 0.0
        for idx in range(1, len(seg_slices)):
            cum_shift += seam_shifts[idx - 1]
            a, b_end = seg_slices[idx]
            for it in placed[a:b_end]:
                tr = it["transformation"]["translation"]
                tr[0] = float(tr[0]) - cum_shift

        sol["strip_width"] = target_L
        return out, {
            "method": "profile_seams",
            "start_len": float(start_len),
            "deficit": float(deficit),
            "n_seams": len(seam_shifts),
            "seam_shifts": [round(s, 4) for s in seam_shifts],
            "total_shift": round(sum(seam_shifts), 6),
        }

    # Fallback: scale item x-centers by L / start_len without scaling shapes
    scale = target_L / float(start_len)
    pieces = data["pieces"] if data is not None else None
    for it in placed:
        tr = it["transformation"]
        if pieces is not None:
            p = pieces[int(it["item_id"])]
            if "radius" in p:
                cx = float(tr["translation"][0])
            else:
                pts = core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
                cx = 0.5 * (float(np.min(pts[:, 0])) + float(np.max(pts[:, 0])))
        else:
            cx = float(tr["translation"][0])
        tr["translation"][0] = float(tr["translation"][0]) + (scale - 1.0) * cx

    sol["strip_width"] = target_L
    return out, {
        "method": "scale_centers",
        "start_len": float(start_len),
        "deficit": float(deficit),
        "scale": round(scale, 8),
    }


def _pairwise_gap_stats(
    geoms: list[tuple[Any, float, tuple[float, float, float, float]]],
    count_thresholds: tuple[float, ...] = (1.02, 1.0),
) -> tuple[float | None, dict[float, int]]:
    """Exact sweep-line Shapely pairwise minimum distance and threshold counts."""
    n = len(geoms)
    counts = {th: 0 for th in count_thresholds}
    if n < 2:
        return None, counts

    max_th = max(count_thresholds) if count_thresholds else 0.0
    # Sort by bbox min_x for exact sweep-line pruning
    ordered = sorted(geoms, key=lambda g: g[2][0])
    best_gap = math.inf
    for i in range(n):
        gi, ri, (minx_i, miny_i, maxx_i, maxy_i) = ordered[i]
        for j in range(i + 1, n):
            gj, rj, (minx_j, miny_j, maxx_j, maxy_j) = ordered[j]
            dx = minx_j - maxx_i
            prune_lim = max(max_th, best_gap)
            if dx > prune_lim:
                break
            dy = max(0.0, max(miny_i - maxy_j, miny_j - maxy_i))
            if dy > prune_lim:
                continue
            raw_d = float(gi.distance(gj)) - ri - rj
            if raw_d < 0.0:
                raw_d = 0.0
            if raw_d < best_gap:
                best_gap = raw_d
            for th in count_thresholds:
                if raw_d < th - 1e-9:
                    counts[th] += 1
    return (float(best_gap) if math.isfinite(best_gap) else None), counts


def measure_warm_strip_gaps(
    data: dict[str, Any],
    warm_doc: dict[str, Any],
) -> dict[str, Any]:
    """Measure exact unpadded pairwise min gap (Shapely) and wall clearance on a Sparrow warm doc."""
    pieces = data["pieces"]
    placed_items = warm_doc["solution"]["layout"]["placed_items"]
    strip_h = float(warm_doc.get("strip_height", data["W"]))
    strip_w = float(warm_doc["solution"]["strip_width"])

    geoms: list[tuple[Any, float, tuple[float, float, float, float]]] = []
    min_wall_gap = math.inf
    for it in placed_items:
        p = pieces[int(it["item_id"])]
        tr = it["transformation"]
        if "radius" in p:
            cx, cy = float(tr["translation"][0]), float(tr["translation"][1])
            r = float(p["radius"])
            bb = (cx - r, cy - r, cx + r, cy + r)
            geoms.append((Point(cx, cy), r, bb))
        else:
            pts = core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
            poly = Polygon(pts)
            minx, miny = float(np.min(pts[:, 0])), float(np.min(pts[:, 1]))
            maxx, maxy = float(np.max(pts[:, 0])), float(np.max(pts[:, 1]))
            bb = (minx, miny, maxx, maxy)
            geoms.append((poly, 0.0, bb))
        wall_d = min(bb[0], strip_w - bb[2], bb[1], strip_h - bb[3])
        if wall_d < min_wall_gap:
            min_wall_gap = wall_d

    true_min_gap, counts = _pairwise_gap_stats(geoms, count_thresholds=(1.02, 1.0))
    return {
        "true_min_gap": true_min_gap,
        "min_wall_gap": float(min_wall_gap) if math.isfinite(min_wall_gap) else None,
        "n_pairs_below_1.02": int(counts[1.02]),
        "n_pairs_below_1.0": int(counts[1.0]),
        "n_items": len(placed_items),
    }


def measure_output_min_gap(
    data: dict[str, Any],
    output: dict[str, Any],
) -> float | None:
    """Measure exact Shapely pairwise minimum distance on a checker-format output dict."""
    by_id = {p["id"]: p for p in data["pieces"]}
    geoms: list[tuple[Any, float, tuple[float, float, float, float]]] = []
    for q in output.get("placements", []):
        p = by_id[q["piece_id"]]
        if "center" in q:
            cx, cy = float(q["center"][0]), float(q["center"][1])
            r = float(p["radius"])
            geoms.append((Point(cx, cy), r, (cx - r, cy - r, cx + r, cy + r)))
        else:
            pts = np.asarray(q["vertices"], dtype=np.float64)
            poly = Polygon(pts)
            bb = (float(np.min(pts[:, 0])), float(np.min(pts[:, 1])), float(np.max(pts[:, 0])), float(np.max(pts[:, 1])))
            geoms.append((poly, 0.0, bb))
    min_gap, _ = _pairwise_gap_stats(geoms, count_thresholds=())
    return min_gap


def split_strip_into_3_regions(
    data: dict[str, Any],
    warm_doc: dict[str, Any],
    blocks_meta: list[dict[str, int]],
    use_pad_warm: bool = False,
) -> list[dict[str, Any]]:
    """Cut an n+1 warm-start strip into 3 region Sparrow warm-start docs at block boundaries."""
    placed_all = warm_doc["solution"]["layout"]["placed_items"]
    cuts = choose_3_region_cuts([int(b["k"]) for b in blocks_meta])
    sep = float(warm_doc.get("min_item_separation", parity.SEP))

    regions: list[dict[str, Any]] = []
    for r_idx, (b_start, b_end) in enumerate(cuts):
        seg_meta = blocks_meta[b_start:b_end]
        seg_k = sum(int(b["k"]) for b in seg_meta)
        seg_items: list[dict[str, Any]] = []
        for b in seg_meta:
            s_idx = int(b["start_item_idx"])
            cnt = int(b["count_items"])
            seg_items.extend(copy.deepcopy(placed_all[s_idx : s_idx + cnt]))

        zero_items, zero_len = normalize_placed_x(data, seg_items, left_margin=0.0)
        if use_pad_warm:
            raw_doc = st.warm_doc(data, zero_items, seg_k)
            raw_doc["name"] = f"seg_{r_idx}"
            raw_doc["min_item_separation"] = sep
            raw_doc["solution"]["strip_width"] = float(zero_len)
            seg_doc = pad_warm(raw_doc, sep=sep)
        else:
            shifted, seg_len = normalize_placed_x(data, seg_items, left_margin=SEG_WALL_PAD_MM)
            seg_doc = st.warm_doc(data, shifted, seg_k)
            seg_doc["name"] = f"seg_{r_idx}"
            seg_doc["solution"]["strip_width"] = float(seg_len + 2.0 * SEG_WALL_PAD_MM)

        regions.append(
            {
                "region_index": r_idx,
                "k": seg_k,
                "doc": seg_doc,
                "orig_block": {"k": seg_k, "items": zero_items, "length": zero_len},
                "orig_length": zero_len,
            }
        )
    return regions


def recombine_regions_c2(
    data: dict[str, Any],
    region_blocks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float]:
    """Recombine compressed region blocks using C2 edge-profile composition (with 0/180 deg DP)."""
    variants = parity._prepare_block_variants(data, region_blocks)
    counts = [1] * len(region_blocks)
    order_seq = parity.optimize_order_and_orient(counts, variants)
    placed, total_len = parity.place_profile_sequence(data, order_seq, variants)
    return placed, float(total_len)


def evaluate_solution_strip(
    data: dict[str, Any],
    placed_items: list[dict[str, Any]] | None,
    target_n: int,
    start_len: float,
    seed: int = 42,
    required_margin: float = 1.0001,
    allow_jitter_rescue: bool = False,
) -> dict[str, Any]:
    """Validate a strip layout (jitter + unchanged checker + margin >= 1.0001) and compute end_len, saved_mm, fits."""
    L = float(data["L"])
    if not placed_items:
        return {
            "valid": False,
            "end_len": float(start_len),
            "saved_mm": 0.0,
            "fits": False,
            "min_gap_lb": None,
            "min_gap_before_jitter": None,
            "min_gap_after_jitter": None,
            "jitter_applied": False,
            "reason": "no_placed_items",
        }

    norm_items, raw_len = normalize_placed_x(data, placed_items, left_margin=0.0)
    # Rigidly align y into [0, W] if tiny f32 wall rounding pushed min_y slightly < 0 or max_y > W
    min_y = math.inf
    max_y = -math.inf
    pieces = data["pieces"]
    for it in norm_items:
        p = pieces[int(it["item_id"])]
        tr = it["transformation"]
        if "radius" in p:
            cy, r = float(tr["translation"][1]), float(p["radius"])
            min_y = min(min_y, cy - r)
            max_y = max(max_y, cy + r)
        else:
            pts = core.transform(p["vertices"], float(tr["rotation"]), tr["translation"])
            min_y = min(min_y, float(np.min(pts[:, 1])))
            max_y = max(max_y, float(np.max(pts[:, 1])))
    strip_h = float(data["W"])
    if math.isfinite(min_y) and math.isfinite(max_y) and (max_y - min_y) <= strip_h + 1e-6:
        dy = 0.0
        if min_y < 0.0:
            dy = -min_y
        elif max_y > strip_h:
            dy = strip_h - max_y
        if dy != 0.0:
            for it in norm_items:
                it["transformation"]["translation"][1] = float(it["transformation"]["translation"][1]) + dy

    wide_L = int(math.ceil(max(L, raw_len + 10.0)))
    wide_data = dict(data, L=wide_L)
    sdoc = st.warm_doc(wide_data, norm_items, target_n)
    out = sb.to_output(wide_data, sdoc)

    min_gap_before = measure_output_min_gap(wide_data, out)
    ok0, v0, aud0 = parity.check_with_margin(wide_data, out, required_margin=required_margin)
    jitter_applied = False
    final_out = out

    if allow_jitter_rescue:
        # T1c rule: if checker fails or count wrong, micro_jitter cannot rescue;
        # if checker passes but gap < required_margin, call safety.micro_jitter to push gap >= required_margin.
        if not v0.get("valid") or int(v0.get("n", 0)) != target_n:
            errs = v0.get("errors") or []
            err_tag = ";".join(str(e) for e in errs[:2]) if errs else ""
            return {
                "valid": False,
                "end_len": float(start_len),
                "saved_mm": 0.0,
                "fits": False,
                "min_gap_lb": aud0.get("minimum_gap_lower_bound_mm"),
                "min_gap_before_jitter": min_gap_before,
                "min_gap_after_jitter": None,
                "jitter_applied": False,
                "reason": f"invalid_pre_jitter:valid={v0.get('valid')},n={v0.get('n')},margin_ok={aud0.get('margin_ok')},err={err_tag}",
            }
        if not ok0:
            try:
                cand_j, jmeta = safety.micro_jitter(wide_data, out, seed=seed)
                ok_j, vj, aud_j = parity.check_with_margin(wide_data, cand_j, required_margin=required_margin)
                min_gap_after = measure_output_min_gap(wide_data, cand_j)
                if ok_j and int(vj.get("n", 0)) == target_n:
                    final_out, v0, aud0 = cand_j, vj, aud_j
                    jitter_applied = bool(jmeta.get("applied", True))
                else:
                    return {
                        "valid": False,
                        "end_len": float(start_len),
                        "saved_mm": 0.0,
                        "fits": False,
                        "min_gap_lb": aud_j.get("minimum_gap_lower_bound_mm"),
                        "min_gap_before_jitter": min_gap_before,
                        "min_gap_after_jitter": min_gap_after,
                        "jitter_applied": False,
                        "reason": f"jitter_failed_margin:before={min_gap_before},after={min_gap_after}",
                    }
            except Exception as exc:  # noqa: BLE001
                return {
                    "valid": False,
                    "end_len": float(start_len),
                    "saved_mm": 0.0,
                    "fits": False,
                    "min_gap_lb": aud0.get("minimum_gap_lower_bound_mm"),
                    "min_gap_before_jitter": min_gap_before,
                    "min_gap_after_jitter": None,
                    "jitter_applied": False,
                    "reason": f"jitter_exception:{exc}",
                }
        else:
            min_gap_after = min_gap_before
    else:
        if not ok0 or int(v0.get("n", 0)) != target_n:
            return {
                "valid": False,
                "end_len": float(start_len),
                "saved_mm": 0.0,
                "fits": False,
                "min_gap_lb": aud0.get("minimum_gap_lower_bound_mm"),
                "min_gap_before_jitter": min_gap_before,
                "min_gap_after_jitter": None,
                "jitter_applied": False,
                "reason": f"invalid_pre_jitter:valid={v0.get('valid')},n={v0.get('n')},margin_ok={aud0.get('margin_ok')}",
            }
        try:
            cand_j, jmeta = safety.micro_jitter(wide_data, out, seed=seed)
            ok_j, vj, aud_j = parity.check_with_margin(wide_data, cand_j, required_margin=required_margin)
            if ok_j and int(vj.get("n", 0)) == target_n:
                final_out, v0, aud0 = cand_j, vj, aud_j
                jitter_applied = bool(jmeta.get("applied", False))
        except Exception:  # noqa: BLE001
            pass
        min_gap_after = measure_output_min_gap(wide_data, final_out) if jitter_applied else min_gap_before

    min_x, max_x = compute_output_x_bounds(data, final_out)
    # Shift output placements so min_x == 0.0 before checking original sheet L
    if min_x != 0.0:
        shifted_placements = []
        for q in final_out["placements"]:
            q2 = dict(q)
            if "center" in q2:
                q2["center"] = [float(q2["center"][0]) - min_x, float(q2["center"][1])]
            else:
                pts = np.asarray(q2["vertices"], dtype=np.float64)
                pts[:, 0] -= min_x
                q2["vertices"] = pts.tolist()
            shifted_placements.append(q2)
        final_out = {"placements": shifted_placements}
        min_x, max_x = compute_output_x_bounds(data, final_out)

    end_len = float(max_x - min_x)
    # Re-verify on exact wide_data (and original data if end_len <= L)
    check_sheet = data if end_len <= L + 1e-6 else wide_data
    ok_f, vf, aud_f = parity.check_with_margin(check_sheet, final_out, required_margin=required_margin)
    if not ok_f or int(vf.get("n", 0)) != target_n:
        return {
            "valid": False,
            "end_len": float(start_len),
            "saved_mm": 0.0,
            "fits": False,
            "min_gap_lb": aud_f.get("minimum_gap_lower_bound_mm"),
            "min_gap_before_jitter": min_gap_before,
            "min_gap_after_jitter": min_gap_after,
            "jitter_applied": jitter_applied,
            "reason": f"invalid_post_jitter:valid={vf.get('valid')},n={vf.get('n')},margin_ok={aud_f.get('margin_ok')}",
        }

    saved_mm = float(start_len) - end_len
    fits = bool(end_len <= L + 1e-6)
    return {
        "valid": True,
        "end_len": round(end_len, 6),
        "saved_mm": round(saved_mm, 6),
        "fits": fits,
        "min_gap_lb": aud_f.get("minimum_gap_lower_bound_mm"),
        "min_gap_before_jitter": min_gap_before,
        "min_gap_after_jitter": min_gap_after,
        "jitter_applied": jitter_applied,
        "reason": None,
    }


_TS_RE = re.compile(r"\[(\d{2}):(\d{2}):(\d{2})\]")
_EXPL_INIT_RE = re.compile(r"\[EXPL\] starting optimization with initial width:\s*([0-9.]+)")
_EXPL_FEAS_RE = re.compile(r"\[EXPL\] feasible solution found!\s*\(width:\s*([0-9.]+)")
_EXPL_TARGET_RE = re.compile(r"\[EXPL\] target width\s*([0-9.]+)\s*reached\s*\(width:\s*([0-9.]+)\)")
_EXPL_INFEAS_RE = re.compile(r"\[EXPL\] unable to reach feasibility\s*\(width:\s*([0-9.]+).*?min loss:\s*([^\)]+)\)")
_CMPR_OK_RE = re.compile(r"\[CMPR\] success at\s*([0-9.]+)%\s*\(([0-9.]+)")
_CMPR_FAIL_RE = re.compile(r"\[CMPR\] failed at")
_SEP_INIT_LOSS_RE = re.compile(r"\[SEP\] separating at width:\s*([0-9.]+) and loss:\s*([^\r\n]+)")
_SEP_MIN_L_RE = re.compile(r"\[SEP\]\s+\[s:\d+,i:\d+\]\s+\([^\)]+\)\s+min_l:\s*([^\r\n]+)")


def parse_numfmt_loss(token: str) -> float | None:
    """Parse Sparrow numfmt loss string (e.g. '0', '12.3', '162 K', '1.4 M') into float."""
    s = token.strip()
    if not s:
        return None
    mult = 1.0
    parts = s.split()
    num_str = parts[0]
    if len(parts) >= 2:
        suf = parts[1].upper()
        if suf == "K":
            mult = 1e3
        elif suf == "M":
            mult = 1e6
        elif suf == "G":
            mult = 1e9
        elif suf == "M_SMALL" or parts[1] == "m":
            mult = 1e-3
    try:
        return float(num_str) * mult
    except ValueError:
        return None


def parse_sparrow_log(log_text: str) -> dict[str, Any]:
    """Parse Sparrow 6186a79 log.txt for first_feasible_s and diagnostic counters."""
    first_feas_s: int | None = None
    n_expl_feas = 0
    n_expl_infeas = 0
    n_cmpr_ok = 0
    n_cmpr_fail = 0
    target_reached = False
    c4_enabled = False
    init_width: float | None = None
    init_loss: float | None = None
    init_loss_str: str | None = None
    final_loss: float | None = None
    final_loss_str: str | None = None
    best_width: float | None = None
    warnings: list[str] = []
    errors: list[str] = []

    for line in log_text.splitlines():
        ts_m = _TS_RE.search(line)
        sec = (int(ts_m.group(1)) * 3600 + int(ts_m.group(2)) * 60 + int(ts_m.group(3))) if ts_m else None

        if "C4 exact geometry enabled" in line:
            c4_enabled = True
        if "[WARN]" in line:
            warnings.append(line.strip()[:180])
        if "[ERROR]" in line or "panicked" in line or "Error:" in line:
            errors.append(line.strip()[:180])

        m_init = _EXPL_INIT_RE.search(line)
        if m_init and init_width is None:
            init_width = float(m_init.group(1))

        m_loss = _SEP_INIT_LOSS_RE.search(line)
        if m_loss and init_loss_str is None:
            init_loss_str = m_loss.group(2).strip()
            init_loss = parse_numfmt_loss(init_loss_str)

        m_ef = _EXPL_FEAS_RE.search(line)
        if m_ef:
            n_expl_feas += 1
            w = float(m_ef.group(1))
            best_width = w if best_width is None else min(best_width, w)
            if first_feas_s is None and sec is not None:
                first_feas_s = sec

        m_et = _EXPL_TARGET_RE.search(line)
        if m_et:
            target_reached = True
            w = float(m_et.group(2))
            best_width = w if best_width is None else min(best_width, w)
            if first_feas_s is None and sec is not None:
                first_feas_s = sec

        m_ml = _SEP_MIN_L_RE.search(line)
        if m_ml:
            tok = m_ml.group(1).strip()
            val = parse_numfmt_loss(tok)
            if val is not None and (final_loss is None or val < final_loss):
                final_loss = val
                final_loss_str = tok

        m_ei = _EXPL_INFEAS_RE.search(line)
        if m_ei:
            n_expl_infeas += 1
            tok = m_ei.group(2).strip()
            val = parse_numfmt_loss(tok)
            if val is not None and (final_loss is None or val < final_loss):
                final_loss = val
                final_loss_str = tok

        m_co = _CMPR_OK_RE.search(line)
        if m_co:
            n_cmpr_ok += 1
            w = float(m_co.group(2))
            best_width = w if best_width is None else min(best_width, w)
            if first_feas_s is None and sec is not None:
                first_feas_s = sec

        if _CMPR_FAIL_RE.search(line):
            n_cmpr_fail += 1

    # Summarize diagnostic reason concisely
    if errors:
        diag = f"error:{errors[0][:100]}"
    elif n_expl_feas == 0 and n_cmpr_ok == 0:
        if n_expl_infeas > 0:
            diag = f"no_feasible_shrink(expl_infeas={n_expl_infeas})"
        elif n_cmpr_fail > 0:
            diag = f"no_cmpr_success(cmpr_fail={n_cmpr_fail})"
        elif init_width is None:
            diag = "no_expl_started_or_killed_early"
        else:
            diag = "no_improvement_logged"
    else:
        diag = f"improved(expl_feas={n_expl_feas},cmpr_ok={n_cmpr_ok},target={target_reached})"

    if target_reached or n_expl_feas > 0:
        final_loss = 0.0
        final_loss_str = "0"

    return {
        "first_feasible_s": first_feas_s,
        "n_expl_feas": n_expl_feas,
        "n_expl_infeas": n_expl_infeas,
        "n_cmpr_ok": n_cmpr_ok,
        "n_cmpr_fail": n_cmpr_fail,
        "target_reached": target_reached,
        "c4_enabled": c4_enabled,
        "init_width": init_width,
        "init_loss": init_loss,
        "init_loss_str": init_loss_str,
        "final_loss": final_loss,
        "final_loss_str": final_loss_str,
        "best_log_width": best_width,
        "n_warnings": len(warnings),
        "n_errors": len(errors),
        "diag_reason": diag,
    }
