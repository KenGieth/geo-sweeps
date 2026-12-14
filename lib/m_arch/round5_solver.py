"""Research-only Round5: unchanged control90, then fixed-layout whole-kit insert.

The production default is never edited. Internal work ends at108s; the existing
checker/margin gate and atomic incumbent remain valid during native work.
"""
import argparse,json,math,subprocess,sys,time,os
from pathlib import Path
import e2e_solver as base
import round3_solver as ctl
import round5_holes as holes
b=base.b;atomic=ctl.atomic


def engine(data,budget,seed,folder,components):
    if 'dense' in components:
        from round5_dense import solve as dense
        return dense(data,budget,seed,folder)
    return base.solve(data,120 if budget==105 else budget,seed,folder)


def solve(data,budget,seed,folder,output,components):
    assert components in [[],['holes'],['dense'],['holes','dense']]
    assert math.isfinite(budget) and 8<=budget<=120
    start=time.perf_counter();limit=min(108.,budget-2.);deadline=start+limit
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    incumbent=base.minimum(data);incumbent,_=b.safety.micro_jitter(data,incumbent,seed,deadline=start+min(1,limit))
    if not base.checked(data,incumbent):incumbent=dict(placements=[])
    atomic(output,incumbent);inp=folder/'input.json';atomic(inp,data)
    best=folder/'engine_checkpoint.json';metric=folder/'engine_metric.json'
    command=[sys.executable,str(Path(__file__).resolve()),'--input',str(inp),'--output',str(best),
        '--budget',str(min(105.,limit-1)),'--seed',str(seed),'--components',json.dumps(components),'--engine-worker']
    with (folder/'engine.log').open('w',encoding='utf8') as stream:
        process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=os.name=='posix')
        execution=ctl.supervise(process,min(deadline-1,start+107.))
    if best.exists():
        try:
            candidate=json.loads(best.read_text())
            if base.checked(data,candidate) and b.judge(data,candidate)['n']>=b.judge(data,incumbent)['n']:incumbent=candidate
        except (ValueError,OSError):pass
    atomic(output,incumbent)
    meta=dict(components=components,engine_execution=execution,engine_metric=ctl.read(metric,{}),
        engine_returned_n=b.judge(data,incumbent)['n'],atomic_before_post=True,default_changed=False)
    if 'holes' in components and time.perf_counter()<deadline-1:
        try:incumbent,meta['holes']=holes.fill(data,incumbent,deadline-.2,seed,folder/'holes',output)
        except Exception as error:meta['holes_error']=str(error)
    final=json.loads(Path(output).read_text())
    if base.checked(data,final) and b.judge(data,final)['n']>=b.judge(data,incumbent)['n']:incumbent=final
    if not base.checked(data,incumbent):raise RuntimeError('Lost checked atomic incumbent')
    atomic(output,incumbent);meta.update(elapsed=time.perf_counter()-start,**b.judge(data,incumbent),margin=b.safety.margin_audit(data,incumbent))
    return incumbent,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--components',type=json.loads,default=['holes']);p.add_argument('--engine-worker',action='store_true');a=p.parse_args()
    data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'));output=Path(a.output);output.parent.mkdir(parents=True,exist_ok=True)
    if a.engine_worker:
        candidate,metric=engine(data,a.budget,a.seed,output.parent/'engine_work',a.components)
        if base.checked(data,candidate):atomic(output,candidate)
        atomic(output.parent/'engine_metric.json',metric);return
    candidate,meta=solve(data,a.budget,a.seed,output.parent/'work',output,a.components)
    atomic(output.with_suffix('.metrics.json'),meta)


if __name__=='__main__':main()
