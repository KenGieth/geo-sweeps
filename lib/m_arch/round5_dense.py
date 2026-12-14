"""5C own joint k=1..4 blocks, geometry-derived strip widths, long warm compression.

Reuses own Sparrow/Jagua adapters. Original separation/native configuration is
unchanged. Cold stage gets60% of remaining bounded work; one best raw block gets
remaining block allocation in compression, reserving the control fallback.
This is one algorithm, not a Sparrow parameter sweep.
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


def solve(data,budget=105,seed=42,folder=None):
    start=time.perf_counter();deadline=start+budget-3;folder=Path(folder or 'dense_work');folder.mkdir(parents=True,exist_ok=True)
    checkpoint=folder.parent/'engine_checkpoint.json';best,_=b.core.baseline(data)
    baseline_rebuilt=not base.checked(data,best)
    if baseline_rebuilt:
        # Same complete shelf construction and clearance as control's fallback.
        with b.safety.construction_gap(1.02,base.default.warm.native,b.core):
            best,_=b.core.baseline(data)
    if not base.checked(data,best):best=base.minimum(data)
    best_n=b.judge(data,best)['n'];atomic(checkpoint,best)
    baseline_n=best_n
    # Keep the control fallback's measured wall allocation, including startup.
    fallback_reserve=35.;block_deadline=deadline-fallback_reserve-1.
    candidates=[];events=[];choices=specs(data)
    meta=dict(component='5C',native_joint_k=[1,2,3,4],gap=b.SEP,choices=choices,events=events,
        baseline_rebuilt=baseline_rebuilt,safe_baseline_n=baseline_n,chosen='safe_baseline',
        fallback_reserve_seconds=fallback_reserve,
        width_rule='Fullwidth plus feasible halves/thirds from geometry, maxjointk4 within originalcontrol96piece bound; rowreplication is own preexisting tile idea.',
        time_rule='Cold60percent of remaining, then one bounded compression of most productive raw block; reserve35s control fallback; no config search.')
    def compose():
        nonlocal best,best_n
        blocks=[q['block'] for q in candidates];seq=b.compose(data,blocks) if blocks else []
        proposed=sum(q['k'] for q in seq)
        if proposed<=best_n or time.perf_counter()>block_deadline-.8:return
        # Existing bounded slide; no candidate may consume unbounded wall time.
        items=b.place_blocks(data,seq,min(block_deadline-.2,time.perf_counter()+1))
        output=b.to_output(data,b.st.warm_doc(data,items,proposed))
        if base.checked(data,output) and b.judge(data,output)['n']>best_n:
            best=output;best_n=b.judge(data,best)['n'];atomic(checkpoint,best)
            meta['last_composition']=dict(n=best_n,block_k=[q['k'] for q in seq],source='dense_blocks');meta['chosen']='dense_blocks'
    cold_end=min(time.perf_counter()+max(0,deadline-time.perf_counter())*.6,block_deadline)
    for index,spec in enumerate(choices):
        seconds=(cold_end-time.perf_counter())/(len(choices)-index)
        if seconds<4 or time.perf_counter()>block_deadline-4:break
        sub=dict(data,W=spec['height']);event=dict(spec=spec,seconds_requested=seconds,kept=False);events.append(event)
        try:
            raw,info=stable.run_minimise(b.sw.instance_doc(sub,spec['k']),folder/f'cold_{index}',seconds,seed+index,
                workers=3,executable=os.environ.get('SPARROW_BLOCK_EXE',str(b.sw.EXE)))
            event['native']=info;raw=b.st.unnest(raw)
            block=column(data,sub,raw,spec) if raw else None
            if block:
                event.update(kept=True,column_k=block['k'],length=block['length'],mm_per_kit=block['length']/block['k'])
                candidates.append(dict(spec=spec,sub=sub,raw=raw,block=block,index=index));compose()
        except Exception as error:event['error']=str(error)
    if candidates and block_deadline-time.perf_counter()>=4:
        def score(q):
            block=q['block'];count=int((data['L']+b.SEP)/(block['length']+b.SEP))*block['k']
            return count,-block['length']/block['k'],block['k']
        chosen=max(candidates,key=score);remaining=block_deadline-time.perf_counter()-.8
        meta['refined_spec']=chosen['spec'];meta['refine_before_mm_per_kit']=chosen['block']['length']/chosen['block']['k']
        try:
            raw,info=run_compress(chosen['raw'],folder/'long_compress',remaining,seed+100)
            meta['long_compress']=info;block=column(data,chosen['sub'],raw,chosen['spec']) if raw else None
            if block and block['length']<chosen['block']['length']:
                chosen['block']=block;meta['refine_after_mm_per_kit']=block['length']/block['k'];compose()
        except Exception as error:meta['compression_error']=str(error)
    if deadline-time.perf_counter()>6:
        try:
            fallback_seconds=deadline-time.perf_counter();meta['fallback_seconds']=fallback_seconds
            fallback,details=base.default.solve(data,profile='gap102',budget=fallback_seconds,seed=seed,workdir=folder/'default_fallback',threads=3,rot_mode='hybrid')
            meta['fallback']=details
            if base.checked(data,fallback):
                fallback_n=b.judge(data,fallback)['n'];meta['fallback_n']=fallback_n
                if fallback_n>best_n:
                    best=fallback;best_n=fallback_n;meta['chosen']='control_fallback';atomic(checkpoint,best)
        except Exception as error:meta['fallback_error']=str(error)
    original=best
    try:best,meta['jitter']=b.safety.micro_jitter(data,best,seed,deadline=deadline)
    except Exception:best=original
    if not base.checked(data,best):best=original
    atomic(checkpoint,best);meta.update(elapsed=time.perf_counter()-start,**b.judge(data,best),margin=b.safety.margin_audit(data,best))
    return best,meta
