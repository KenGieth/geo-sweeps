"""Parameterised copy of the research_search/local_feasible controller (PS_DEEP/solver.py) for tuning
the 0/180 final solver: rotation set, starting density and per-attempt time caps.

Identical to solver.solve(mode='research_search') when --start-density 0.82 --cap-first 24 --cap-later 48.
python final_tuned.py --input in.json --output out.json [--budget 120 --seed 42 --rot-step 180
                      --start-density 0.82 --cap-first 24 --cap-later 48 --calls 8]
"""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
RES = ROOT.parent
sys.path.insert(0, str(RES/'m_rot'))
sys.path.insert(0, str(RES/'m_native'))
import native  # noqa: E402
import ps_rot  # noqa: E402

if 'PS_NATIVE_EXE' in os.environ:
    native.EXE = Path(os.environ['PS_NATIVE_EXE'])
core, judge, run_native = native.core, native.judge, native.run_native
RESERVE = 8


def solve(data, budget, seed, folder, start_density, cap_first, cap_later, calls):
    start = time.perf_counter()
    deadline = start+budget
    best, base = core.baseline(data)
    verdict = judge(data, best)
    initial_n, ub = verdict['n'], base['area_upper_bound']
    target = max(verdict['n']+1, min(ub, math.floor(start_density*data['L']*data['W']/core.kit_area(data))))
    attempts = []
    for index in range(calls):
        remaining = deadline-time.perf_counter()-RESERVE
        if remaining < 4 or verdict['n'] >= ub:
            break
        cap = cap_first if index < 2 else cap_later
        seconds = max(1, min(cap, math.floor(remaining-2)))
        target = min(ub, max(verdict['n']+1, target))
        event = dict(target_n=target, seed=seed+index, seconds=seconds)
        try:
            payload = run_native(data, target, seconds, seed+index, folder/f'native_{index}', 'local_feasible')
            candidate = judge(data, payload['output'])
            event['valid'], event['n'] = candidate['valid'], candidate['n']
            if candidate['valid'] and candidate['n'] > verdict['n']:
                best, verdict = payload['output'], candidate
            target = target+1 if candidate['valid'] and candidate['n'] == target else max(verdict['n']+1, target-1)
        except (subprocess.TimeoutExpired, RuntimeError, OSError, ValueError, KeyError) as exc:
            event['error'] = str(exc)
            target = max(verdict['n']+1, target-1)
        event['incumbent_n'] = verdict['n']
        attempts.append(event)
    best = json.loads(json.dumps(best, allow_nan=False))
    verdict = judge(data, best)
    if not verdict['valid']:
        raise RuntimeError('Final incumbent failed unchanged checker')
    return best, dict(verdict, baseline_n=initial_n, area_upper_bound=ub, attempts=attempts,
                      elapsed_seconds=time.perf_counter()-start)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--budget', type=float, default=120)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--rot-step', type=int, default=180)
    p.add_argument('--start-density', type=float, default=0.82)
    p.add_argument('--cap-first', type=int, default=24)
    p.add_argument('--cap-later', type=int, default=48)
    p.add_argument('--calls', type=int, default=8)
    p.add_argument('--rot-mode', choices=['step', 'mrr180', 'mix', 'hybrid'], default='step')
    a = p.parse_args()
    data = json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    sys.path.insert(0, str(RES/'m_rot'))
    from final_solver import fits_with_step
    step = a.rot_step
    if a.rot_mode != 'step':
        sets = ps_rot.angle_sets(data, a.rot_mode)
        if ps_rot.sets_fit(data, sets):
            ps_rot.patch_sets(sets)
            step = a.rot_mode
        else:
            a.rot_mode = 'step'
            step = 90
    if a.rot_mode == 'step':
        for candidate in (step, 180, 90, 0):  # never use an angle set in which some piece cannot fit
            if candidate == 0 or fits_with_step(data, candidate):
                step = candidate
                break
        if step:
            ps_rot.patch(step)
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    result, meta = solve(data, a.budget, a.seed, out.parent/'work', a.start_density, a.cap_first, a.cap_later, a.calls)
    meta.update(rot_step=step, start_density=a.start_density, cap_first=a.cap_first, cap_later=a.cap_later)
    out.write_text(json.dumps(result, allow_nan=False, separators=(',', ':')), encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta, indent=2, allow_nan=False), encoding='utf8')
    print(json.dumps({k: v for k, v in meta.items() if k != 'attempts'}))


if __name__ == '__main__':
    main()
