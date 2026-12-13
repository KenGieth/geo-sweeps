"""Continuous release baselines and matched cold/warm local-search controllers."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'m_native'))
import native

EXE=Path(os.environ.get('PS_WARM_EXE',str(ROOT/('bin/warm_runner.exe' if os.name=='nt' else 'bin/warm_runner'))))
if 'PS_NATIVE_EXE' in os.environ:native.EXE=Path(os.environ['PS_NATIVE_EXE'])
MODES=('current','continuous_prior','continuous_upper','ladder_cold','ladder_warm')

def encode(data,output):
    """Recover rigid transforms from already checked original polygon vertices."""
    if not native.judge(data,output)['valid']:raise ValueError('invalid initial solution')
    if not output['placements']:return {'bins':[]}
    by_id={p['id']:(i,p) for i,p in enumerate(data['pieces'])};items=[]
    for q in output['placements']:
        idx,p=by_id[q['piece_id']]
        if 'radius' in p:angle=0.;translation=q['center']
        else:
            a=np.asarray(p['vertices'],dtype=float);b=np.asarray(q['vertices'],dtype=float)
            edges=np.roll(a,-1,axis=0)-a;k=int(np.argmax((edges*edges).sum(axis=1)))
            u=edges[k];v=b[(k+1)%len(b)]-b[k]
            angle=math.degrees(math.atan2(v[1],v[0])-math.atan2(u[1],u[0]))%360
            translation=(b[0]-native.core.transform(a[:1],angle,[0,0])[0]).tolist()
            if not np.allclose(native.core.transform(a,angle,translation),b,rtol=0,atol=1e-7):
                raise ValueError('invalid rigid transform')
        items.append(dict(id=idx,x=float(translation[0]),y=float(translation[1]),angle=angle,mirror=False))
    return {'bins':[dict(id=0,copies=1,items=items)]}

def invoke(data,n,seconds,seed,folder,engine,initial=None):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
    objective='open-dimension-x' if engine=='release' else 'feasibility'
    instance=folder/'instance.json';certificate=folder/'certificate.json'
    instance.write_text(json.dumps(native.build_instance(data,n,objective)),encoding='utf8')
    if engine=='release':
        command=[str(native.EXE),'--input',str(instance),'--certificate',str(certificate),
                 '--time-limit',str(seconds),'--seed',str(seed),'--verbosity-level','0']
    else:
        command=[str(EXE),str(instance),str(certificate),str(seconds),str(seed),
                 str(initial) if initial else '-',str(folder/'native_stats.json')]
    (folder/'command.json').write_text(json.dumps(command,indent=2),encoding='utf8')
    start=time.perf_counter();timed_out=False
    try:
        process=subprocess.run(command,capture_output=True,text=True,timeout=seconds+2)
        log=process.stdout+process.stderr
        if process.returncode:
            (folder/'solver.log').write_text(log,encoding='utf8')
            raise RuntimeError(f'Native exit {process.returncode}: {log[-400:]}')
    except subprocess.TimeoutExpired as exc:
        timed_out=True
        log=''.join(v.decode(errors='replace') if isinstance(v,bytes) else v or '' for v in (exc.stdout,exc.stderr))
    (folder/'solver.log').write_text(log,encoding='utf8')
    cert=json.loads(certificate.read_text()) if certificate.exists() else None
    diagnostics=None
    for line in reversed(log.splitlines()):
        try:diagnostics=json.loads(line);break
        except ValueError:pass
    return dict(output=native.decode(data,cert),native_timeout=timed_out,
                worker_seconds=time.perf_counter()-start,diagnostics=diagnostics)

def solve(data,mode,budget=120,seed=42,workdir=None):
    if mode not in MODES:raise ValueError('unknown mode')
    if mode=='current':
        import solver as current
        return current.solve(data,'research_search','local_feasible',budget,seed,3,workdir)
    start=time.perf_counter();deadline=start+budget
    folder=Path(workdir) if workdir else ROOT/'artifacts'/f'run_{time.time_ns()}'
    folder.mkdir(parents=True,exist_ok=True)
    best,base=native.core.baseline(data);verdict=native.judge(data,best);initial_n=verdict['n'];attempts=[]
    target=max(verdict['n']+1,min(base['area_upper_bound'],math.floor(.82*data['L']*data['W']/native.core.kit_area(data))))
    if mode=='continuous_upper':target=base['area_upper_bound']
    for index in range(1 if mode.startswith('continuous_') else 8):
        remaining=deadline-time.perf_counter()-8
        if remaining<4 or verdict['n']>=base['area_upper_bound']:break
        seconds=max(1,min(math.floor(remaining-2),10000 if mode.startswith('continuous_') else (24 if index<2 else 48)))
        target=min(base['area_upper_bound'],max(verdict['n']+1,target))
        event=dict(target_n=target,seconds=seconds,seed=seed+index,initial_n=None)
        initial=None
        if mode=='ladder_warm':
            initial=folder/f'initial_{index}.json';initial.write_text(json.dumps(encode(data,best),allow_nan=False),encoding='utf8')
            event['initial_n']=verdict['n']
        try:
            payload=invoke(data,target,seconds,seed+index,folder/f'native_{index}',
                           'release' if mode.startswith('continuous_') else 'local',initial)
            candidate=native.judge(data,payload['output'])
            event.update({k:v for k,v in payload.items() if k!='output'});event['validation']=candidate
            if candidate['valid'] and candidate['n']>verdict['n']:best,verdict=payload['output'],candidate
            target=target+1 if candidate['valid'] and candidate['n']==target else max(verdict['n']+1,target-1)
        except (subprocess.TimeoutExpired,RuntimeError,OSError,ValueError,KeyError) as exc:
            event['error']=str(exc);target=max(verdict['n']+1,target-1)
        event['incumbent_n']=verdict['n'];attempts.append(event)
    best=json.loads(json.dumps(best,allow_nan=False));verdict=native.judge(data,best)
    if not verdict['valid']:raise RuntimeError('Final incumbent failed unchanged checker')
    return best,dict(verdict,mode=mode,seed=seed,baseline_n=initial_n,area_upper_bound=base['area_upper_bound'],
                     budget_seconds=budget,elapsed_seconds=time.perf_counter()-start,attempts=attempts)

def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--mode',choices=MODES,required=True);p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    result,metrics=solve(json.loads(Path(a.input).read_text()),a.mode,a.budget,a.seed,out.parent/'work')
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(metrics,indent=2,allow_nan=False),encoding='utf8')
    print(json.dumps({k:v for k,v in metrics.items() if k!='attempts'}))

if __name__=='__main__':main()
