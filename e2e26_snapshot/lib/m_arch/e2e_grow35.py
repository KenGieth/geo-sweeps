"""E2E step1: reserve grow time backwards from the global deadline. Public implementation atop our existing MIT Sparrow adapter.

No competitor code/constants, SIMD or parameter tuning. Timed fallback is charged
to this invocation; a paired baseline output is never imported as a free incumbent.
"""
import argparse
import json
import math
from pathlib import Path
import time
import sblocks as b
import solver_v2 as default
import budget31_fixes as fixes
import stable_blocks as stable

def schedule(budget,share):
    if not math.isfinite(budget) or not 60<=budget<=105:
        raise ValueError('Step 3.1 requires budget in [60,105]')
    if not .50<=share<=.55:raise ValueError('Block share must be in [.50,.55]')
    return dict(block_seconds=budget*share,grow_min_seconds=35,post_seconds=6,
                fallback_seconds=8,slide_seconds=2,grow_overhead_seconds=3)

def _solve(data,budget=105,seed=42,workdir=None,block_share=.525,max_pieces=96,max_excess=.04,_state=None):
    plan=schedule(budget,block_share)
    if not math.isfinite(max_excess) or max_excess<0:raise ValueError('Invalid excess limit')
    start=time.perf_counter();deadline=start+budget-plan['post_seconds']
    folder=Path(workdir or 'work');folder.mkdir(parents=True,exist_ok=True)
    log=dict(schedule=plan,blocks=[],block_attempts=[],grow=[],default_error=None)
    try:
        best,_=default.solve(data,profile='gap102',budget=8,seed=seed,
                             workdir=folder/'fallback',threads=3,rot_mode='hybrid')
    except Exception as error:
        best={'placements':[]};log['default_error']=type(error).__name__+': '+str(error)
    fallback=best
    if _state is not None:_state['fallback']=fallback
    best_n=b.judge(data,best)['n'];source='default_budgeted'
    npk=sum(p['quantity'] for p in data['pieces'])
    ub=math.floor(data['L']*data['W']/b.core.kit_area(data))
    ks=[k for k in range(1,13) if k*npk<=max_pieces and k<=ub][:4] or [1]
    block_start=time.perf_counter()
    block_end=min(block_start+plan['block_seconds'],deadline-plan['grow_min_seconds']-plan['slide_seconds']-plan['grow_overhead_seconds'])
    blocks=[]
    for i,k in enumerate(ks):
        seconds=(block_end-time.perf_counter())/(len(ks)-i)
        if seconds<4:break
        try:
            block=stable.make_block(data,k,seconds,seed+i,folder/f'block_{k}',attempts=log['block_attempts'])
            if block:
                blocks.append(block);log['blocks'].append(dict(k=k,length=block['length']))
        except Exception as error:log['blocks'].append(dict(k=k,error=str(error)))
    log['block_seconds']=time.perf_counter()-block_start
    if blocks:
        seq=b.compose(data,blocks)
        n=sum(block['k'] for block in seq)
        if n:
            items=b.place_blocks(data,seq,min(time.perf_counter()+2,deadline-38))
            out=b.to_output(data,b.st.warm_doc(data,items,n))
            verdict=b.judge(data,out)
            if verdict['valid'] and verdict['n']>best_n and b.safety.margin_audit(data,out)['margin_ok']:
                best,best_n,source=out,verdict['n'],'blocks'
    while blocks and deadline-time.perf_counter()>=plan['grow_min_seconds']+3:
        target=best_n+1
        seq=b.compose_exact(blocks,target)
        if seq is None:
            log['grow'].append(dict(target=target,skipped='no_exact_composition',seconds=0));break
        doc,warm=fixes.prepare_grow(data,seq,target,slide_deadline=min(time.perf_counter()+2,deadline-38))
        width=warm['width']
        event=dict(target=target,start_width=width,excess_before_mm=width-data['L'],warm=warm,
                   seconds_available=deadline-time.perf_counter(),seconds=0)
        if doc is None:
            event['skipped']='invalid_warm';log['grow'].append(event);break
        if width>data['L']*(1+max_excess):
            event['skipped']='excess_over_limit';log['grow'].append(event)
            # Spend the unused grow window on a fresh block search, not idling.
            index,selection=fixes.select_refinement(blocks,seq)
            if index is None:
                log['refine']={'skipped':'no_active_block'};break
            previous=blocks[index]
            seconds=math.floor(deadline-time.perf_counter()-3)
            try:
                refined=stable.make_block(data,previous['k'],seconds,seed+2000,folder/'refine_block',attempts=log['block_attempts'])
                log['refine']=dict(selection=selection,seconds_requested=seconds,before=previous['length'],
                                   after=refined['length'] if refined else None)
                if refined and refined['length']<previous['length']:
                    blocks[index]=refined
                    seq=b.compose(data,blocks);n=sum(block['k'] for block in seq)
                    if n>best_n:
                        items=b.place_blocks(data,seq,0.)
                        out=b.to_output(data,b.st.warm_doc(data,items,n));v=b.judge(data,out)
                        if v['valid'] and b.safety.margin_audit(data,out)['margin_ok']:
                            best,best_n,source=out,v['n'],'refined_blocks'
            except Exception as error:log['refine_error']=str(error)
            break
        seconds=math.floor(deadline-time.perf_counter()-3)
        attempt_start=time.perf_counter()
        try:
            result,info=fixes.run_cli(doc,folder/f'grow_{len(log["grow"])}',seconds,
                                    seed+100+len(log['grow']),float(data['L']),3,b.SHRINK)
            result=b.st.unnest(result)
            event.update(hard_killed=info.get('hard_killed'),stop_signal_sent=info.get('stop_signal_sent'),
                         seconds=info['cli_seconds'],seconds_requested=seconds,returncode=info['returncode'],
                         end_width=result['solution']['strip_width'] if result else None)
            if result:
                event['excess_after_mm']=result['solution']['strip_width']-data['L']
                if result['solution']['strip_width']<=data['L']+1e-6:
                    out=b.to_output(data,result);verdict=b.judge(data,out)
                    if verdict['valid'] and verdict['n']>best_n and b.safety.margin_audit(data,out)['margin_ok']:
                        best,best_n,source=out,verdict['n'],'grow';event['accepted']=True
        except Exception as error:
            event.update(error=str(error),seconds=time.perf_counter()-attempt_start)
        log['grow'].append(event)
        if not event.get('accepted'):break
    audit=b.safety.margin_audit(data,best)
    if audit['margin_ok']:
        best,jitter=b.safety.micro_jitter(data,best,seed,deadline=start+budget-1)
    else:best,jitter=({'placements':[]},{'applied':False,'reason':'No certified incumbent'})
    verdict=b.judge(data,best)
    if not verdict['valid'] or not b.safety.margin_audit(data,best)['margin_ok']:
        best=fallback;verdict=b.judge(data,best);source='default_budgeted'
    grow_seconds=sum(e.get('seconds',0) for e in log['grow'])
    measured=[e for e in log['grow'] if 'excess_before_mm' in e]
    return best,dict(verdict,source=source,log=log,jitter=jitter,
                     grow_seconds=grow_seconds,
                     excess_mm_before=measured[0]['excess_before_mm'] if measured else None,
                     excess_mm_after=measured[-1].get('excess_after_mm') if measured else None,
                     n_plus_1_success=any(e.get('accepted',False) for e in log['grow']),
                     margin=b.safety.margin_audit(data,best),elapsed=time.perf_counter()-start)

def solve(data,budget=105,seed=42,workdir=None,**kwargs):
    schedule(budget,kwargs.get('block_share',.525))
    state={};started=time.perf_counter()
    try:return _solve(data,budget,seed,workdir,_state=state,**kwargs)
    except Exception as error:
        output=state.get('fallback',{'placements':[]})
        verdict=b.judge(data,output);audit=b.safety.margin_audit(data,output)
        if not verdict['valid'] or not audit['margin_ok']:
            output={'placements':[]};verdict=b.judge(data,output);audit=b.safety.margin_audit(data,output)
        return output,dict(verdict,source='default_on_error',error=str(error),margin=audit,
                           elapsed=time.perf_counter()-started,log={'grow':[]},grow_seconds=0,excess_mm_before=None,excess_mm_after=None,n_plus_1_success=False)

def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=105);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--max-excess',type=float,default=.04)
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    result,meta=solve(data,a.budget,a.seed,out.parent/'work',max_excess=a.max_excess)
    out.write_text(json.dumps(result,allow_nan=False));out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2))

if __name__=='__main__':main()
