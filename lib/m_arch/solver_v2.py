"""Architecture phase0 only: frozen final solver plus measured gap-safety wrapper.

Block construction/composition/compression remain disabled until step0 gates pass.
"""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parent
SPARROW=ROOT.parent/'m_rot'
WARM=ROOT.parent/'m_warm'
if os.name!='nt':
    os.environ.setdefault('PS_NATIVE_EXE',str(WARM/'bin/rebuilt_irregular'))
    os.environ.setdefault('PS_WARM_EXE',str(WARM/'bin/warm_runner'))
_import_path = list(sys.path)
try:
    sys.path.insert(0,str(SPARROW))
    import final_solver as legacy
    # warm.solve('current') imports this lazily; load it while its original
    # dependency path is present, before restoring the caller's module search.
    import solver as _current_controller
finally:
    sys.path[:] = _import_path
warm=legacy.warm
import safety

PROFILES={
    'reference120':{'gap':1.,'budget':120.,'reserve':0.,'jitter':False},
    'reference105':{'gap':1.,'budget':105.,'reserve':5.,'jitter':False},
    'gap1005':{'gap':1.005,'budget':105.,'reserve':5.,'jitter':True},
    'gap101':{'gap':1.01,'budget':105.,'reserve':5.,'jitter':True},
    'gap102':{'gap':1.02,'budget':105.,'reserve':5.,'jitter':True},
}

def solve(data,profile='reference105',budget=None,seed=42,workdir=None,threads=3,rot_step=180,rot_mode='step'):
    if profile not in PROFILES:raise ValueError('Unknown phase0 profile')
    config=PROFILES[profile];budget=config['budget'] if budget is None else float(budget)
    if not math.isfinite(budget) or not config['reserve']<budget<=120:raise ValueError('Invalid bounded solver budget')
    if type(threads) is not int or threads<1:raise ValueError('Positive thread count required')
    start=time.perf_counter();folder=Path(workdir) if workdir else ROOT/'artifacts'/f'run_{time.time_ns()}'
    folder.mkdir(parents=True,exist_ok=True);old_build=warm.native.build_instance
    step=rot_step;sets=None
    if rot_mode in ('hybrid','mrr180','mix'):
        sets=legacy.ps_rot.angle_sets(data,rot_mode)
        if legacy.ps_rot.sets_fit(data,sets):step=rot_mode
        else:sets=None;step=90
    if sets is None and step:
        for candidate in (step,90,0):
            if not candidate or legacy.fits_with_step(data,candidate):step=candidate;break
    try:
        if sets is not None:legacy.ps_rot.patch_sets(sets)
        elif step:legacy.ps_rot.patch(step)
        with safety.construction_gap(config['gap'],warm.native,warm.native.core) as trace:
            output,metrics=warm.solve(data,'current',budget-config['reserve'],seed,folder)
    finally:warm.native.build_instance=old_build
    metadata=dict(metrics,architecture_stage='G_ONLY',default_promoted=False,profile=profile,
        construction_gap_mm=config['gap'],input_angle_step=step,requested_budget_seconds=budget,
        engine_budget_seconds=budget-config['reserve'],requested_threads=threads,
        native_spacing_trace=trace['build_gaps'])
    if profile!='reference120':
        audit=safety.margin_audit(data,output)
        if config['gap']>1 and not audit['margin_ok']:
            fallback=trace['baseline_output']
            if fallback is None or not safety.margin_audit(data,fallback)['margin_ok']:
                raise RuntimeError('No checked margin-safe fallback')
            output=fallback;metadata['margin_fallback_used']=True
        (folder/'pre_jitter.json').write_text(json.dumps(output,allow_nan=False),encoding='utf8')
        if config['jitter']:
            output,jitter=safety.micro_jitter(data,output,seed,deadline=start+budget-.2)
            metadata['jitter']=jitter
        metadata['margin']=safety.margin_audit(data,output)
        verdict=warm.native.judge(data,output)
        if not verdict['valid']:raise RuntimeError('Final output failed unchanged checker')
        metadata.update(verdict)
    metadata['wrapper_elapsed_seconds']=time.perf_counter()-start
    return output,metadata

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--profile',choices=PROFILES,default='reference105')
    parser.add_argument('--budget',type=float);parser.add_argument('--seed',type=int,default=42)
    parser.add_argument('--threads',type=int,default=3);parser.add_argument('--rot-step',type=int,choices=[0,90,180],default=180);parser.add_argument('--rot-mode',choices=['step','hybrid','mrr180','mix'],default='step')
    args=parser.parse_args();dest=Path(args.output);dest.parent.mkdir(parents=True,exist_ok=True)
    output,metrics=solve(json.loads(Path(args.input).read_text(encoding='utf-8-sig')),args.profile,args.budget,args.seed,dest.parent/'work',args.threads,args.rot_step,args.rot_mode)
    dest.write_text(json.dumps(output,allow_nan=False),encoding='utf8')
    dest.with_suffix('.metrics.json').write_text(json.dumps(metrics,indent=2,allow_nan=False),encoding='utf8')
    print(json.dumps({key:value for key,value in metrics.items() if key not in ['attempts','native_spacing_trace']}),flush=True)

if __name__=='__main__':main()
