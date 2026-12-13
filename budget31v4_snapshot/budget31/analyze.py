"""Verify immutable evidence, independently rejudge, then paired case bootstrap.

Only data artifacts are decrypted. No executable source is loaded from artifacts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_manifest(folder, expected_rows=6):
    manifest = json.loads((folder/'manifest.json').read_text())
    done = json.loads((folder/'DONE.json').read_text())
    if done['rows'] != expected_rows or done['manifest_sha256'] != sha(folder/'manifest.json'):
        raise ValueError('Incomplete or changed completion receipt')
    actual = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
    if actual != set(manifest) | {'manifest.json', 'DONE.json'}:
        raise ValueError('Manifest inventory mismatch')
    for name, expected in manifest.items():
        if sha(folder/name) != expected:
            raise ValueError('Changed artifact: '+name)


def validate_rows(plan, rows):
    expected = {(c['id'], s, m) for c in plan['cases'] for s in plan['seeds'] for m in plan['methods']}
    actual = [(r['case_id'], r['seed'], r['method']) for r in rows]
    if len(actual) != len(expected) or set(actual) != expected:
        raise ValueError('Incomplete, duplicate or foreign cohort')
    for c in plan['cases']:
        for seed in plan['seeds']:
            peers = [r for r in rows if r['case_id'] == c['id'] and r['seed'] == seed]
            hosts = {(r.get('hostname'), tuple(r.get('cpus', []))) for r in peers}
            if len(hosts) != 1:
                raise ValueError('Unpaired runner or CPUs')


def summarize(plan, rows, candidate='budget525', references=('control90','default')):
    validate_rows(plan, rows)
    result = {'rows': len(rows), 'cases': len(plan['cases']), 'methods': {}, 'comparisons': {}}
    index = {(r['case_id'], r['seed'], r['method']): r for r in rows}
    for method in plan['methods']:
        selected = [r for r in rows if r['method'] == method]
        result['methods'][method] = dict(kits=sum(r['n'] for r in selected), WA=sum(r['WA'] for r in selected),
            accepted=sum(r['accepted'] for r in selected), margin_ok=sum(bool((r.get('margin') or {}).get('margin_ok')) for r in selected),
            max_wall=max(r['execution']['wall_seconds'] for r in selected))
    for reference in references:
        pairs = [(index[c['id'], s, candidate], index[c['id'], s, reference]) for c in plan['cases'] for s in plan['seeds']]
        case_wa = np.array([np.mean([index[c['id'], s, candidate]['WA']-index[c['id'], s, reference]['WA']
                                   for s in plan['seeds']]) for c in plan['cases']])
        rng = np.random.default_rng(20261213)
        bootstrap = rng.choice(case_wa, (10000, len(case_wa)), replace=True).mean(axis=1)
        delta = [a['n']-b['n'] for a, b in pairs]
        info = dict(kit_delta=sum(delta), worst_kit_delta=min(delta),
            paired_seed_WTL=[sum(v>0 for v in delta), sum(v==0 for v in delta), sum(v<0 for v in delta)],
            mean_case_wa_delta=float(case_wa.mean()), wa_delta_ci95=np.quantile(bootstrap, [.025, .975]).tolist(),
            sources={})
        for source in sorted({c['source'] for c in plan['cases']}):
            subset = [(a,b) for a,b in pairs if a['source'] == source]
            info['sources'][source] = dict(kit_delta=sum(a['n']-b['n'] for a,b in subset))
        result['comparisons'][reference] = info
    candidate_name = candidate
    candidate = [r for r in rows if r['method'] == candidate_name]
    observed = lambda r: sum(e.get('seconds', 0) for e in r.get('grow', []))
    result['grow'] = dict(runs=len(candidate), runs_ge25=sum(observed(r)>=25 for r in candidate),
        all_cases_both_seeds_ge25=sum(all(observed(index[c['id'], s, candidate_name])>=25 for s in plan['seeds']) for c in plan['cases']),
        requested_ge25=sum(any(e.get('seconds_requested',0)>=25 for e in r.get('grow',[])) for r in candidate),
        over_limit=sum(any(e.get('skipped')=='excess_over_limit' for e in r.get('grow',[])) for r in candidate),
        early_fit=sum(any(e.get('accepted') and e.get('seconds',0)<25 for e in r.get('grow',[])) for r in candidate),
        grow_errors=sum(any('error' in e for e in r.get('grow',[])) for r in candidate),
        native_timeouts=sum(any(e.get('returncode',e.get('rc'))=='timeout' for e in r.get('grow',[])) for r in candidate),
        hard_kills=sum(any(e.get('hard_killed') for e in r.get('grow',[])) for r in candidate),
        invalid_warm=sum(any(e.get('skipped')=='invalid_warm' for e in r.get('grow',[])) for r in candidate),
        empty_grow=sum(not r.get('grow') for r in candidate))
    result['grow']['all_cases_all_seeds_ge25']=result['grow']['all_cases_both_seeds_ge25']
    result['gates'] = dict(valid_and_margin=all(r['accepted'] and (r.get('margin') or {}).get('margin_ok',False) for r in candidate),
        max_wall_110=max(r['execution']['wall_seconds'] for r in candidate)<=110,
        literal_grow90=result['grow']['all_cases_both_seeds_ge25']/len(plan['cases'])>=.9,
        no_loss_over_one=all(v['worst_kit_delta']>=-1 for v in result['comparisons'].values()),
        dev_pilot_only=True, val_passed=False, default_promoted=False)
    return result


def decrypt(archive, dest):
    dest.mkdir(parents=True, exist_ok=True)
    plain = dest/'data.tar.gz'
    subprocess.run(['openssl','enc','-d','-aes-256-cbc','-pbkdf2','-iter','200000',
        '-in',str(archive),'-out',str(plain),'-pass','env:MVP_ARTIFACT_KEY'],check=True)
    with tarfile.open(plain) as tar:
        tar.extractall(dest, filter='data')
    plain.unlink()


def analyze(artifacts, dest, run_id, protocol='budget31'):
    sys.path[:0] = [str(ROOT/'lib/m_check'), str(ROOT/'lib/m_arch')]
    from checker import check_files, parse_instance
    from benchmark_fair import scored_verdict
    from safety import margin_audit
    protocol_path=ROOT/protocol
    plan = json.loads((protocol_path/'PLAN.json').read_text())
    for name, expected in json.loads((protocol_path/'SOURCES.json').read_text()).items():
        if sha(ROOT/name) != expected:
            raise ValueError('Runtime source drift: '+name)
    inputs = dest/'inputs'
    decrypt(ROOT/plan.get('data_archive','budget31/dev8.tar.enc'), inputs)
    cases = {c['id']: c for c in plan['cases']}
    for c in cases.values():
        if sha(inputs/'budget31_data'/c['file']) != c['input_sha256']:
            raise ValueError('Input hash mismatch')
    archives = list(artifacts.glob(protocol+'-*/evidence.tar.enc'))
    if len(archives) != plan.get('artifact_count',len(cases)):
        raise ValueError('Need all original artifacts')
    rows = []
    for archive in sorted(archives):
        restored = dest/'raw'/archive.parent.name
        decrypt(archive, restored)
        folder = restored/'budget31_out'
        verify_manifest(folder,expected_rows=plan.get('artifact_rows',6))
        for line in (folder/'rows.jsonl').read_text().splitlines():
            row = json.loads(line)
            if row['run_id'] != run_id or row['plan_sha256'] != sha(protocol_path/'PLAN.json') or row['source_manifest_sha256'] != sha(protocol_path/'SOURCES.json'):
                raise ValueError('Provenance mismatch')
            case = cases[row['case_id']]
            inp = inputs/'budget31_data'/case['file']
            out = folder/f'{row["case_id"]}_{row["seed"]}_{row["method"]}'/'output.json'
            data = json.loads(inp.read_text())
            verdict = check_files(inp, out)
            score = scored_verdict(parse_instance(data), verdict, row['execution'])
            if any(score[k] != row[k] for k in score):
                raise ValueError('Independent score mismatch')
            audit = margin_audit(data,json.loads(out.read_text())) if out.exists() else {'margin_ok':False}
            if row.get('margin') and audit['margin_ok'] != row['margin']['margin_ok']:
                raise ValueError('Independent margin mismatch')
            row['margin'] = audit
            rows.append(row)
    report = summarize(plan, rows,candidate=plan.get('candidate','budget525'),references=plan.get('references',['control90','default']))
    report.update(run_id=run_id, independently_rejudged=True, bootstrap='case resampling; mean across seeds; 10000 draws; seed 20261213; WA delta negative is better')
    (dest/'summary.json').write_text(json.dumps(report, indent=2))
    (dest/'verified_rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    print(json.dumps({'rejudged':len(rows),'complete':True}))


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--artifacts',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--run-id',required=True);p.add_argument('--protocol',default='budget31')
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    analyze(a.artifacts,a.output,a.run_id,a.protocol)
