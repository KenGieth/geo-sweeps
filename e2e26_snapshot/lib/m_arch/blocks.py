"""Block solver: pack k kits tightly in a 1500-high strip, replicate/compose blocks along the sheet with an
unbounded-knapsack DP, then spend the remaining time on the full-sheet controller and keep the better result.

python blocks.py --input in.json --output out.json [--budget 105] [--seed 42] [--block-seconds 40]
                 [--ks auto] [--block-rot hybrid|free] [--gap 1.02]
"""
import argparse
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import solver_v2  # noqa: E402  (sets up warm/native/legacy import paths)
import safety  # noqa: E402

warm, legacy = solver_v2.warm, solver_v2.legacy
native, core = warm.native, warm.native.core
SPACING = 1.02 + 1e-3


def extent(output):
    xs = []
    for q in output['placements']:
        if 'center' in q:
            continue
        xs += [v[0] for v in q['vertices']]
    rad = {p['id']: p['radius'] for p in DATA['pieces'] if 'radius' in p}
    for q in output['placements']:
        if 'center' in q:
            r = rad[q['piece_id']]
            xs += [q['center'][0]-r, q['center'][0]+r]
    return min(xs), max(xs)


def shift(output, dx):
    out = []
    for q in output['placements']:
        q = dict(q)
        if 'center' in q:
            q['center'] = [q['center'][0]+dx, q['center'][1]]
        else:
            q['vertices'] = [[x+dx, y] for x, y in q['vertices']]
        out.append(q)
    return out


def solve_block(data, k, seconds, seed, folder, rot_sets, gap):
    area = core.kit_area(data)
    big = dict(data, L=int(max(2*data['L'], math.ceil(4*k*area/data['W']))))
    old = native.build_instance
    try:
        if rot_sets is not None:
            legacy.ps_rot.patch_sets(rot_sets)
        with safety.construction_gap(gap, native, core):
            payload = warm.invoke(big, k, max(1, int(seconds)), seed, folder, 'release')
    finally:
        native.build_instance = old
    out = payload['output']
    if not out or not out.get('placements'):
        return None
    lo, hi = extent(out)
    out = {'placements': shift(out, -lo)}
    v = native.judge(dict(big, L=int(math.ceil(hi-lo))+1), out)
    if not v['valid'] or v['n'] < k:
        return None
    return dict(k=k, length=hi-lo, output=out)


def compose(data, blocks):
    """Unbounded knapsack over 0.1 mm: maximise kits, tie-break shorter total length."""
    sp = int(math.ceil(SPACING*10))
    top = int(data['L']*10)+sp  # the last block needs no trailing spacing
    items = [(blk, int(math.ceil(blk['length']*10))+sp) for blk in blocks]
    best = [-1]*(top+1)
    choice = [None]*(top+1)
    best[0] = 0
    for w in range(top+1):
        if best[w] < 0:
            continue
        for i, (blk, cost) in enumerate(items):
            nw = w+cost
            if nw <= top and best[w]+blk['k'] > best[nw]:
                best[nw] = best[w]+blk['k']
                choice[nw] = (w, i)
    w_best = max(range(top+1), key=lambda w: (best[w], -w))
    seq, w = [], w_best
    while w and choice[w]:
        pw, i = choice[w]
        seq.append(items[i][0])
        w = pw
    seq.sort(key=lambda b: -b['length'])
    placements, x, sid = [], 0.0, 0
    for b in seq:
        for q in shift(b['output'], x):
            q = dict(q)
            q['set_id'] = q['set_id']+sid
            placements.append(q)
        sid += b['k']
        x += b['length']+SPACING
    return {'placements': placements}, sid


def solve(data, budget, seed, workdir, block_seconds, ks, block_rot, gap, max_pieces=64):
    global DATA
    DATA = data
    start = time.perf_counter()
    folder = Path(workdir)
    folder.mkdir(parents=True, exist_ok=True)
    npk = sum(p['quantity'] for p in data['pieces'])
    ub = math.floor(data['L']*data['W']/core.kit_area(data))
    if ks == 'auto':
        ks = [k for k in range(1, 13) if k*npk <= max_pieces and k <= ub][:5] or [1]
    else:
        ks = [int(k) for k in ks.split(',')]
    rot_sets = None
    if block_rot == 'hybrid':
        s = legacy.ps_rot.angle_sets(data, 'hybrid')
        rot_sets = s if legacy.ps_rot.sets_fit(data, s) else None
    blocks, log = [], []
    per = block_seconds/len(ks)
    for i, k in enumerate(ks):
        t = time.perf_counter()
        try:
            b = solve_block(data, k, per, seed+i, folder/f'block_{k}', rot_sets, gap)
        except Exception as exc:  # keep going; the full-sheet fallback still runs
            b = None
            log.append(dict(k=k, error=str(exc)[:200]))
        if b:
            blocks.append(b)
            log.append(dict(k=k, length=b['length'], kits_per_m=k/b['length']*1000, seconds=time.perf_counter()-t))
    best, best_meta = None, None
    if blocks:
        out, n = compose(data, blocks)
        v = native.judge(data, out)
        if v['valid']:
            best, best_meta = out, dict(source='blocks', n=v['n'], WA=v['WA'])
    remaining = budget-(time.perf_counter()-start)
    if remaining > 15:
        try:
            out2, meta2 = solver_v2.solve(data, 'gap102', remaining, seed, folder/'full', 3, 180, 'hybrid')
            v2 = native.judge(data, out2)
            if v2['valid'] and (best_meta is None or (v2['n'], -v2['WA']) > (best_meta['n'], -best_meta['WA'])):
                best, best_meta = out2, dict(source='full', n=v2['n'], WA=v2['WA'])
        except Exception as exc:
            log.append(dict(full_error=str(exc)[:200]))
    if best is None:
        best, _ = core.baseline(data)
        best_meta = dict(source='baseline')
    elif best_meta['source'] == 'blocks':
        audit = safety.margin_audit(data, best)
        if audit.get('margin_ok'):
            best, _ = safety.micro_jitter(data, best, seed, deadline=start+budget-1)
    v = native.judge(data, best)
    if not v['valid']:
        best, _ = core.baseline(data)
        v = native.judge(data, best)
    return best, dict(v, chosen=best_meta, blocks=log, ks=ks, block_rot=block_rot, elapsed=time.perf_counter()-start)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--budget', type=float, default=105)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--block-seconds', type=float, default=40)
    p.add_argument('--ks', default='auto')
    p.add_argument('--block-rot', choices=['hybrid', 'free'], default='hybrid')
    p.add_argument('--gap', type=float, default=1.02)
    p.add_argument('--threads', type=int, default=3)
    p.add_argument('--max-block-pieces', type=int, default=64)
    a = p.parse_args()
    data = json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    best, meta = solve(data, a.budget, a.seed, out.parent/'work', a.block_seconds, a.ks, a.block_rot, a.gap, a.max_block_pieces)
    out.write_text(json.dumps(best, allow_nan=False), encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta, indent=2, default=str), encoding='utf8')
    print(json.dumps({k: v for k, v in meta.items() if k not in ('blocks',)}, default=str))


if __name__ == '__main__':
    main()
