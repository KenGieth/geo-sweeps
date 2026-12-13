"""Round2 own controller: abort unsuccessful cold blocks early, paid PS fallback.

No competitor code is read or incorporated. Baseline modules stay unchanged.
Temporary hooks are process-local and always restored.
"""
import argparse,json,time
from pathlib import Path
import e2e_solver as base
from e2e_proxy_block import certify
b=base.b


class ColdAbort(RuntimeError):pass


def solve(data,budget=120,seed=42,workdir=None,cut=55,gap=None,periodic=False):
    if cut not in (55,65):raise ValueError('Only preregistered cutoffs55/65 allowed')
    start=time.perf_counter();deadline=start+min(105.,budget-1)
    cutoff=start+min(float(cut),min(105.,budget-1)-39.)
    old_make,old_run,old_solve=b.make_block,b.run_minimise,b.solve
    events=[];found=[False];aborted=[None]
    def abort(reason):
        aborted[0]=time.perf_counter()-start
        raise ColdAbort(reason)
    def run(doc,folder,seconds,block_seed,workers=3):
        if not found[0]:
            remaining=cutoff-time.perf_counter()
            if remaining<4.5:abort('No certified block at cold cutoff')
            # Legacy native wait permits+2s; keep that grace inside the cutoff.
            seconds=min(seconds,remaining-2.5)
        return old_run(doc,folder,seconds,block_seed,workers)
    def make(instance,k,seconds,block_seed,folder):
        if not found[0] and cutoff-time.perf_counter()<4.5:abort('Cold cutoff before next block')
        value=old_make(instance,k,seconds,block_seed,folder)
        kept=None
        if value:
            raw=b.st.warm_doc(instance,value['items'],k)
            kept=certify(instance,raw,k)
            if kept and kept['length']>instance['L']+1e-6:kept=None
        event=dict(k=k,seed=block_seed,certified=bool(kept),elapsed=time.perf_counter()-start)
        events.append(event)
        if kept:found[0]=True
        elif not found[0] and cutoff-time.perf_counter()<4.5:abort('Cold slice expired without certified block')
        return value if kept else None
    def guarded_engine(*args,**kwargs):
        result=old_solve(*args,**kwargs)
        if not found[0]:abort('Cold branch ended without a certified block')
        return result
    try:
        b.make_block=make;b.run_minimise=run;b.solve=guarded_engine
        output,meta=base.solve(data,budget,seed,workdir,engine='control90')
    finally:b.make_block=old_make;b.run_minimise=old_run;b.solve=old_solve
    fallback=meta.get('fallback_meta') or {}
    requested=fallback.get('requested_budget_seconds',0.)
    meta.update(block_abort_s=aborted[0],fallback_seconds=requested,
        fallback_used=meta.get('source')=='timed_original_default',cold_cut_s=cut,
        certified_block_before_cutoff=found[0],block_events=events,
        fallback_reserve_met=aborted[0] is None or requested>=35,
        construction_gap_requested=gap,periodic_enabled=periodic)
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--cut',type=int,choices=[55,65],default=55)
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    result,meta=solve(data,a.budget,a.seed,out.parent/'work',a.cut)
    meta.update(b.judge(data,result),margin=b.safety.margin_audit(data,result))
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
