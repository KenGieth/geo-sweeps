"""Restrict PackingSolver rotations to multiples of `step` degrees without editing the shared adapter.

Wraps PS_DEEP/native.build_instance (used by run_native and warm.invoke at call time) so every item's
allowed_rotations becomes the discrete set {0, step, 2*step, ...}; mirror stays forbidden.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent/'m_native'))
import native  # noqa: E402

_original = native.build_instance


def patch(step):
    angles = [float(a) for a in range(0, 360, int(step))]

    def build_instance(data, n, objective):
        instance = _original(data, n, objective)
        for item in instance['item_types']:
            item['allowed_rotations'] = [{'start': a, 'end': a, 'mirror': False} for a in angles]
        return instance
    native.build_instance = build_instance


def mrr_angle(vertices):
    """Rotation (degrees, [0,360)) that lays the piece's minimum-area bounding rectangle with its long side along x."""
    import math
    from shapely.geometry import Polygon
    rect = Polygon(vertices).minimum_rotated_rectangle
    xs, ys = rect.exterior.coords.xy
    e0 = (xs[1]-xs[0], ys[1]-ys[0])
    e1 = (xs[2]-xs[1], ys[2]-ys[1])
    long_edge = e0 if math.hypot(*e0) >= math.hypot(*e1) else e1
    return (-math.degrees(math.atan2(long_edge[1], long_edge[0]))) % 360.0


def angle_sets(data, mode):
    """Per-piece allowed angles. 'mrr180': {a, a+180} with a = mrr_angle; 'mix': {0, 180, a, a+180}; 'hybrid': {0, 180} for axis-aligned pieces, else {a, a+180}."""
    sets = []
    for p in data['pieces']:
        if 'radius' in p:
            sets.append([0.0])
            continue
        a = round(mrr_angle(p['vertices']), 6)
        base = {a % 360.0, (a+180.0) % 360.0}
        if mode == 'mix':
            base |= {0.0, 180.0}
        elif mode == 'hybrid':
            off = a % 90.0
            if min(off, 90.0-off) < 1.0:  # already axis-aligned in the input: keep the given orientation
                base = {0.0, 180.0}
        sets.append(sorted(base))
    return sets


def patch_sets(sets):
    """Restrict rotations per item type (same order as data['pieces'])."""
    def build_instance(data, n, objective):
        instance = _original(data, n, objective)
        for item, angles in zip(instance['item_types'], sets):
            item['allowed_rotations'] = [{'start': a, 'end': a, 'mirror': False} for a in angles]
        return instance
    native.build_instance = build_instance


def sets_fit(data, sets):
    """Bounding-box test: every piece fits the sheet in at least one of its allowed angles."""
    import math
    for p, angles in zip(data['pieces'], sets):
        if 'radius' in p:
            if 2*p['radius'] > min(data['L'], data['W']):
                return False
            continue
        ok = False
        for a in angles:
            t = math.radians(a)
            xs = [x*math.cos(t)-y*math.sin(t) for x, y in p['vertices']]
            ys = [x*math.sin(t)+y*math.cos(t) for x, y in p['vertices']]
            if max(xs)-min(xs) <= data['L'] and max(ys)-min(ys) <= data['W']:
                ok = True
                break
        if not ok:
            return False
    return True
