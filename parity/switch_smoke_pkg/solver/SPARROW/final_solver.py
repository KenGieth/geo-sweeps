"""Recommended solver (11/12/2026): the 'current' PackingSolver controller with rotations restricted
to multiples of ROT_STEP degrees (default 180: keep the input orientation or turn it over).

Why: on the 36 evaluation inputs (Kaggle, hard 120 s, unchanged checker) restricting rotations to
0/90/180/270 made PackingSolver nest denser (+0.80 density points at fixed kit count) and raised complete
kits vs the continuous-rotation controller; see RESULTS.md in this folder. Everything else (target ladder,
time split, incumbent checking, 8 s reserve) is the unchanged research_search/local_feasible controller.

Usage: python final_solver.py --input in.json --output out.json [--budget 120] [--seed 42] [--rot-step 90]
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent/'PS_WARM'))
import ps_rot  # noqa: E402
import warm  # noqa: E402

ROT_STEP = 180  # 0/180 only; falls back to 90 then continuous if a piece cannot fit


def fits_with_step(data, step):
    """True if every piece fits the sheet in at least one allowed orientation (bounding-box test)."""
    import math
    for p in data['pieces']:
        if 'radius' in p:
            if 2*p['radius'] > min(data['L'], data['W']):
                return False
            continue
        ok = False
        for a in range(0, 360, step):
            t = math.radians(a)
            xs = [x*math.cos(t)-y*math.sin(t) for x, y in p['vertices']]
            ys = [x*math.sin(t)+y*math.cos(t) for x, y in p['vertices']]
            if max(xs)-min(xs) <= data['L'] and max(ys)-min(ys) <= data['W']:
                ok = True
                break
        if not ok:
            return False
    return True


def main():
    import json
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument('--rot-step', type=int, default=ROT_STEP)
    p.add_argument('--input')
    known, rest = p.parse_known_args()
    rest = ['--input', known.input]+rest if known.input else rest
    step = known.rot_step
    if step and step < 360 and known.input:
        data = json.loads(Path(known.input).read_text(encoding='utf-8-sig'))
        for candidate in (step, 90, 0):  # fall back to finer angle sets if a piece cannot fit
            if candidate == 0 or fits_with_step(data, candidate):
                step = candidate
                break
    if step and step < 360:
        ps_rot.patch(step)
    sys.argv = [sys.argv[0]]+rest+([] if '--mode' in rest else ['--mode', 'current'])
    warm.main()


if __name__ == '__main__':
    main()
