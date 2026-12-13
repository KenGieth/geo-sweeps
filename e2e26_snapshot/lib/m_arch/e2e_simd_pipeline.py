"""E2E step2: SIMD and three one-worker cold searches; grow35 remains OFF.

Original controller on MIT Sparrow / MPL jagua-rs; no competitor source.
Includes paid fallback, independent geometry certification and bounded native CLI.
"""
import argparse,json,math
from pathlib import Path
import time
import sblocks as b
import solver_v2 as default
import budget31_fixes as fixes
import e2e_parallel as parallel
ROOT=Path(__file__).resolve().parents[2]


def _solve(data,budget,seed,folder,state):
    start=time.perf_counter();deadline=start+budget-6
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    log=dict(blocks=[],block_attempts=[],grow=[],grow35_enabled=False,adaptive_k4_enabled=False)
    try:
        fallback,_=default.solve(data,profile='gap102',budget=8,seed=seed,
                                 workdir=folder/'fallback',threads=3,rot_mode='hybrid')
    except Exception as error:
        fallback={'placements':[]};log['fallback_error']=str(error)
    if not b.judge(data,fallback)['valid'] or not b.safety.margin_audit(data,fallback)['margin_ok']:
        fallback={'placements':[]}
    state['fallback']=fallback;best=fallback;best_n=b.judge(data,best)['n'];source='default_budgeted'
    npk=sum(p['quantity'] for p in data['pieces']);ub=math.floor(data['L']*data['W']/b.core.kit_area(data))
    ks=parallel.block_sizes(npk,ub)
    if len(ks)<3:ks=(ks*3)[:3]
    log['ks']=ks
    plain=ROOT/'budget31v2/native/sparrow_deadline';simd=ROOT/'e2e26/native/sparrow_simd'
    executable=parallel.select_executable(plain,simd)
    block_end=start+min(budget*.9,budget-14)
    blocks,events=parallel.make_blocks(data,ks,max(0,block_end-time.perf_counter()),seed,folder,executable)
    log['block_attempts']=events
    log['blocks']=[dict(k=q['k'],length=q['length'],mm_per_kit=q['length']/q['k']) for q in blocks]
    if blocks:
        seq=b.compose(data,blocks);n=sum(q['k'] for q in seq)
        if n:
            items=b.place_blocks(data,seq,deadline-5)
            out=b.to_output(data,b.st.warm_doc(data,items,n));verdict=b.judge(data,out)
            if verdict['valid'] and verdict['n']>best_n and b.safety.margin_audit(data,out)['margin_ok']:
                best,best_n,source=out,verdict['n'],'parallel_blocks'
    while blocks and deadline-time.perf_counter()>8:
        target=best_n+1;seq=b.compose_exact(blocks,target)
        if seq is None:break
        doc,warm=fixes.prepare_grow(data,seq,target)
        if doc is None:log['grow'].append(dict(target=target,skipped='invalid_warm',seconds=0));break
        seconds=max(4,int(deadline-time.perf_counter())-3)
        event=dict(target=target,start_width=warm['width'],seconds_requested=seconds)
        try:
            result,info=fixes.run_cli(doc,folder/f'grow_{len(log["grow"])}',seconds,
                                    seed+100+len(log['grow']),float(data['L']),3,b.SHRINK)
            result=b.st.unnest(result);event.update(info,seconds=info['cli_seconds'])
            if result and result['solution']['strip_width']<=data['L']+1e-6:
                out=b.to_output(data,result);verdict=b.judge(data,out)
                if verdict['valid'] and verdict['n']>best_n and b.safety.margin_audit(data,out)['margin_ok']:
                    best,best_n,source=out,verdict['n'],'grow';event['accepted']=True
        except Exception as error:event['error']=str(error)
        log['grow'].append(event)
        if not event.get('accepted'):break
    if b.safety.margin_audit(data,best)['margin_ok']:
        best,jitter=b.safety.micro_jitter(data,best,seed,deadline=start+budget-1)
    else:best,jitter=fallback,dict(applied=False)
    verdict=b.judge(data,best)
    if not verdict['valid'] or not b.safety.margin_audit(data,best)['margin_ok']:
        best=fallback;verdict=b.judge(data,best);source='default_budgeted'
    return best,dict(verdict,source=source,log=log,jitter=jitter,margin=b.safety.margin_audit(data,best),
                     elapsed=time.perf_counter()-start)


def solve(data,budget=105,seed=42,workdir=None):
    if not math.isfinite(budget) or not 60<=budget<=105:raise ValueError('Internal budget must be in [60,105]')
    state={};start=time.perf_counter()
    try:return _solve(data,budget,seed,workdir or 'work',state)
    except Exception as error:
        best=state.get('fallback',{'placements':[]});verdict=b.judge(data,best)
        return best,dict(verdict,source='default_on_error',error=str(error),log={},
                         margin=b.safety.margin_audit(data,best),elapsed=time.perf_counter()-start)


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=105);p.add_argument('--seed',type=int,default=42)
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    result,meta=solve(data,a.budget,a.seed,out.parent/'work')
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
