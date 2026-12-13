"""Serial original block schedule with one confirmed parameter setting.

The CLI is isolated per process. Temporary adapter hooks are restored in finally.
Fallback runs only when needed, and is charged to the remaining global budget.
"""
import argparse,json,math
from pathlib import Path
import time
import sblocks as b
import stable_blocks as stable
import budget31_fixes as fixes
import solver_v2 as default
ROOT=Path(__file__).resolve().parents[2]


def solve(data,budget=105,seed=42,workdir=None):
    if not math.isfinite(budget) or not 60<=budget<=105:raise ValueError('Internal budget must be in [60,105]')
    start=time.perf_counter();folder=Path(workdir or 'work');folder.mkdir(parents=True,exist_ok=True)
    attempts=[];error=None;meta={}
    previous_make,previous_run=b.make_block,b.sw.run_cli
    def make(data,k,seconds,block_seed,path):
        return stable.make_block(data,k,seconds,block_seed,path,attempts=attempts,workers=3,
            executable=ROOT/'e2e26/tuned-native/sparrow_tuned_plain',
            cli_options=['--tune-file',str(ROOT/'e2e26/tune_configs/selected.json')])
    try:
        b.make_block=make;b.sw.run_cli=fixes.run_cli
        output,meta=b.solve(data,budget,seed,folder/'engine',block_share=.9,max_pieces=96)
    except Exception as exc:output={'placements':[]};error=str(exc)
    finally:b.make_block=previous_make;b.sw.run_cli=previous_run
    verdict=b.judge(data,output);audit=b.safety.margin_audit(data,output)
    if error or not verdict['valid'] or not audit['margin_ok'] or verdict['n']==0:
        remaining=budget-(time.perf_counter()-start)-1
        if remaining>=3:
            try:
                output,_=default.solve(data,profile='gap102',budget=min(105,remaining),seed=seed,
                    workdir=folder/'fallback',threads=3,rot_mode='hybrid')
                verdict=b.judge(data,output);audit=b.safety.margin_audit(data,output)
                meta['source']='timed_default'
            except Exception as exc:
                error=(error or '')+';fallback:'+str(exc);output={'placements':[]};meta['source']='safe_empty'
        else:output={'placements':[]};meta['source']='safe_empty'
    if not b.judge(data,output)['valid'] or not b.safety.margin_audit(data,output)['margin_ok']:
        output={'placements':[]};meta['source']='safe_empty'
    output,jitter=b.safety.micro_jitter(data,output,seed,deadline=start+budget-1)
    verdict=b.judge(data,output)
    if not verdict['valid'] or not b.safety.margin_audit(data,output)['margin_ok']:
        output={'placements':[]};verdict=b.judge(data,output);meta['source']='safe_empty'
    meta.update(verdict,margin=b.safety.margin_audit(data,output),elapsed=time.perf_counter()-start,jitter=jitter,error=error)
    meta.setdefault('log',{})['block_attempts']=attempts
    meta['log']['parameter_setting']='confirmed23parameterCLI;6changes;grow35/adaptive/SIMD/parallel OFF'
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=105);p.add_argument('--seed',type=int,default=42)
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    result,meta=solve(json.loads(Path(a.input).read_text(encoding='utf-8-sig')),a.budget,a.seed,out.parent/'work')
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
