"""Paired comparison of tune-bench variants vs control (same 50 holdout cases)."""
import collections, json, random, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
R = collections.defaultdict(dict)
for r in rows:
    R[r['variant']][r['case_id']] = r
ctrl = R.get('control', {})
print('runs per variant', {v: len(x) for v, x in R.items()}, '| invalid', sum(not r['accepted'] for r in rows),
      '| max wall %.1f' % max(r['wall_seconds'] for r in rows))
for v, x in sorted(R.items()):
    if v == 'control':
        continue
    cs = sorted(set(x) & set(ctrl))
    if not cs:
        continue
    a = sum(ctrl[c]['WA'] for c in cs); b = sum(x[c]['WA'] for c in cs)
    w = sum(x[c]['n'] > ctrl[c]['n'] for c in cs); l = sum(x[c]['n'] < ctrl[c]['n'] for c in cs)
    rng = random.Random(3); bs = []
    for _ in range(5000):
        s = [rng.choice(cs) for _ in cs]
        A = sum(ctrl[c]['WA'] for c in s); B = sum(x[c]['WA'] for c in s); bs.append(100*(B-A)/A)
    bs.sort()
    print(f'{v:10s} vs control: cases {len(cs):3d} kits {sum(ctrl[c]["n"] for c in cs)} -> {sum(x[c]["n"] for c in cs)} '
          f'WA {100*(b-a)/a:+.2f}% CI[{bs[124]:+.2f},{bs[4874]:+.2f}] W/T/L {w}/{len(cs)-w-l}/{l}')
