"""Sparrow add-a-kit controller (knapsack-style), using the patched sparrow CLI.

1. Cold: N0 kits from scratch; patched exploration jumps/shrinks toward strip width L
   and stops as soon as a feasible layout fits (SPARROW_TARGET_WIDTH=L).
2. Warm: keep the feasible N-kit layout, append one more kit to the right of it
   (feasible, strip widened), and let the same exploration squeeze back to L.
   GLS overlap minimisation must absorb the new kit into gaps of the existing layout.
3. Deadline: keep the best checked incumbent; if the last attempt never reached L,
   its narrowest feasible strip is cropped to the best L-window by complete kits.
All candidates pass the unchanged checker before becoming the incumbent.
"""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / 'FIT_FIX'))
sys.path.insert(0, str(ROOT.parent.parent / 'checker'))
import pipeline as core  # noqa: E402
from checker import check as judge  # noqa: E402

EXE = Path(os.environ.get('SPARROW_EXE', str(ROOT / 'bin' / 'sparrow_i1')))
RESERVE = 10.0
SEP = core.SAFE_GAP
APPEND_GAP = 3.0  # > SEP, keeps the appended kit strictly feasible in f32
ROT_STEP = None  # None = continuous rotation; e.g. 90.0 = stepped angles (ablation of restricted rotation)


def instance_doc(data, n):
    items = []
    for idx, p in enumerate(data['pieces']):
        if 'radius' in p:
            rot = {'mode': 'discrete', 'angles': [0.0]}
        elif ROT_STEP:
            rot = {'mode': 'stepped', 'step': float(ROT_STEP)}
        else:
            rot = {'mode': 'continuous'}
        items.append(dict(id=idx, orientation={'rotation': rot},
                          shape={'type': 'simple_polygon', 'data': [list(map(float, v)) for v in core.shape_polygon(p)]},
                          min_quality=None, demand=n*p['quantity']))
    return dict(name='kit', min_item_separation=SEP, items=items, strip_height=float(data['W']))


def placements_from_doc(data, doc):
    placed = []
    for it in doc['solution']['layout']['placed_items']:
        p = data['pieces'][it['item_id']]
        tr = it['transformation']
        q = {'piece_id': p['id']}
        if 'radius' in p:
            q['center'] = list(tr['translation'])
        else:
            q['vertices'] = core.transform(p['vertices'], tr['rotation'], tr['translation']).tolist()
        placed.append(q)
    return placed


def extents(data, doc):
    xmax = 0.0
    for it in doc['solution']['layout']['placed_items']:
        p = data['pieces'][it['item_id']]
        tr = it['transformation']
        v = core.transform(core.shape_polygon(p), tr['rotation'], tr['translation'])
        xmax = max(xmax, float(np.max(v[:, 0])))
    return xmax


def append_kit(data, doc):
    """Return a new warm-start document with one more kit shelf-packed right of the layout."""
    x0 = extents(data, doc)+APPEND_GAP
    shapes = []
    for idx, p in enumerate(data['pieces']):
        poly = np.asarray(core.shape_polygon(p), dtype=float)
        best = None
        for angle in ((0.0,) if 'radius' in p else ((0.0, 90.0) if not ROT_STEP or 90.0 % ROT_STEP == 0 else (0.0,))):
            v = core.transform(poly, angle, (0, 0))
            lo, hi = v.min(axis=0), v.max(axis=0)
            if hi[1]-lo[1] <= data['W']-1e-6 and (best is None or hi[1]-lo[1] < best[2]):
                best = (angle, lo, hi[1]-lo[1], hi[0]-lo[0])
        if best is None:
            raise ValueError('piece does not fit the strip height')
        shapes.extend([(idx, *best)]*p['quantity'])
    shapes.sort(key=lambda s: -s[3])  # tallest first
    placed, col_x, col_w, y = [], x0, 0.0, 0.0
    for idx, angle, lo, h, w in shapes:
        if y+h > data['W']:
            col_x, col_w, y = col_x+col_w+APPEND_GAP, 0.0, 0.0
        tx, ty = col_x-lo[0], y-lo[1]
        placed.append(dict(item_id=idx, transformation=dict(rotation=angle, translation=[float(tx), float(ty)])))
        y += h+APPEND_GAP
        col_w = max(col_w, w)
    width = col_x+col_w+APPEND_GAP
    new = json.loads(json.dumps(doc))
    for item in new['items']:
        item['demand'] += data['pieces'][item['id']]['quantity']
    lay = new['solution']['layout']
    lay['placed_items'] = lay['placed_items']+placed
    new['solution']['strip_width'] = float(width)
    return new


def run_cli(doc, folder, seconds, seed, target, workers, shrink_step):
    folder.mkdir(parents=True, exist_ok=False)
    (folder/'input.json').write_text(json.dumps(doc), encoding='utf8')
    env = dict(os.environ, SPARROW_TARGET_WIDTH=repr(float(target)), SPARROW_SHRINK_STEP=repr(float(shrink_step)))
    cmd = [str(EXE), '-i', 'input.json', '-e', str(max(1, int(seconds)-2)), '-c', '0', '-s', str(seed), '--workers', str(workers)]
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, text=True, timeout=max(2, seconds+1))  # CLI may overrun -e inside one long separation
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        rc = 'timeout'
    out = folder/'output'/'final_kit.json'
    result = json.loads(out.read_text()) if out.exists() else None
    return result, dict(cli_seconds=time.perf_counter()-t0, returncode=rc)


def solve(data, budget=120, seed=42, workdir=None, density=0.74, workers=3, shrink_step=1.0):
    start = time.perf_counter()
    deadline = start+budget-RESERVE
    folder = Path(workdir) if workdir else ROOT/'artifacts'/f'run_{time.time_ns()}'
    folder.mkdir(parents=True, exist_ok=True)
    best, base = core.baseline(data)
    verdict = judge(data, best)
    initial_n, ub = verdict['n'], base['area_upper_bound']
    L = float(data['L'])
    n = max(verdict['n']+1, min(ub, math.floor(density*L*data['W']/core.kit_area(data))))
    doc, attempts = None, []
    for index in range(256):
        remaining = deadline-time.perf_counter()
        if remaining < 2 or n > ub:
            break
        if doc is None:
            start_doc, mode = instance_doc(data, n), 'cold'
        else:
            start_doc, mode = append_kit(data, doc), 'warm'
        event = dict(index=index, mode=mode, target_n=n, seconds=math.floor(remaining))
        result, info = run_cli(start_doc, folder/f'attempt_{index}', math.floor(remaining), seed+index, L, workers, shrink_step)
        event.update(info)
        if result is None:
            event['error'] = 'no output'
            attempts.append(event)
            if doc is None:
                n = max(verdict['n']+1, n-1)
                continue
            break
        if 'instance' in result:  # tolerate a nested {instance, solution} output document
            result = dict(result['instance'], solution=result['solution'])
        width = result['solution']['strip_width']
        event['strip_width'] = width
        output = core.crop_layout(data, placements_from_doc(data, result))
        candidate = judge(data, output)
        event['validation'] = {k: candidate.get(k) for k in ('valid', 'n', 'WA')}
        fitted = width <= L+1e-6 and candidate['valid'] and candidate['n'] >= n
        if candidate['valid'] and candidate['n'] > verdict['n']:
            best, verdict = output, candidate
        event['incumbent_n'] = verdict['n']
        event['elapsed'] = time.perf_counter()-start
        attempts.append(event)
        if fitted:
            doc, n = result, n+1
        elif doc is None:
            n = max(verdict['n']+1, n-1)  # cold start too ambitious: retry lower from scratch
        else:
            break  # warm insertion failed within the remaining time
    best = json.loads(json.dumps(best, allow_nan=False))
    verdict = judge(data, best)
    if not verdict['valid']:
        raise RuntimeError('Final incumbent failed unchanged checker')
    return best, dict(verdict, method='sparrow_warm', seed=seed, density=density, shrink_step=shrink_step,
                      baseline_n=initial_n, area_upper_bound=ub, budget_seconds=budget, attempts=attempts,
                      elapsed_seconds=time.perf_counter()-start)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--budget', type=float, default=120)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--density', type=float, default=0.74)
    p.add_argument('--shrink-step', type=float, default=1.0)
    p.add_argument('--workers', type=int, default=3)
    p.add_argument('--rot-step', type=float, default=None)
    a = p.parse_args()
    global ROT_STEP
    ROT_STEP = a.rot_step
    data = json.loads(Path(a.input).read_text(encoding='utf8'))
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    result, metrics = solve(data, a.budget, a.seed, out.parent/'work', a.density, a.workers, a.shrink_step)
    out.write_text(json.dumps(result, allow_nan=False, separators=(',', ':')), encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding='utf8')
    print(json.dumps({k: v for k, v in metrics.items() if k != 'attempts'}))


if __name__ == '__main__':
    main()
