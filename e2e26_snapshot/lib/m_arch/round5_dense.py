"""5C own joint k=1..4 blocks, geometry-derived strip widths, long warm compression.

Reuses own Sparrow/Jagua adapters. Original separation/native configuration is
unchanged. Preserve the original control90 run first, then reuse its blocks and
allow5C only the remainder of the same clock. No parameter sweep.
"""
import json,math,os,signal,subprocess,time
from pathlib import Path
import e2e_solver as base
import stable_blocks as stable
from e2e_proxy_block import certify
from round3_solver import atomic
b=base.b


def specs(data):
    area=b.core.kit_area(data);upper=int(data['L']*data['W']/area)
    # Existing own min-height calculation; geometry only, no per-case learned rule.
    tallest=max(b.st.min_height(p) for p in data['pieces'])
    # Reuse the existing control90 work bound, rather than spending short slices
    # constructing160-item blocks when a kit has40pieces. This is not a new
    # Sparrow parameter: the parent control already uses max_pieces=96.
    max_joint=min(4,max(1,96//sum(p['quantity'] for p in data['pieces'])))
    choices=[dict(k=k,rows=1,height=int(data['W'])) for k in range(1,min(max_joint,upper)+1)]
    for rows in (2,3):
        height=math.floor((data['W']-(rows-1)*b.SEP)/rows)
        k=min(max_joint,int(data['L']*height/area))
        if height>=tallest and k>=1:choices.append(dict(k=k,rows=rows,height=height))
    return choices


def column(data,sub,raw,spec):
    block=certify(sub,raw,spec['k'])
    if block is None:return None
    _,_,height=b.st.tile_from_result(sub,raw);items=[]
    if spec['rows']*height+(spec['rows']-1)*b.SEP>data['W']+1e-6:return None
    for row in range(spec['rows']):
        for item in block['items']:
            tr=item['transformation'];x,y=tr['translation']
            items.append(dict(item_id=item['item_id'],transformation=dict(rotation=tr['rotation'],translation=[x,y+row*(height+b.SEP)])))
    k=spec['k']*spec['rows'];wide=dict(data,L=math.ceil(max(data['L'],block['length']+1)))
    document=b.st.warm_doc(wide,items,k);output=b.to_output(wide,document)
    if not base.checked(wide,output) or b.judge(wide,output)['n']!=k:return None
    return dict(k=k,length=block['length'],items=items)


def run_compress(raw,folder,seconds,seed):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=False);(folder/'input.json').write_text(json.dumps(raw),encoding='utf8')
    exe=os.environ.get('SPARROW_BLOCK_EXE',str(b.sw.EXE));compress=max(1,int(seconds)-2)
    command=[exe,'-i','input.json','-e','0','-c',str(compress),'-s',str(seed),'--workers','3']
    env={k:v for k,v in os.environ.items() if not k.startswith('SPARROW_')}
    start=time.perf_counter();killed=False;signaled=False
    with (folder/'native.log').open('w',encoding='utf8') as stream:
        process=subprocess.Popen(command,cwd=folder,env=env,stdout=stream,stderr=subprocess.STDOUT)
        try:process.wait(timeout=max(.1,seconds-1))
        except subprocess.TimeoutExpired:
            signaled=True;process.send_signal(signal.SIGINT)
            try:process.wait(timeout=max(.01,min(1,seconds-(time.perf_counter()-start))))
            except subprocess.TimeoutExpired:killed=True;process.kill();process.wait(timeout=1)
    path=folder/'output/final_kit.json';result=None
    if path.exists() and not killed:
        try:result=b.st.unnest(json.loads(path.read_text()))
        except (ValueError,OSError):pass
    return result,dict(seconds_requested=seconds,compression_only=True,compress_seconds=compress,
        elapsed=time.perf_counter()-start,returncode=process.returncode,killed=killed,signaled=signaled)


def improve(data,seed,folder,deadline,incumbent,captured,checkpoint,meta):
    """Original5C block operations, using only time left after real control90."""
    best=incumbent;best_n=b.judge(data,best)['n'];candidates=[]
    choices=specs(data);meta['choices']=choices;meta['events']=[];meta['reused_control_blocks']=[]
    # Reuse actual cold outputs without changing control90's search or timings.
    for k,path in captured:
        if time.perf_counter()>deadline-4:break
        spec=dict(k=k,rows=1,height=int(data['W']))
        try:
            raw=b.st.unnest(json.loads(path.read_text(encoding='utf8')))
            block=column(data,data,raw,spec)
            if block:
                candidates.append(dict(spec=spec,sub=data,raw=raw,block=block))
                meta['reused_control_blocks'].append(dict(k=k,length=block['length']))
        except (OSError,ValueError,KeyError) as error:meta.setdefault('reuse_errors',[]).append(str(error))
    def compose():
        nonlocal best,best_n
        seq=b.compose(data,[q['block'] for q in candidates]) if candidates else []
        proposed=sum(q['k'] for q in seq)
        if proposed<=best_n or time.perf_counter()>deadline-.8:return
        items=b.place_blocks(data,seq,min(deadline-.2,time.perf_counter()+1))
        output=b.to_output(data,b.st.warm_doc(data,items,proposed))
        if base.checked(data,output) and b.judge(data,output)['n']>best_n:
            best=output;best_n=b.judge(data,best)['n'];atomic(checkpoint,best)
            meta['last_composition']=dict(n=best_n,block_k=[q['k'] for q in seq],source='dense_blocks')
            meta['chosen']='dense_blocks'
    compose()
    reused={q['spec']['k'] for q in candidates}
    pending=[(i,q) for i,q in enumerate(choices) if q['rows']!=1 or q['k'] not in reused]
    cold_end=time.perf_counter()+max(0,deadline-time.perf_counter())*.6
    for offset,(index,spec) in enumerate(pending):
        seconds=(cold_end-time.perf_counter())/(len(pending)-offset)
        if seconds<4 or time.perf_counter()>deadline-4:break
        sub=dict(data,W=spec['height']);event=dict(spec=spec,seconds_requested=seconds,kept=False);meta['events'].append(event)
        try:
            raw,info=stable.run_minimise(b.sw.instance_doc(sub,spec['k']),folder/f'cold_{index}',seconds,seed+index,
                workers=3,executable=os.environ.get('SPARROW_BLOCK_EXE',str(b.sw.EXE)))
            event['native']=info;raw=b.st.unnest(raw)
            block=column(data,sub,raw,spec) if raw else None
            if block:
                event.update(kept=True,column_k=block['k'],length=block['length'],mm_per_kit=block['length']/block['k'])
                candidates.append(dict(spec=spec,sub=sub,raw=raw,block=block));compose()
        except Exception as error:event['error']=str(error)
    if candidates and deadline-time.perf_counter()>=4:
        def score(q):
            block=q['block'];count=int((data['L']+b.SEP)/(block['length']+b.SEP))*block['k']
            return count,-block['length']/block['k'],block['k']
        chosen=max(candidates,key=score);remaining=deadline-time.perf_counter()-.8
        meta['refined_spec']=chosen['spec'];meta['refine_before_mm_per_kit']=chosen['block']['length']/chosen['block']['k']
        try:
            raw,info=run_compress(chosen['raw'],folder/'long_compress',remaining,seed+100)
            meta['long_compress']=info;block=column(data,chosen['sub'],raw,chosen['spec']) if raw else None
            if block and block['length']<chosen['block']['length']:
                chosen['block']=block;meta['refine_after_mm_per_kit']=block['length']/block['k'];compose()
        except Exception as error:meta['compression_error']=str(error)
    return best


def solve(data,budget=105,seed=42,folder=None):
    start=time.perf_counter();deadline=start+budget-3
    folder=Path(folder or 'dense_work');folder.mkdir(parents=True,exist_ok=True)
    checkpoint=folder.parent/'engine_checkpoint.json';captured=[];original_make=b.make_block
    original_audit=b.safety.margin_audit;saved_n=[-1];publications=[0]
    control_budget=120. if budget>=105 else max(8.,budget)
    def publish(output,n,details,completed):
        if n<saved_n[0]:return
        saved_n[0]=n;publications[0]+=1
        stamp=dict(details,engine='control90',internal_budget=min(105.,control_budget-1),
            control90_completed=completed,checkpoint_n=n,checkpoint_elapsed_seconds=time.perf_counter()-start)
        # One atomic bundle is the source of truth if killed between file writes.
        atomic(folder/'control90_checkpoint.json',dict(output=output,metric=stamp))
        atomic(checkpoint,output)
        atomic(folder/'control90_output.json',output);atomic(folder/'control90_metrics.json',stamp)
        atomic(folder.parent/'engine_metric.json',dict(component='5C_early_control90',control90_completed=completed,
            control90_n=n,control90_internal_budget=stamp['internal_budget'],control90_requested_budget=control_budget,
            chosen='control90_checkpoint',checkpoint_publications=publications[0],
            checkpoint_elapsed_seconds=stamp['checkpoint_elapsed_seconds']))
    def observe_margin(instance,output,*args,**kwargs):
        audit=original_audit(instance,output,*args,**kwargs)
        if instance is data and audit.get('margin_ok'):
            # A passed unchanged audit already certifies complete kit IDs.
            n=len({q['set_id'] for q in output['placements']})
            if n>saved_n[0]:
                publish(output,n,dict(source='certified_control90_checkpoint',margin=audit),False)
        return audit
    def capture(instance,k,seconds,block_seed,work):
        value=original_make(instance,k,seconds,block_seed,work)
        if value is not None:captured.append((k,Path(work)/'output/final_kit.json'))
        return value
    # The outer supervisor already wrote a checked minimum before starting us.
    # Preserve the full original control90 call, not the gap102 fallback alias.
    try:
        b.make_block=capture;b.safety.margin_audit=observe_margin
        control,details=base.solve(data,control_budget,seed,folder/'control90',engine='control90')
    finally:b.make_block=original_make;b.safety.margin_audit=original_audit
    # Publish immediately on return; do not add another full audit first.
    control_n=len({q['set_id'] for q in control['placements']})
    if control_n>=saved_n[0]:publish(control,control_n,details,True)
    else:
        snapshot=json.loads((folder/'control90_checkpoint.json').read_text(encoding='utf8'))
        control=snapshot['output'];control_n=saved_n[0];details=snapshot['metric']
    meta=dict(component='5C_real_control90',control90_completed=True,control90_n=control_n,
        control90_requested_budget=control_budget,control90_internal_budget=details['internal_budget'],
        control90_elapsed_seconds=time.perf_counter()-start,control90_meta=details,chosen='control90',
        checkpoint_publications=publications[0],
        optional_deadline_seconds=deadline-start,events=[],reused_control_blocks=[],
        time_rule='Unchanged real control90 first;5C reuses its cold blocks and spends only the common clock remainder. No second120s allowance.')
    atomic(folder.parent/'engine_metric.json',meta)
    best=control;optional_start=time.perf_counter()
    if optional_start<deadline-4:
        try:
            candidate=improve(data,seed,folder,deadline,control,captured,checkpoint,meta)
            if base.checked(data,candidate) and b.judge(data,candidate)['n']>control_n:
                candidate,jitter=b.safety.micro_jitter(data,candidate,seed,deadline=deadline)
                if base.checked(data,candidate) and b.judge(data,candidate)['n']>control_n:
                    best=candidate;meta['jitter']=jitter
        except Exception as error:meta['optional_error']=str(error)
    # Also overwrite any optional checkpoint with the independently checked max.
    if not base.checked(data,best) or b.judge(data,best)['n']<control_n:best=control
    if b.judge(data,best)['n']==control_n:best=control;meta['chosen']='control90'
    atomic(checkpoint,best)
    meta.update(optional_elapsed_seconds=time.perf_counter()-optional_start,
        control90_preserved=b.judge(data,best)['n']>=control_n,
        elapsed=time.perf_counter()-start,**b.judge(data,best),margin=b.safety.margin_audit(data,best))
    atomic(folder.parent/'engine_metric.json',meta)
    return best,meta
