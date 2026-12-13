"""Native qualification only on the designated primary preflight."""
import argparse,hashlib,json,os
from pathlib import Path
import sys
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lib/m_check'))
from benchmark_fair import run_process
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
p=argparse.ArgumentParser();p.add_argument('--solver',choices=['yes','no'],default='no');a=p.parse_args()
plan=json.loads((ROOT/'budget31v4/PLAN.json').read_text())
for name,digest in json.loads((ROOT/'budget31v4/SOURCES.json').read_text()).items():assert sha(ROOT/name)==digest,name
for c in plan['cases']:assert sha(ROOT/'budget31_data'/c['file'])==c['input_sha256']
cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
out=ROOT/'preflight';out.mkdir()
receipt=dict(repository=os.environ.get('GITHUB_REPOSITORY'),source_manifest=sha(ROOT/'budget31v4/SOURCES.json'),
    input_hashes_verified=8,cpus=cpus,solver_requested=a.solver)
if a.solver=='yes':
    os.environ.update(PS_NATIVE_EXE=str(ROOT/'lib/m_warm/bin/rebuilt_irregular'),SBLOCK_SHRINK='0.002',
        SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
    cmd=[sys.executable,str(ROOT/'lib/m_arch/sblocks_budget_v4.py'),'--input',str(ROOT/'budget31_data/lt_chenh_kich_thuoc_040.json'),
        '--output',str(out/'output.json'),'--budget','105','--seed','7']
    execution=run_process(cmd,120,cpus,out/'process.log')
    meta=json.loads((out/'output.metrics.json').read_text())
    receipt.update(execution=execution,metrics=meta)
    (out/'receipt.json').write_text(json.dumps(receipt,indent=2))
    assert execution['status']=='OK' and meta['source']!='default_on_error'
    assert meta['valid'] and meta['margin']['margin_ok'] and meta['n']>=19
    adapt=meta['log']['adaptive_k4'];assert adapt.get('runs') and not adapt.get('error'),adapt
    assert any(e.get('kept') for e in adapt['runs'])
    print(json.dumps(dict(n=meta['n'],elapsed=execution['wall_seconds'],adaptive=adapt)),flush=True)
else:(out/'receipt.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(dict(qualified=True,repository=receipt['repository'],solver=a.solver)),flush=True)
