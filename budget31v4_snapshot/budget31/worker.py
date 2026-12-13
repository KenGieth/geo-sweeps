"""Paired DEV-only step-3.1 pilot, one case and all methods/seeds per runner."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import psutil

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lib/m_check'))
from checker import check_files,parse_instance
from benchmark_fair import run_process,scored_verdict

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--case',type=int,required=True);a=p.parse_args()
    plan=json.loads((ROOT/'budget31/PLAN.json').read_text())
    for name,expected in json.loads((ROOT/'budget31/SOURCES.json').read_text()).items():
        if sha(ROOT/name)!=expected:raise ValueError('Source drift: '+name)
    case=plan['cases'][a.case]
    assert case['split']=='dev'
    inp=ROOT/'budget31_data'/case['file']
    assert sha(inp)==case['input_sha256']
    cpus=sorted(psutil.Process().cpu_affinity())[:3]
    if len(cpus)!=3:raise RuntimeError('Need three CPUs; do not change the protocol')
    os.environ['PS_NATIVE_EXE']=str(ROOT/'lib/m_warm/bin/rebuilt_irregular')
    os.environ['SBLOCK_SHRINK']='0.002'
    methods=['default','control90','budget525']
    rows=[];out=ROOT/'budget31_out';out.mkdir(exist_ok=True)
    for si,seed in enumerate([42,314159]):
        shift=(a.case+si)%3
        for method in methods[shift:]+methods[:shift]:
            folder=out/f'{case["id"]}_{seed}_{method}';folder.mkdir()
            output=folder/'output.json'
            if method=='default':
                cmd=[sys.executable,str(ROOT/'lib/m_arch/solver_v2.py'),'--profile','gap102','--rot-mode','hybrid']
            elif method=='control90':
                cmd=[sys.executable,str(ROOT/'lib/m_arch/sblocks.py'),'--block-share','0.9','--max-block-pieces','96']
            else:cmd=[sys.executable,str(ROOT/'lib/m_arch/sblocks_budget.py')]
            cmd+=['--input',str(inp),'--output',str(output),'--budget','105','--seed',str(seed)]
            execution=run_process(cmd,120,cpus,folder/'process.log')
            verdict=check_files(inp,output)
            score=scored_verdict(parse_instance(json.loads(inp.read_text())),verdict,execution)
            meta=json.loads(output.with_suffix('.metrics.json').read_text()) if output.with_suffix('.metrics.json').exists() else {}
            grows=meta.get('log',{}).get('grow',[])
            row=dict(case_id=case['id'],family=case['family'],source=case['source'],group=case['group'],split='dev',
                method=method,seed=seed,**score,execution=execution,checker_errors=verdict['errors'],
                margin=meta.get('margin'),grow=grows,log=meta.get('log'),input_sha256=case['input_sha256'],
                budget_seconds=120,internal_seconds=105,cpus=cpus,platform=platform.platform(),hostname=platform.node(),
                repository=os.environ.get('GITHUB_REPOSITORY'),run_id=os.environ.get('GITHUB_RUN_ID'),
                plan_sha256=sha(ROOT/'budget31/PLAN.json'),source_manifest_sha256=sha(ROOT/'budget31/SOURCES.json'))
            rows.append(row)
            (folder/'row.json').write_text(json.dumps(row,indent=2))
            print(json.dumps({k:row[k] for k in ['case_id','method','seed','n','accepted']}),flush=True)
    (out/'rows.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    manifest={path.relative_to(out).as_posix():sha(path) for path in out.rglob('*') if path.is_file()}
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2))
    (out/'DONE.json').write_text(json.dumps(dict(rows=len(rows),manifest_sha256=sha(out/'manifest.json'))))

if __name__=='__main__':main()
