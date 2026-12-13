"""Kit tiling (pattern replication) seed for the sparrow add-a-kit controller.

1. Tile: for k kits and r rows, strip-pack k kits in a strip of height H=(W-(r-1)*gap)/r
   with the patched sparrow CLI (target width 0 => plain width minimisation, default
   0.1% shrink step), then normalise the tile to its actual extents.
2. Replicate: floor((L+gap)/(w+gap)) tiles per row, r rows, gap 2.0 mm between tile
   bounding boxes (>= SAFE_GAP). Every replicated layout passes the checker before use.
3. Seed: the best tiled layout becomes a sparrow warm-start document and sparrow_warm's
   add-a-kit loop (append one kit, squeeze back to L) runs for the remaining time.
The incumbent always starts from pipeline.baseline and only checker-valid layouts replace it.
"""
import argparse
import json
import math
from pathlib import Path
import time

import numpy as np

import sparrow_warm as sw

core, judge = sw.core, sw.judge
RESERVE = sw.RESERVE
TILE_GAP = 2.0
TILE_SHRINK = 0.001  # sparrow's default shrink step; target 0 is never reached


def unnest(result):
    if result is not None and 'instance' in result:  # tolerate a nested {instance, solution} document
        result = dict(result['instance'], solution=result['solution'])
    return result


def min_height(p):
    """Smallest vertical extent of a piece over rotations (1 degree grid)."""
    if 'radius' in p:
        return 2.0*p['radius']
    v = np.asarray(p['vertices'], dtype=float)
    return min(float(np.ptp(core.transform(v, a, (0, 0))[:, 1])) for a in range(180))


def tile_from_result(data, result):
    """Placed items of a tile solution, translated so the tile's extents start at (0, 0)."""
    items = result['solution']['layout']['placed_items']
    lo, hi = np.full(2, np.inf), np.full(2, -np.inf)
    for it in items:
        tr = it['transformation']
        v = core.transform(core.shape_polygon(data['pieces'][it['item_id']]), tr['rotation'], tr['translation'])
        lo, hi = np.minimum(lo, v.min(axis=0)), np.maximum(hi, v.max(axis=0))
    tile = [dict(item_id=it['item_id'], transformation=dict(
        rotation=float(it['transformation']['rotation']),
        translation=[float(it['transformation']['translation'][0]-lo[0]),
                     float(it['transformation']['translation'][1]-lo[1])])) for it in items]
    return tile, float(hi[0]-lo[0]), float(hi[1]-lo[1])


def tiles_per_row(L, tile_w, gap=TILE_GAP):
    return math.floor((L+gap)/(tile_w+gap))


def replicate(tile, tile_w, H, per_row, rows, gap=TILE_GAP):
    placed = []
    for i in range(rows):
        for j in range(per_row):
            dx, dy = j*(tile_w+gap), i*(H+gap)
            for it in tile:
                tx, ty = it['transformation']['translation']
                placed.append(dict(item_id=it['item_id'], transformation=dict(
                    rotation=it['transformation']['rotation'], translation=[tx+dx, ty+dy])))
    return placed


def warm_doc(data, placed_items, n):
    """Sparrow warm-start document (instance fields + solution) for n kits laid out as placed_items."""
    doc = sw.instance_doc(data, n)
    doc['solution'] = dict(strip_width=0.0, layout=dict(container_id=0, placed_items=placed_items, density=0.0),
                           density=0.0, run_time_sec=0)
    doc['solution']['strip_width'] = float(sw.extents(data, doc))
    return doc


def tile_phase(data, tile_deadline, folder, seed, workers, gap=TILE_GAP, ks=(1, 2, 3), rs=(1, 2, 3)):
    L, W = float(data['L']), float(data['W'])
    tallest = max(min_height(p) for p in data['pieces'])
    combos = [(k, r) for r in rs for k in ks if (W-(r-1)*gap)/r >= tallest]
    events, best = [], None
    for idx, (k, r) in enumerate(combos):
        remaining = tile_deadline-time.perf_counter()
        if remaining < 2:
            break
        seconds = max(1, math.floor(remaining/(len(combos)-idx)))
        H = (W-(r-1)*gap)/r
        doc = sw.instance_doc(data, k)
        doc['strip_height'] = float(H)
        event = dict(k=k, r=r, H=H, seconds=seconds)
        result, info = sw.run_cli(doc, folder/f'tile_{idx}_k{k}_r{r}', seconds, seed+idx, 0.0, workers, TILE_SHRINK)
        event.update(info)
        result = unnest(result)
        if result is None:
            event['error'] = 'no output'
            events.append(event)
            continue
        tile, w, h = tile_from_result(data, result)
        per_row = tiles_per_row(L, w, gap)
        kits = per_row*r*k
        event.update(tile_w=w, tile_h=h, per_row=per_row, kits=kits, leftover=L-(per_row*(w+gap)-gap))
        if h > H+core.EPS or per_row < 1:
            event['error'] = 'tile does not fit'
            events.append(event)
            continue
        placed = replicate(tile, w, H, per_row, r, gap)
        out = core.relabel(data, sw.placements_from_doc(data, dict(solution=dict(layout=dict(placed_items=placed)))))
        verdict = judge(data, out)
        event['validation'] = {key: verdict.get(key) for key in ('valid', 'n')}
        events.append(event)
        if not verdict['valid'] or verdict['n'] != kits:
            continue
        key = (kits, -event['leftover'])
        if best is None or key > best['key']:
            best = dict(key=key, k=k, r=r, H=H, tile_w=w, kits=kits, placed=placed, output=out)
    return best, events


def solve(data, budget=120, seed=42, workdir=None, workers=3, tile_share=0.25):
    start = time.perf_counter()
    deadline = start+budget-RESERVE
    folder = Path(workdir) if workdir else sw.ROOT/'artifacts'/f'tile_{time.time_ns()}'
    folder.mkdir(parents=True, exist_ok=True)
    best, base = core.baseline(data)
    verdict = judge(data, best)
    initial_n, ub = verdict['n'], base['area_upper_bound']
    L = float(data['L'])
    tile_deadline = min(deadline, start+tile_share*budget)
    tiled, tile_events = tile_phase(data, tile_deadline, folder, seed, workers)
    chosen = None
    if tiled is not None:
        chosen = {key: tiled[key] for key in ('k', 'r', 'H', 'tile_w', 'kits')}
        candidate = judge(data, tiled['output'])
        if candidate['valid'] and candidate['n'] > verdict['n']:
            best, verdict = tiled['output'], candidate
    attempts = []
    doc = warm_doc(data, tiled['placed'], tiled['kits']) if tiled is not None else None
    n = tiled['kits']+1 if tiled is not None else None
    for index in range(256):
        remaining = deadline-time.perf_counter()
        if doc is None or remaining < 2 or n > ub:
            break
        event = dict(index=index, mode='warm', target_n=n, seconds=math.floor(remaining))
        result, info = sw.run_cli(sw.append_kit(data, doc), folder/f'attempt_{index}', math.floor(remaining),
                                  seed+100+index, L, workers, 1.0)
        event.update(info)
        result = unnest(result)
        if result is None:
            event['error'] = 'no output'
            attempts.append(event)
            break
        width = result['solution']['strip_width']
        event['strip_width'] = width
        output = core.crop_layout(data, sw.placements_from_doc(data, result))
        candidate = judge(data, output)
        event['validation'] = {key: candidate.get(key) for key in ('valid', 'n', 'WA')}
        fitted = width <= L+1e-6 and candidate['valid'] and candidate['n'] >= n
        if candidate['valid'] and candidate['n'] > verdict['n']:
            best, verdict = output, candidate
        event['incumbent_n'] = verdict['n']
        event['elapsed'] = time.perf_counter()-start
        attempts.append(event)
        if not fitted:
            break  # warm insertion failed within the remaining time
        doc, n = result, n+1
    remaining = deadline-time.perf_counter()
    if tiled is None and remaining >= 4:  # no usable tile: fall back to sparrow_warm's cold start
        cold, meta = sw.solve(data, remaining+RESERVE, seed, folder/'cold', workers=workers)
        attempts = [dict(e, mode='fallback_'+e['mode']) for e in meta['attempts']]
        candidate = judge(data, cold)
        if candidate['valid'] and candidate['n'] > verdict['n']:
            best, verdict = cold, candidate
    best = json.loads(json.dumps(best, allow_nan=False))
    verdict = judge(data, best)
    if not verdict['valid']:
        raise RuntimeError('Final incumbent failed unchanged checker')
    return best, dict(verdict, method='sparrow_tile', seed=seed, tile_share=tile_share, tile_gap=TILE_GAP,
                      chosen=chosen, baseline_n=initial_n, area_upper_bound=ub, budget_seconds=budget,
                      tile_events=tile_events, attempts=attempts, elapsed_seconds=time.perf_counter()-start)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--budget', type=float, default=120)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--workers', type=int, default=3)
    p.add_argument('--tile-share', type=float, default=0.25)
    a = p.parse_args()
    data = json.loads(Path(a.input).read_text(encoding='utf8'))
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    result, metrics = solve(data, a.budget, a.seed, out.parent/'work', a.workers, a.tile_share)
    out.write_text(json.dumps(result, allow_nan=False, separators=(',', ':')), encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding='utf8')
    print(json.dumps({k: v for k, v in metrics.items() if k not in ('attempts', 'tile_events')}))


if __name__ == '__main__':
    main()
