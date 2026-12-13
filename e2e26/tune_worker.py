"""Pair native block probes on one runner; this is not final-solver evaluation."""
import argparse,hashlib,json,os,platform,sys
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lib/m_check'))
from benchmark_fair import run_process
from block_metrics import observe_blocks
from tune_spec import specification
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser();p.add_argument('--case',type=int,required=True);p.add_argument('--variant',type=int,required=True)
    p.add_argument('--mode',choices=['search','confirmation'],required=True);a=p.parse_args()
    protocol=ROOT/'e2e26'/('TUNE_SEARCH.json' if a.mode=='search' else 'TUNE_CONFIRM.json')
    plan=json.loads(protocol.read_text());case=plan['cases'][a.case]
    assert plan['mode']==a.mode and case['split']=='dev'
    assert os.environ['GITHUB_REPOSITORY']==plan['repositories'][a.case%3]
    if a.mode=='confirmation':
        assert sha(ROOT/plan['selected_settings'])==plan['selected_settings_sha256']
    for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():
        assert sha(ROOT/name)==digest,'Source drift: '+name
    inp=ROOT/'e2e26_data'/case['file'];assert sha(inp)==case['input_sha256']
    data=json.loads(inp.read_text());cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
    os.environ['SBLOCK_SHRINK']='0.002'
    output=ROOT/'tune_out';output.mkdir();rows=[]
    methods=['baseline','trial'] if (a.case+a.variant)%2==0 else ['trial','baseline']
    for method in methods:
        spec=specification(plan,a.case,a.variant,method);folder=output/method;folder.mkdir();result=folder/'output.json'
        cmd=[sys.executable,str(ROOT/'lib/m_arch/e2e_tune_block.py'),'--input',str(inp),'--output',str(result),
             '--k',str(spec['k']),'--seed',str(spec['seed']),'--binary',str(ROOT/spec['binary']),'--budget','40']
        if spec['settings']:cmd+=['--settings',str(ROOT/spec['settings'])]
        execution=run_process(cmd,50,cpus,folder/'process.log')
        meta_path=result.with_suffix('.metrics.json');meta=json.loads(meta_path.read_text()) if meta_path.exists() else {}
        observations=observe_blocks(data,folder,meta,spec['seed']);block=observations[0] if len(observations)==1 else {}
        accepted=execution['status']=='OK' and all(block.get(k) for k in ['retained','valid','margin_ok'])
        row=dict(case_id=case['id'],family=case['family'],source=case['source'],group=case['group'],split='dev',
            method=method,variant=a.variant,mode=a.mode,**spec,observations=observations,
            accepted=accepted,mm_per_kit=block.get('mm_per_kit') if accepted else None,execution=execution,
            native_seconds=40,method_timeout=50,pair_timeout=120,cpus=cpus,hostname=platform.node(),python_version=sys.version,
            repository=os.environ['GITHUB_REPOSITORY'],run_id=os.environ['GITHUB_RUN_ID'],
            input_sha256=sha(inp),plan_sha256=sha(protocol),source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))
        rows.append(row);(folder/'row.json').write_text(json.dumps(row,indent=2))
        print(json.dumps({k:row[k] for k in ['case_id','method','variant','accepted','mm_per_kit']}),flush=True)
    (output/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    manifest={p.relative_to(output).as_posix():sha(p) for p in output.rglob('*') if p.is_file()}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2))
    (output/'DONE.json').write_text(json.dumps(dict(rows=2,manifest_sha256=sha(output/'manifest.json'))))


if __name__=='__main__':main()
