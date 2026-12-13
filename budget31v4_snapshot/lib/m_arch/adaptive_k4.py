"""Online budget allocation for continuing the existing k4 solution.

Targets use the original integer composition costs. No case-id rules, seed
search, new native parameters, or free baseline/warm-start results.
"""
import json
import math
from pathlib import Path
import time
import stable_blocks as stable
b=stable.b


def required_length(data,blocks,target):
    """Largest k4 width allowing target kits with at least one k4, in0.1mm bins."""
    spacing=math.ceil(b.SEP*10)+1;top=int(data['L']*10)+spacing
    others=[block for block in blocks if block['k']!=4]
    dp=[0]+[math.inf]*target
    for n in range(1,target+1):
        for block in others:
            if block['k']<=n:
                dp[n]=min(dp[n],dp[n-block['k']]+math.ceil(block['length']*10)+spacing)
    best=None
    for count in range(1,target//4+1):
        remainder=target-4*count
        if not math.isfinite(dp[remainder]):continue
        width=(math.floor((top-dp[remainder])/count)-spacing)/10
        if width>0 and (best is None or width>best['max_length']):
            best=dict(max_length=width,copies4=count,remainder_kits=remainder)
    return best


def probe_seconds(remaining,initial_seconds):
    seconds=math.floor(min(initial_seconds,remaining-25-3))
    return seconds if seconds>=4 else 0


def continue_decision(before,after,elapsed,required,remaining):
    result={'continue':False,'seconds':0,'rate_mm_per_second':None,'estimated_seconds':None}
    if not all(math.isfinite(x) for x in [before,after,elapsed,required,remaining]) or elapsed<=0 or after>=before:
        return result
    rate=(before-after)/elapsed;needed=max(0.,after-required);estimate=needed/rate
    seconds=math.floor(remaining-3)
    result.update(rate_mm_per_second=rate,estimated_seconds=estimate)
    if seconds>=4 and estimate<=seconds:result.update({'continue':True,'seconds':seconds})
    return result


def followup(data,block,source,seconds,seed,folder,attempts):
    started=time.perf_counter()
    doc=json.loads(Path(source).read_text(encoding='utf8'))
    result,info=stable.run_minimise(doc,folder,seconds,seed)
    event=dict(k=4,seed=seed,folder=Path(folder).name,mode='warm_k4',**info,kept=False)
    attempts.append(event);result=b.st.unnest(result)
    if result is None:return None,event
    items,width,height=b.st.tile_from_result(data,result)
    event.update(length=width,height=height)
    if height>data['W']+1e-6:return None,event
    wide=dict(data,L=math.ceil(max(float(data['L']),width+1.)))
    output=b.to_output(wide,b.st.warm_doc(data,items,4));verdict=b.judge(wide,output)
    margin=b.safety.margin_audit(wide,output) if verdict['valid'] else {'margin_ok':False}
    event.update(valid=verdict['valid'],n=verdict['n'],margin=margin,elapsed=time.perf_counter()-started)
    if not verdict['valid'] or verdict['n']!=4 or not margin['margin_ok']:return None,event
    event.update(kept=True,source_doc=str(Path(folder)/'output/final_kit.json'))
    return dict(k=4,length=width,items=items),event


def improve(data,blocks,best_n,deadline,folder,seed,attempts):
    updated=list(blocks);log=dict(runs=[],changed=False)
    index=next((i for i,block in enumerate(updated) if block['k']==4),None)
    if index is None:log['skipped']='no_k4';return updated,log
    initial=next((a for a in attempts if a.get('k')==4 and a.get('folder')=='block_4'),None)
    if initial is None:log['skipped']='missing_initial_time';return updated,log
    seconds=probe_seconds(deadline-time.perf_counter(),initial['seconds_requested'])
    if not seconds:log['skipped']='reserve_grow_window';return updated,log
    target=best_n+1;required=required_length(data,updated,target)
    lower=4*b.core.kit_area(data)/data['W']
    if required is None or required['max_length']<lower or required['max_length']>=updated[index]['length']:
        log['skipped']='no_feasible_k4_target';return updated,log
    source=Path(folder)/'block_4/output/final_kit.json'
    if not source.exists():log['skipped']='missing_native_warm_doc';return updated,log
    log.update(target=target,required=required,area_lower_bound=lower,probe_seconds=seconds)
    for phase in ['probe','continue']:
        before=updated[index]['length'];started=time.perf_counter()
        try:
            candidate,info=followup(data,updated[index],source,seconds,seed,Path(folder)/f'adaptive_{phase}',attempts)
        except Exception as exc:
            log['error']=str(exc);break
        elapsed=time.perf_counter()-started
        event=dict(phase=phase,before=before,after=candidate['length'] if candidate else None,
            seconds_requested=seconds,elapsed=elapsed,kept=info.get('kept',False))
        log['runs'].append(event)
        if candidate is None or candidate['length']>=before:break
        updated[index]=candidate;log['changed']=True;source=Path(info['source_doc'])
        if phase=='continue':break
        composed=sum(block['k'] for block in b.compose(data,updated))
        target=max(best_n,composed)+1;required=required_length(data,updated,target)
        if required is None or required['max_length']<lower:break
        decision=continue_decision(before,candidate['length'],elapsed,required['max_length'],deadline-time.perf_counter())
        event.update(next_target=target,next_required=required,decision=decision)
        if not decision['continue']:break
        seconds=decision['seconds']
    return updated,log
