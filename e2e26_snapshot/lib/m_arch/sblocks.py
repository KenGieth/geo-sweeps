"""Sparrow block pipeline.

1. blocks: Sparrow strip-packs k kits (free rotation, separation SEP) in a 1500-high strip, minimising length.
2. compose: unbounded knapsack over block lengths -> most kits within L.
3. slide: push each block left against the previous ones until the true clearance hits SEP.
4. grow: append one more kit and let the patched Sparrow squeeze the strip back to L; repeat while it fits.
5. checker + margin audit + micro-jitter; fall back to the shelf baseline if anything fails.

python sblocks.py --input in.json --output out.json [--budget 105] [--seed 42] [--block-share 0.5]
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
from shapely.geometry import Polygon, Point
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent/'m_rot'))
sys.path.insert(0, str(ROOT))
import sparrow_warm as sw  # noqa: E402
import sparrow_tile as st  # noqa: E402
import safety  # noqa: E402

core, judge = sw.core, sw.judge
SEP = float(os.environ.get('SBLOCK_SEP', '1.021'))
SHRINK = float(os.environ.get('SBLOCK_SHRINK', '1.0'))
GROW_EXTRA = float(os.environ.get('SBLOCK_EXTRA', '2.0'))
sw.SEP = SEP
sw.APPEND_GAP = 3.0


def shape_at(data, it):
    p = data['pieces'][it['item_id']]
    tr = it['transformation']
    if 'radius' in p:
        return Point(tr['translation']).buffer(p['radius'], 64)
    return Polygon(core.transform(p['vertices'], tr['rotation'], tr['translation']))


def run_minimise(doc, folder, seconds, seed, workers=3):
    """Plain Sparrow strip minimisation (no target width): 80% exploration, 20% compression."""
    folder.mkdir(parents=True, exist_ok=False)
    (folder/'input.json').write_text(json.dumps(doc), encoding='utf8')
    env = {k: v for k, v in os.environ.items() if not k.startswith('SPARROW_')}
    e = max(1, int(seconds*0.8)-1)
    c = max(1, int(seconds)-e-1)
    cmd = [str(sw.EXE), '-i', 'input.json', '-e', str(e), '-c', str(c), '-s', str(seed), '--workers', str(workers)]
    try:
        subprocess.run(cmd, cwd=folder, env=env, capture_output=True, text=True, timeout=seconds+2)
    except subprocess.TimeoutExpired:
        pass
    out = folder/'output'/'final_kit.json'
    return st.unnest(json.loads(out.read_text())) if out.exists() else None


def make_block(data, k, seconds, seed, folder):
    res = run_minimise(sw.instance_doc(data, k), folder, seconds, seed)
    if res is None:
        return None
    tile, w, h = st.tile_from_result(data, res)
    if h > data['W']+1e-6:
        return None
    return dict(k=k, items=tile, length=w)


def compose(data, blocks):
    sp = int(math.ceil(SEP*10))+1
    top = int(data['L']*10)+sp
    items = [(b, int(math.ceil(b['length']*10))+sp) for b in blocks]
    best, choice = [-1]*(top+1), [None]*(top+1)
    best[0] = 0
    for w in range(top+1):
        if best[w] < 0:
            continue
        for i, (b, cost) in enumerate(items):
            nw = w+cost
            if nw <= top and best[w]+b['k'] > best[nw]:
                best[nw], choice[nw] = best[w]+b['k'], (w, i)
    w = max(range(top+1), key=lambda x: (best[x], -x))
    seq = []
    while w and choice[w]:
        pw, i = choice[w]
        seq.append(items[i][0])
        w = pw
    return sorted(seq, key=lambda b: -b['length'])


def compose_exact(blocks, m):
    """Shortest block sequence with exactly m kits (lengths include spacing), or None."""
    INF = float('inf')
    dp, ch = [0.0]+[INF]*m, [None]*(m+1)
    for t in range(1, m+1):
        for i, b in enumerate(blocks):
            if b['k'] <= t and dp[t-b['k']]+b['length']+SEP < dp[t]:
                dp[t], ch[t] = dp[t-b['k']]+b['length']+SEP, i
    if dp[m] == INF:
        return None
    seq, t = [], m
    while t:
        seq.append(blocks[ch[t]])
        t -= blocks[ch[t]]['k']
    return sorted(seq, key=lambda b: -b['length'])


def place_blocks(data, seq, slide_deadline, extra=0.01):
    """Lay blocks left to right; slide each block left until clearance to placed pieces reaches SEP."""
    placed, shapes = [], []
    x = 0.0
    for b in seq:
        dx = x
        moved = [dict(item_id=it['item_id'], transformation=dict(rotation=it['transformation']['rotation'],
                 translation=[it['transformation']['translation'][0]+dx, it['transformation']['translation'][1]]))
                 for it in b['items']]
        if shapes and time.perf_counter() < slide_deadline:
            tree = STRtree(shapes)
            own = [shape_at(data, it) for it in moved]
            lo, hi = 0.0, min(b['length'], 400.0)

            def ok(s):
                for g in own:
                    gs = Polygon([(px-s, py) for px, py in g.exterior.coords])
                    for j in tree.query(gs, predicate='dwithin', distance=SEP):
                        if gs.distance(shapes[j]) < SEP:
                            return False
                return True
            for _ in range(18):
                mid = (lo+hi)/2
                if ok(mid):
                    lo = mid
                else:
                    hi = mid
            shift = lo
            if shift > 0:
                for it in moved:
                    it['transformation']['translation'][0] -= shift
                dx -= shift
        placed.extend(moved)
        shapes.extend(shape_at(data, it) for it in moved)
        x = dx+b['length']+SEP+extra
    return placed


def to_output(data, doc):
    return core.relabel(data, sw.placements_from_doc(data, doc))


def solve(data, budget=105, seed=42, workdir=None, block_share=0.5, max_pieces=64):
    start = time.perf_counter()
    deadline = start+budget-6
    folder = Path(workdir or 'work')
    folder.mkdir(parents=True, exist_ok=True)
    npk = sum(p['quantity'] for p in data['pieces'])
    ub = math.floor(data['L']*data['W']/core.kit_area(data))
    ks = [k for k in range(1, 13) if k*npk <= max_pieces and k <= ub][:4] or [1]
    block_end = start+min(budget*block_share, budget-14)
    blocks, log = [], dict(ks=ks)
    for i, k in enumerate(ks):
        left = block_end-time.perf_counter()
        per = left/(len(ks)-i)
        if per < 4:
            break
        b = make_block(data, k, per, seed+i, folder/f'block_{k}')
        if b:
            blocks.append(b)
            log.setdefault('blocks', []).append(dict(k=k, length=round(b['length'], 2), kits_per_m=round(1000*k/b['length'], 4)))
    best, _ = core.baseline(data)
    bv = judge(data, best)
    best_n, src = bv['n'], 'baseline'
    doc = None
    if blocks:
        seq = compose(data, blocks)
        n = sum(b['k'] for b in seq)
        items = place_blocks(data, seq, deadline-5)
        doc = st.warm_doc(data, items, n)
        out = to_output(data, doc)
        v = judge(data, out)
        log['composed'] = dict(n=n, valid=v['valid'], extent=round(sw.extents(data, doc), 2))
        if v['valid'] and v['n'] > best_n:
            best, best_n, src = out, v['n'], 'blocks'
        elif not v['valid']:
            doc = None
    grow = []
    while blocks and deadline-time.perf_counter() > 8:
        target = best_n+1
        seq = compose_exact(blocks, target)
        if seq is None:
            break
        items = place_blocks(data, seq, 0.0, extra=GROW_EXTRA)  # no slide: keep the start feasible for sparrow's own shapes
        sdoc = st.warm_doc(data, items, target)
        width0 = sw.extents(data, sdoc)
        remaining = deadline-time.perf_counter()
        res, info = sw.run_cli(sdoc, folder/f'grow_{len(grow)}', max(4, int(remaining)-10), seed+100+len(grow), float(data['L']), 3, SHRINK)  # -e = seconds-2; leave room for overrun
        res = st.unnest(res)
        logf = folder/f'grow_{len(grow)}'/'output'/'log.txt'
        loglines = logf.read_text(errors='replace').splitlines() if logf.exists() else []
        warn = [l[:160] for l in loglines if 'WARN' in l or 'ERROR' in l or 'warm' in l.lower() or 'initial' in l.lower()][:4]
        ev = dict(target=target, start_width=round(width0, 1), seconds=round(info['cli_seconds'], 1), rc=str(info['returncode']), log=warn,
                  end_width=round(res['solution']['strip_width'], 1) if res else None)
        if res is None or res['solution']['strip_width'] > data['L']+1e-6:
            ev['fit'] = False
            grow.append(ev)
            break
        out = to_output(data, res)
        v = judge(data, out)
        ev.update(fit=True, valid=v['valid'], n=v['n'])
        grow.append(ev)
        if not v['valid'] or v['n'] <= best_n:
            break
        best, best_n, src = out, v['n'], 'grow'
    log['grow'] = grow
    if src != 'baseline':
        audit = safety.margin_audit(data, best)
        if audit.get('margin_ok'):
            best, _ = safety.micro_jitter(data, best, seed, deadline=start+budget-1)
    v = judge(data, best)
    if not v['valid']:
        best, _ = core.baseline(data)
        v = judge(data, best)
        src = 'baseline'
    return best, dict(v, source=src, log=log, elapsed=time.perf_counter()-start,
                      margin=safety.margin_audit(data, best))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--budget', type=float, default=105)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--block-share', type=float, default=0.5)
    p.add_argument('--max-block-pieces', type=int, default=64)
    a = p.parse_args()
    data = json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    best, meta = solve(data, a.budget, a.seed, out.parent/'work', a.block_share, a.max_block_pieces)
    out.write_text(json.dumps(best, allow_nan=False), encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta, indent=2, default=str), encoding='utf8')
    print(json.dumps({k: v for k, v in meta.items() if k not in ('log',)}, default=str))


if __name__ == '__main__':
    main()
