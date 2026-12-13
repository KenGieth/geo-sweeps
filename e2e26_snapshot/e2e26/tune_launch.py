"""Hard120s envelope, including explicit failed rows if the worker dies."""
import argparse,json,os,platform,sys
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_check')]
from benchmark_fair import run_process
from analyze import sha
from block_metrics import observe_blocks
from tune_spec import specification


def main():
    p=argparse.ArgumentParser();p.add_argument('--case',type=int,required=True);p.add_argument('--variant',type=int,required=True)
    p.add_argument('--mode',choices=['search','confirmation'],required=True);a=p.parse_args()
    cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
    execution=run_process([sys.executable,str(ROOT/'e2e26/tune_worker.py'),'--case',str(a.case),
        '--variant',str(a.variant),'--mode',a.mode],120,cpus,ROOT/'tune_pair.log')
    output=ROOT/'tune_out';output.mkdir(exist_ok=True)
    (output/'pair.log').write_bytes((ROOT/'tune_pair.log').read_bytes())
    (output/'OUTER_EXECUTION.json').write_text(json.dumps(execution,indent=2))
    if execution['status']!='OK':
        protocol=ROOT/'e2e26'/('TUNE_SEARCH.json' if a.mode=='search' else 'TUNE_CONFIRM.json')
        plan=json.loads(protocol.read_text());case=plan['cases'][a.case];data=json.loads((ROOT/'e2e26_data'/case['file']).read_text())
        rows=[]
        for method in ['baseline','trial']:
            spec=specification(plan,a.case,a.variant,method);folder=output/method
            metric=folder/'output.metrics.json';meta=json.loads(metric.read_text()) if metric.exists() else {}
            previous=folder/'row.json';row=json.loads(previous.read_text()) if previous.exists() else dict(
                case_id=case['id'],family=case['family'],source=case['source'],group=case['group'],split='dev',method=method,
                variant=a.variant,mode=a.mode,**spec,execution=dict(status='NO_RESULT',returncode=None,wall_seconds=0,budget_seconds=50),
                native_seconds=40,method_timeout=50,pair_timeout=120,cpus=cpus,hostname=platform.node(),
                repository=os.environ['GITHUB_REPOSITORY'],run_id=os.environ['GITHUB_RUN_ID'],input_sha256=case['input_sha256'],
                plan_sha256=sha(protocol),source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))
            row.update(accepted=False,mm_per_kit=None,outer_failed=True,observations=observe_blocks(data,folder,meta,spec['seed']))
            rows.append(row)
        (output/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    manifest={p.relative_to(output).as_posix():sha(p) for p in output.rglob('*') if p.is_file() and p.relative_to(output).as_posix() not in ['manifest.json','DONE.json']}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2))
    (output/'DONE.json').write_text(json.dumps(dict(rows=2,manifest_sha256=sha(output/'manifest.json'))))
    print(json.dumps(dict(status=execution['status'],wall_seconds=execution['wall_seconds'])))


if __name__=='__main__':main()
