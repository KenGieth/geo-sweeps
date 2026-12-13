"""Run final_solver on one shard of the holdout plan under the hard 120 s harness and the unchanged checker.

python gha_bench.py --data <dir with set_*.json> --shard K --shards N --out rows_K.jsonl
Each row: case_id, stratum, n, WA, utilization, accepted, wall_seconds, execution_status, cpus, platform.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parent
RES = ROOT.parent
sys.path.insert(0, str(RES/'m_check'))
from benchmark_fair import run_process, scored_verdict  # noqa: E402
from checker import check_files, parse_instance, load_json_text  # noqa: E402

SOLVER = RES/'m_rot'/'final_solver.py'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--data', required=True)
    p.add_argument('--shard', type=int, required=True)
    p.add_argument('--shards', type=int, required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--work', default='work')
    p.add_argument('--variant', default='final', help='label stored in each row')
    p.add_argument('--solver-args', default='', help='extra args; switches the solver to final_tuned.py when given')
    p.add_argument('--plan', default='PLAN.json')
    p.add_argument('--profiles', default='', help='comma list: run solver_v2 with each profile on every case, same runner, rotated order')
    p.add_argument('--vinh', default='', help='path to a VinhTg/xep-rap-song-song checkout; used when --solver-args is VINH')
    p.add_argument('--per-stratum', type=int, default=0, help='use only the first K cases (by id) of each stratum')
    a = p.parse_args()
    os.environ.setdefault('PS_NATIVE_EXE', str(RES/'m_warm'/'bin'/'rebuilt_irregular'))
    plan = json.loads((ROOT/a.plan).read_text())
    pool = plan['cases']
    if a.per_stratum:
        pool = [c for s in sorted({c['stratum'] for c in pool}) for c in sorted([c for c in pool if c['stratum'] == s], key=lambda c: c['id'])[:a.per_stratum]]
    cases = [c for i, c in enumerate(pool) if i % a.shards == a.shard]
    solver = ROOT/'final_tuned.py' if a.solver_args and a.solver_args != 'VINH' else SOLVER
    cpus = sorted(psutil.Process().cpu_affinity())
    out = Path(a.out)
    if a.profiles:
        run_profiles(a, plan, cases, sorted(cpus)[:3] if len(cpus) >= 3 else cpus, out)
        return
    for case in cases:
        path = Path(a.data)/f"{case['id']}.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != case['sha256']:
            raise ValueError(f'input drift {case["id"]}')
        target = Path(a.work)/case['id']
        target.mkdir(parents=True, exist_ok=True)
        output = target/'output.json'
        if a.solver_args == 'VINH':
            output.unlink(missing_ok=True)  # Vinh's solver refuses to overwrite
            cmd = [sys.executable, str(Path(a.vinh)/'solve_layout.py'), '--timed', str(path), str(output)]
        else:
            cmd = [sys.executable, str(solver), '--input', str(path), '--output', str(output),
                   '--budget', '120', '--seed', str(plan['seed'])]+a.solver_args.split()
        execution = run_process(cmd, 120, cpus, target/'process.log')
        t = time.perf_counter()
        verdict = check_files(str(path), output)
        judge_seconds = time.perf_counter()-t
        instance = parse_instance(load_json_text(path.read_text()))
        row = dict(case_id=case['id'], stratum=case['stratum'], variant=a.variant, **scored_verdict(instance, verdict, execution),
                   wall_seconds=execution['wall_seconds'], execution_status=execution['status'], judge_seconds=judge_seconds,
                   cpus=cpus, platform=platform.platform(), checker_errors=verdict['errors'][:3])
        with out.open('a', encoding='utf8') as f:
            f.write(json.dumps(row)+'\n')
        print(json.dumps({k: row[k] for k in ('case_id', 'n', 'accepted', 'wall_seconds')}), flush=True)


def run_profiles(a, plan, cases, cpus, out):
    v2 = RES/'m_arch'/'solver_v2.py'
    profiles = a.profiles.split(',')
    for ci, case in enumerate(cases):
        path = Path(a.data)/f"{case['id']}.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != case['sha256']:
            raise ValueError(f'input drift {case["id"]}')
        shift = (a.shard+ci) % len(profiles)
        for prof in profiles[shift:]+profiles[:shift]:
            target = Path(a.work)/case['id']/prof.replace('+', '_').replace(':', '_')
            target.mkdir(parents=True, exist_ok=True)
            output = target/'output.json'
            if prof.startswith('minh:'):
                # third-party reference solver, cloned at run time (not vendored); same CPUs and checker as ours
                minh = os.environ['MINH_DIR']
                os.environ['PYTHONPATH'] = minh
                cmd = [sys.executable, '-m', 'nest.solve_sparrow', str(path), '-o', str(output),
                       '--time', '110', '--threads', prof.split(':')[1]]
            elif prof.startswith('sblocks:'):
                parts = prof.split(':')
                cmd = [sys.executable, str(RES/'m_arch'/'sblocks.py'), '--input', str(path), '--output', str(output),
                       '--budget', '105', '--seed', str(plan['seed']), '--block-share', parts[1]]
                if len(parts) > 2:
                    cmd += ['--max-block-pieces', parts[2]]
                for idx, key in ((3, 'SBLOCK_SHRINK'), (4, 'SBLOCK_SEP')):
                    if len(parts) > idx:
                        os.environ[key] = parts[idx]
                    else:
                        os.environ.pop(key, None)
            elif prof.startswith('blocks:'):
                parts = prof.split(':')
                brot, bsec = parts[1], parts[2]
                cmd = [sys.executable, str(RES/'m_arch'/'blocks.py'), '--input', str(path), '--output', str(output),
                       '--budget', '105', '--seed', str(plan['seed']), '--block-rot', brot, '--block-seconds', bsec]
                if len(parts) > 3:
                    cmd += ['--max-block-pieces', parts[3]]
            else:
                base, _, mode = prof.partition('+')
                budget = '120' if base == 'reference120' else '105'
                cmd = [sys.executable, str(v2), '--input', str(path), '--output', str(output), '--profile', base,
                       '--budget', budget, '--seed', str(plan['seed']), '--threads', '3']+(['--rot-mode', mode] if mode else [])
            execution = run_process(cmd, 120, cpus, target/'process.log')
            verdict = check_files(str(path), output)
            instance = parse_instance(load_json_text(path.read_text()))
            row = dict(case_id=case['id'], variant=prof, **scored_verdict(instance, verdict, execution),
                       wall_seconds=execution['wall_seconds'], execution_status=execution['status'], cpus=cpus,
                       platform=platform.platform(), checker_errors=verdict['errors'][:3])
            mpath = output.with_suffix('.metrics.json')
            if mpath.exists():
                m = json.loads(mpath.read_text())
                row['source'] = (m.get('chosen') or {}).get('source') or m.get('source'); row['blocks'] = m.get('blocks') or m.get('log')
                row['min_gap'] = (m.get('margin') or {}).get('minimum_gap_lower_bound_mm'); row['jitter'] = bool(m.get('jitter')); row['margin_fallback'] = bool(m.get('margin_fallback_used'))
            with out.open('a', encoding='utf8') as f:
                f.write(json.dumps(row)+'\n')
            print(json.dumps({k: row[k] for k in ('case_id', 'variant', 'n', 'accepted', 'wall_seconds')}), flush=True)


if __name__ == '__main__':
    main()
