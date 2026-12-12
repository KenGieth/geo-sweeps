"""Research-derived native configuration and an incumbent-preserving tail extension."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import time
from native import ROOT,core,judge,run_native,PROFILES


def solve(data,mode,profile,budget=120,seed=42,workers=3,workdir=None):
    if mode not in ('research_search','reference_tail'):raise ValueError('unknown controller')
    if profile not in PROFILES:raise ValueError('unknown native profile')
    start=time.perf_counter();deadline=start+budget
    folder=Path(workdir) if workdir else ROOT/'artifacts'/f'run_{time.time_ns()}'
    folder.mkdir(parents=True,exist_ok=True)
    if mode=='reference_tail':
        best,base=core.solve(data,budget=budget,backend='packingsolver',seed=seed,workers=workers,workdir=folder/'reference')
        verdict=judge(data,best)
        attempts=[dict(a,stage='reference') for a in base['attempts']]
        if not verdict['valid']:
            best,fallback=core.baseline(data);verdict=judge(data,best)
            base.update(baseline_n=fallback['n'],area_upper_bound=fallback['area_upper_bound'])
        initial_n=verdict['n'];calls=2;seed_offset=4;target=verdict['n']+1
    else:
        best,base=core.baseline(data);base['baseline_n']=base['n'];verdict=judge(data,best)
        attempts=[];initial_n=verdict['n'];calls=8;seed_offset=0
        target=max(verdict['n']+1,min(base['area_upper_bound'],math.floor(.82*data['L']*data['W']/core.kit_area(data))))
    for index in range(calls):
        remaining=deadline-time.perf_counter()-8
        if remaining<4 or verdict['n']>=base['area_upper_bound']:break
        cap=24 if mode=='reference_tail' or index<2 else 48
        seconds=max(1,min(cap,math.floor(remaining-2)))
        target=min(base['area_upper_bound'],max(verdict['n']+1,target))
        event=dict(stage='tail' if mode=='reference_tail' else 'research',target_n=target,
                   seed=seed+seed_offset+index,seconds=seconds,profile=profile)
        try:
            payload=run_native(data,target,seconds,event['seed'],folder/f'native_{index}',profile)
            candidate=judge(data,payload['output'])
            event.update({k:v for k,v in payload.items() if k!='output'});event['validation']=candidate
            if candidate['valid'] and candidate['n']>verdict['n']:best,verdict=payload['output'],candidate
            target=target+1 if candidate['valid'] and candidate['n']==target else max(verdict['n']+1,target-1)
        except (subprocess.TimeoutExpired,RuntimeError,OSError,ValueError,KeyError) as exc:
            event['error']=str(exc);target=max(verdict['n']+1,target-1)
        event['incumbent_n']=verdict['n'];attempts.append(event)
    best=json.loads(json.dumps(best,allow_nan=False));verdict=judge(data,best)
    if not verdict['valid']:raise RuntimeError('Final incumbent failed unchanged checker')
    return best,dict(verdict,backend=mode,profile=profile,seed=seed,workers=workers,
                     baseline_n=base['baseline_n'],area_upper_bound=base['area_upper_bound'],
                     reference_incumbent_n=initial_n if mode=='reference_tail' else None,
                     attempts=attempts,budget_seconds=budget,elapsed_seconds=time.perf_counter()-start)


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--mode',choices=['research_search','reference_tail'],required=True)
    p.add_argument('--profile',choices=PROFILES,required=True);p.add_argument('--budget',type=float,default=120)
    p.add_argument('--seed',type=int,default=42);p.add_argument('--workers',type=int,default=3);a=p.parse_args()
    output=Path(a.output);output.parent.mkdir(parents=True,exist_ok=True)
    result,meta=solve(json.loads(Path(a.input).read_text()),a.mode,a.profile,a.budget,a.seed,a.workers,output.parent/'work')
    output.write_text(json.dumps(result,allow_nan=False,separators=(',',':')),encoding='utf8')
    output.with_suffix('.metrics.json').write_text(json.dumps(meta,allow_nan=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in meta.items() if k!='attempts'}))

if __name__=='__main__':main()
