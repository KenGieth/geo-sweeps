"""Own construction-gap experiment; immutable checker and paid default fallback.

Only the cold engine uses the experimental clearance. The fallback stays at
the original gap102 profile. Arc detection is deliberately conservative:
explicit circles or polygons with at least12 vertices use1.010 for every arm.
No external competitor source or constants table has been incorporated.
"""
import argparse,json
from pathlib import Path
import e2e_solver as base
import round2_solver as r1
b=base.b


def circular(data):
    return any('radius' in p or len(p.get('vertices',[]))>=12 for p in data['pieces'])


def true_minimum_gap(data,output):
    radius=1.05
    for _ in range(20):
        audit=b.safety.margin_audit(data,output,search_radius=radius)
        if not audit['checker_valid']:return None
        value=audit.get('nearby_minimum_observed_mm')
        if value is not None:
            # All pairs closer than this incumbent lie in these expanded boxes.
            return b.safety.margin_audit(data,output,search_radius=max(radius,value+1e-8)).get('nearby_minimum_observed_mm')
        if audit.get('scope')=='No pair exists':return None
        radius*=2
    raise RuntimeError('Could not certify the global minimum gap')


def solve(data,budget=120,seed=42,workdir=None,gap=None,cut=None):
    if gap not in (None,1.02,1.01,1.006):raise ValueError('Unregistered construction gap')
    effective=1.01 if gap is not None and circular(data) else gap
    old_engine,old_checked,old_default,old_jitter=b.solve,base.checked,base.default.solve,b.safety.micro_jitter
    trace=dict(jitter_calls=0,jitter_repair_count=0,margin_fallback_count=0)
    pending=[False]
    def engine(*args,**kwargs):
        previous=b.SEP,b.sw.SEP,b.core.GAP,b.core.SAFE_GAP
        try:
            if effective is not None:b.SEP=b.sw.SEP=b.core.GAP=b.core.SAFE_GAP=effective
            return old_engine(*args,**kwargs)
        finally:b.SEP,b.sw.SEP,b.core.GAP,b.core.SAFE_GAP=previous
    def checked(instance,output):
        answer=old_checked(instance,output)
        if not answer and b.judge(instance,output)['valid'] and output.get('placements'):
            pending[0]=not b.safety.margin_audit(instance,output)['margin_ok']
        return answer
    def fallback(*args,**kwargs):
        if pending[0]:trace['margin_fallback_count']+=1
        pending[0]=False
        return old_default(*args,**kwargs)
    def jitter(instance,output,*args,**kwargs):
        before=b.safety.margin_audit(instance,output)
        result,meta=old_jitter(instance,output,*args,**kwargs)
        trace['jitter_calls']+=1
        if not before['margin_ok'] and b.safety.margin_audit(instance,result)['margin_ok']:trace['jitter_repair_count']+=1
        return result,meta
    try:
        b.solve=engine;base.checked=checked;base.default.solve=fallback;b.safety.micro_jitter=jitter
        if cut is None:output,meta=base.solve(data,budget,seed,workdir,engine='control90')
        else:output,meta=r1.solve(data,budget,seed,workdir,cut=cut)
    finally:b.solve=old_engine;base.checked=old_checked;base.default.solve=old_default;b.safety.micro_jitter=old_jitter
    meta.update(trace,construction_gap_requested=gap,construction_gap_effective=effective,
                arc_rule_triggered=circular(data),jitter_repaired=trace['jitter_repair_count']>0,
                true_minimum_gap_mm=true_minimum_gap(data,output),
                gap_scope='cold engine only; paid original gap102 default unchanged')
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--gap',type=float,choices=[1.02,1.01,1.006]);p.add_argument('--cut',type=int,choices=[55,65])
    a=p.parse_args();dest=Path(a.output);dest.parent.mkdir(parents=True,exist_ok=True)
    data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    output,meta=solve(data,a.budget,a.seed,dest.parent/'work',a.gap,a.cut)
    meta.update(b.judge(data,output),margin=b.safety.margin_audit(data,output))
    dest.write_text(json.dumps(output,allow_nan=False),encoding='utf8')
    dest.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
