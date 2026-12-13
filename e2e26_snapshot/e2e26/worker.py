"""Three frozen methods paired within every case/seed on one three-CPU runner."""
import argparse
import json
import os
from pathlib import Path
import platform
import sys
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lib/m_check'))
from checker import check_files,parse_instance
from benchmark_fair import run_process,scored_verdict
import hashlib
from block_metrics import observe_blocks

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    p=argparse.ArgumentParser();p.add_argument('--case',type=int,required=True);p.add_argument('--seed-index',type=int,required=True)
    p.add_argument('--cohort',choices=['dev','val'],default='dev')
    a=p.parse_args();protocol=ROOT/'e2e26'
    plan_path=protocol/('PLAN_VAL.json' if a.cohort=='val' else 'PLAN.json')
    plan=json.loads(plan_path.read_text())
    for name,expected in json.loads((protocol/'SOURCES.json').read_text()).items():
        if sha(ROOT/name)!=expected:raise ValueError('Source drift: '+name)
    case=plan['cases'][a.case];seed=plan['seeds'][a.seed_index]
    assert os.environ.get('GITHUB_REPOSITORY')==plan['repositories'][a.case%3]
    assert case['split']==a.cohort
    inp=ROOT/plan.get('data_dir','e2e26_data')/case['file'];assert sha(inp)==case['input_sha256']
    cpus=sorted(psutil.Process().cpu_affinity())[:3]
    if len(cpus)!=3:raise RuntimeError('Three CPUs required')
    os.environ.update(PS_NATIVE_EXE=str(ROOT/'lib/m_warm/bin/rebuilt_irregular'),
        SBLOCK_SHRINK='0.002',SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),
        SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
    methods=plan['methods'];shift=(a.case+a.seed_index)%len(methods)
    rows=[];out=ROOT/'budget31_out';out.mkdir()
    for method in methods[shift:]+methods[:shift]:
        folder=out/f'{case["id"]}_{seed}_{method}';folder.mkdir();output=folder/'output.json'
        if method=='control90':
            cmd=[sys.executable,str(ROOT/'lib/m_arch/sblocks.py'),'--block-share','0.9','--max-block-pieces','96']
        else:
            script={'grow35':'e2e_grow35.py','simd3':'e2e_simd_pipeline.py','tuned_serial':'e2e_tuned_pipeline.py','mrr_only':'e2e_geometry_pipeline.py','paired':'e2e_geometry_pipeline.py','windows':'e2e_lns_pipeline.py'}[method]
            cmd=[sys.executable,str(ROOT/'lib/m_arch'/script)]
            if method in ['mrr_only','paired']:cmd+=['--mode','mrr' if method=='mrr_only' else 'pairs']
        cmd+=['--input',str(inp),'--output',str(output),'--budget','105','--seed',str(seed)]
        execution=run_process(cmd,120,cpus,folder/'process.log')
        verdict=check_files(inp,output)
        score=scored_verdict(parse_instance(json.loads(inp.read_text())),verdict,execution)
        metric=output.with_suffix('.metrics.json');meta=json.loads(metric.read_text()) if metric.exists() else {}
        row=dict(case_id=case['id'],family=case['family'],source=case['source'],group=case['group'],split=case['split'],
            method=method,seed=seed,**score,execution=execution,checker_errors=verdict['errors'],
            margin=meta.get('margin'),grow=meta.get('log',{}).get('grow',[]),log=meta.get('log'),
            block_observations=observe_blocks(json.loads(inp.read_text()),folder,meta,seed),
            solver_source=meta.get('source'),grow_seconds=meta.get('grow_seconds',0),excess_mm_before=meta.get('excess_mm_before'),excess_mm_after=meta.get('excess_mm_after'),n_plus_1_success=meta.get('n_plus_1_success',False),solver_error=meta.get('error'),
            input_sha256=case['input_sha256'],budget_seconds=120,internal_seconds=105,cpus=cpus,
            platform=platform.platform(),hostname=platform.node(),repository=os.environ.get('GITHUB_REPOSITORY'),
            run_id=os.environ.get('GITHUB_RUN_ID'),plan_sha256=sha(plan_path),source_manifest_sha256=sha(protocol/'SOURCES.json'))
        rows.append(row);(folder/'row.json').write_text(json.dumps(row,indent=2))
        print(json.dumps({k:row[k] for k in ['case_id','method','seed','n','accepted','solver_error']}),flush=True)
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    manifest={path.relative_to(out).as_posix():sha(path) for path in out.rglob('*') if path.is_file()}
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2))
    (out/'DONE.json').write_text(json.dumps(dict(rows=len(rows),manifest_sha256=sha(out/'manifest.json'))))

if __name__=='__main__':main()
