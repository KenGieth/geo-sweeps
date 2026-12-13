"""Own frozen-component stack: watchdog, gap101, selected tuning, old pairing.

4B is deliberately OFF: old final layouts already touch a fabric boundary.
No checker/margin change, no competitor source, no new parameter search.
"""
import argparse,json,math,os,subprocess,sys,time
from pathlib import Path
import psutil
import e2e_solver as base
import round3_solver as v3
import stable_blocks as stable
import e2e_pairs as pairs
import e2e_proxy_block as proxy
import budget31_fixes as fixes
b=base.b;ROOT=base.ROOT
FEATURES=('watchdog','edge','gap','tuned','pairs')
DEFAULT_FLAGS=dict(watchdog=True,edge=False,gap=True,tuned=True,pairs=True)
atomic=v3.atomic;read=v3.read


def make_factory(data,budget,seed,flags):
    """The exact frozenStep3/4 block contracts; tuning and pairing compose."""
    tuned=ROOT/'e2e26/tuned-native/sparrow_tuned_plain'
    executable=tuned if flags['tuned'] else ROOT/'budget31v2/native/sparrow_deadline'
    options=['--tune-file',str(ROOT/'e2e26/tune_configs/selected.json')] if flags['tuned'] else []
    if flags['pairs']:
        mrr=pairs.build_proxy_plan(data,paired=False)
        paired=pairs.build_proxy_plan(data,seconds=min(8,budget*.08),paired=True)
        def make(instance,k,seconds,block_seed,path):
            path=Path(path);path.mkdir(parents=True,exist_ok=False)
            dual=bool(paired['metrics']['paired_piece_count']);choices=[]
            arms=[('mrr',mrr,seconds/2 if dual else seconds)]+([('pairs',paired,seconds/2)] if dual else [])
            for name,plan,allocated in arms:
                try:
                    block=proxy.make_block(instance,plan,k,allocated,block_seed,path/name,
                        executable=executable,cli_options=options,refine=name=='pairs')
                    if block:choices.append((block['length'],name,block))
                except Exception as error:(path/(name+'_error.json')).write_text(json.dumps(dict(error=str(error))))
            return min(choices,key=lambda item:(item[0],item[1]))[2] if choices else None
        return make,dict(pairing=paired['metrics'],mrr=mrr['metrics'],frozen_pair_gap=pairs.PAIR_GAP)
    if flags['tuned']:
        return (lambda instance,k,seconds,block_seed,path:stable.make_block(instance,k,seconds,block_seed,path,
            workers=3,executable=executable,cli_options=options)),dict(tuned=True)
    return b.make_block,dict(upstream_block=True)


def engine(data,budget,seed,folder,flags,resume=None):
    if flags['edge']:raise ValueError('4B disabled by measured F2 preflight')
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);start=time.perf_counter()
    old=(b.make_block,b.judge,b.sw.run_cli,b.SEP,b.sw.SEP,b.core.GAP,b.core.SAFE_GAP,b.sw.EXE)
    judge=old[1];saved=read(resume,{}) if resume else {};blocks=saved.get('blocks',[]).copy()
    best=[saved.get('output')];count=[saved.get('n',-1)];stage=['engine/start'];calls=[0];grow=[saved.get('grow_calls',0)]
    def mark(value):stage[0]=value;atomic(folder/'stage.json',dict(stage=value))
    def save():
        if best[0] is not None:atomic(folder/'checkpoint.json',dict(output=best[0],n=count[0],blocks=blocks,
            margin_certified=True,stage=stage[0],grow_calls=grow[0],flags=flags))
    def observed(instance,output):
        verdict=judge(instance,output)
        if flags['watchdog'] and instance is data and verdict['valid'] and verdict['n']>count[0] and b.safety.margin_audit(data,output)['margin_ok']:
            best[0]=output;count[0]=verdict['n'];save()
        return verdict
    try:
        if flags['gap']:b.SEP=b.sw.SEP=b.core.GAP=b.core.SAFE_GAP=1.01
        if os.environ.get('ROUND4_FORCE_NO_AVX2')=='1' or not base.has_avx2():b.sw.EXE=ROOT/'budget31v2/native/sparrow_deadline'
        mark('frozen_pair_preprocess' if flags['pairs'] and not resume else 'engine/start')
        maker,details=make_factory(data,budget,seed,flags) if not resume else (None,dict(cached_blocks=True))
        atomic(folder/'component_meta.json',details)
        def make(instance,k,seconds,block_seed,path):
            calls[0]+=1;mark(f'block[{calls[0]}]/k={k}')
            if resume:return next((block for block in blocks if block['k']==k),None)
            value=maker(instance,k,seconds,block_seed,path)
            if not flags['watchdog']:return value
            if value:
                kept=proxy.certify(data,b.st.warm_doc(data,value['items'],k),k)
                if kept and kept['length']<=data['L']+1e-6:
                    blocks.append(dict(k=k,length=kept['length'],items=kept['items']))
                    mark('compose/checkpoint');seq=b.compose(data,blocks)
                    items=b.place_blocks(data,seq,0.)
                    observed(data,b.to_output(data,b.st.warm_doc(data,items,sum(q['k'] for q in seq))))
                    return value
            return None
        old_cli=fixes.run_cli if flags['tuned'] or flags['pairs'] else old[2]
        def grow_cli(doc,path,seconds,block_seed,*args,**kwargs):
            mark(f'grow[{grow[0]}]');grow[0]+=1;save()
            return old_cli(doc,path,seconds,block_seed+saved.get('grow_calls',0),*args,**kwargs)
        b.make_block=make;b.judge=observed;b.sw.run_cli=grow_cli
        remaining=budget-(time.perf_counter()-start)
        output,meta=b.solve(data,max(1.,remaining),seed,folder/'work',block_share=.9,max_pieces=96)
        mark('engine/final_check');verdict=observed(data,output)
        if not flags['watchdog'] and verdict['valid'] and b.safety.margin_audit(data,output)['margin_ok']:
            best[0]=output;count[0]=verdict['n'];save()
        atomic(folder/'final.json',dict(valid=verdict['valid'] and b.safety.margin_audit(data,output)['margin_ok'],
            n=verdict['n'],nonempty=bool(output.get('placements'))))
        atomic(folder/'engine_meta.json',meta)
    finally:b.make_block,b.judge,b.sw.run_cli,b.SEP,b.sw.SEP,b.core.GAP,b.core.SAFE_GAP,b.sw.EXE=old


def branch(inp,folder,budget,seed,deadline,flags,resume=None):
    folder.mkdir(parents=True,exist_ok=True)
    command=[sys.executable,str(Path(__file__).resolve()),'--input',str(inp),'--output',str(folder/'unused.json'),
        '--budget',str(budget),'--seed',str(seed),'--engine-worker','--engine-folder',str(folder),'--flags',json.dumps(flags,separators=(',',':'))]
    if resume:command+=['--resume',str(resume)]
    with (folder/'process.log').open('w',encoding='utf8') as stream:
        process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=os.name=='posix')
        try:
            psutil.Process(process.pid).cpu_affinity(sorted(psutil.Process().cpu_affinity())[:3])
            status=v3.supervise(process,deadline)
        except BaseException:v3.stop_owned(process);raise
    return read(folder/'checkpoint.json',{}),dict(status,stage=read(folder/'stage.json',{}).get('stage','startup'),
        final=read(folder/'final.json',{}),components=read(folder/'component_meta.json',{}))


def solve(data,budget=120,seed=42,workdir=None,flags=None,output_path=None,branch_fn=None,clock=time.perf_counter):
    if not math.isfinite(budget) or not 8<=budget<=120:raise ValueError('Bounded budget8..120 required')
    flags=dict(DEFAULT_FLAGS if flags is None else flags);assert set(flags)==set(FEATURES) and all(type(v) is bool for v in flags.values())
    if flags['edge']:raise ValueError('Wall feature is OFF after4Bmeasurement')
    start=clock();total=min(105.,budget-2 if budget<120 else 105.);scale=total/105.;deadline=start+total
    reserve=35*scale;cut=65*scale if flags['watchdog'] else total-scale
    folder=Path(workdir or 'work');folder.mkdir(parents=True,exist_ok=True);inp=folder/'instance.json';atomic(inp,data)
    early=base.minimum(data)
    early,_=b.safety.micro_jitter(data,early,seed,deadline=start+min(1.,total))
    if not base.checked(data,early):early=dict(placements=[])
    if output_path:atomic(output_path,early)
    estimate=math.floor(data['L']*data['W']/b.core.kit_area(data));runner=branch_fn or branch
    snapshot,info=runner(inp,folder/'blocks',total,seed,start+cut,flags)
    block=snapshot.get('output');n=snapshot.get('n',-1)
    meta=dict(flags=flags,block_abort_s=info.get('stop_started_at',clock())-start if info['cut'] else None,
        abort_stage=info['stage'] if info['cut'] else None,engine_status=info,fallback_used=False,fallback_seconds=0.,
        reserved_seconds=reserve,short_smoke_budget=budget<120,default_estimate=estimate,default_estimate_kind='area_upper_bound',
        default_promoted=False,early_output_written=bool(output_path),early_n=b.judge(data,early)['n'])
    need_fallback=(not snapshot.get('margin_certified') or n<estimate) if flags['watchdog'] else not (info.get('final',{}).get('valid') and info.get('final',{}).get('nonempty'))
    choices=[('minimum',early)]
    if need_fallback:
        remaining=deadline-clock()-scale
        if flags['watchdog'] and budget==120 and remaining<35:raise RuntimeError('Actual fallback reserve violated')
        if remaining>5:
            meta.update(fallback_used=True,fallback_seconds=remaining)
            try:
                output,details=base.default.solve(data,profile='gap102',budget=remaining,seed=seed,
                    workdir=folder/'default_fallback',threads=3,rot_mode='hybrid')
                meta['fallback_meta']=details;choices.append(('fallback',output))
            except Exception as error:meta['fallback_error']=str(error)
    elif n>=estimate:meta['n_plus_1_skipped']='Proven area upper bound reached; no additional complete kit possible'
    if block:choices.append(('block',block))
    safe=[(b.judge(data,out)['n'],name,out) for name,out in choices if base.checked(data,out)]
    meta['candidate_counts']={name:max((n for n,which,_ in safe if which==name),default=None) for name in ['block','fallback','minimum']}
    if not safe:output=dict(placements=[]);chosen='minimum'
    else:_,chosen,output=max(safe,key=lambda q:(q[0],q[1]=='block',q[1]=='fallback'))
    before=output
    try:output,jitter=b.safety.micro_jitter(data,output,seed,deadline=deadline-scale*.2)
    except Exception as error:output=before;jitter=dict(error=str(error))
    if not base.checked(data,output):output=before
    meta.update(chosen=chosen,source=chosen,selection_reason='Maximum complete checked kits; block on tie; no optimization of WA at fixedn',jitter=jitter,elapsed=clock()-start)
    if output_path:atomic(output_path,output)
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--flags',type=json.loads,default=DEFAULT_FLAGS);p.add_argument('--engine-worker',action='store_true');p.add_argument('--engine-folder');p.add_argument('--resume')
    a=p.parse_args();data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    if a.engine_worker:engine(data,a.budget,a.seed,Path(a.engine_folder),a.flags,a.resume);return
    dest=Path(a.output);dest.parent.mkdir(parents=True,exist_ok=True)
    out,meta=solve(data,a.budget,a.seed,dest.parent/'work',a.flags,dest)
    meta.update(b.judge(data,out),margin=b.safety.margin_audit(data,out));atomic(dest.with_suffix('.metrics.json'),meta)


if __name__=='__main__':main()
