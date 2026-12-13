"""Verify restored DEV-only inputs and the entire frozen runtime before search."""
import argparse,hashlib,json,os,platform
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
p=argparse.ArgumentParser();p.add_argument('--cohort',choices=['dev','val'],default='dev');a=p.parse_args()
plan=json.loads((ROOT/'e2e26'/('PLAN_VAL.json' if a.cohort=='val' else 'PLAN.json')).read_text())
count=49 if a.cohort=='val' else 40
btc_count=29 if a.cohort=='val' else 28
for name,expected in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():
    assert sha(ROOT/name)==expected,'Runtime drift: '+name
assert len(plan['cases'])==count and len({c['family'] for c in plan['cases']})==count
assert all(c['split']==a.cohort for c in plan['cases'])
assert sum(c['source']=='BTC' for c in plan['cases'])==btc_count
assert not any(c['source']=='BTC' and int(c['id'][4:])%25==0 for c in plan['cases'])
assert plan['seeds']==[42] and len(psutil.Process().cpu_affinity())>=3
assert os.environ['GITHUB_REPOSITORY'] in plan['repositories']
for c in plan['cases']:assert sha(ROOT/plan.get('data_dir','e2e26_data')/c['file'])==c['input_sha256']
assert sha(ROOT/'lib/m_check/checker.py')==plan['checker_sha256']
print(json.dumps(dict(preflight=True,cases=count,cohort=a.cohort,seed=42,checker=plan['checker_sha256'],
                     sources=sha(ROOT/'e2e26/SOURCES.json'),repository=os.environ['GITHUB_REPOSITORY'],
                     avx2='avx2' in Path('/proc/cpuinfo').read_text(),platform=platform.platform())))
