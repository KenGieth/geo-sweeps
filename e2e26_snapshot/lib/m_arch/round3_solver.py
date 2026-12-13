"""Final V3 experiment: external65s watchdog, >=35s paid reserve, gap1.01.

The unchanged control90 engine runs in a separate process. Atomic checkpoints
retain certified incumbents even when any later native block/grow hangs.
Default estimate is its existing area upper bound, never a cached case score.
The paid original-default fallback keeps its original gap102 profile.
"""
import argparse,json,math,os,signal,subprocess,sys,time
from pathlib import Path
import psutil
import e2e_solver as base
from e2e_proxy_block import certify
from benchmark_fair import _stop_tree
b=base.b
CUT=65.;RESERVE=35.;TOTAL=105.;GAP=1.01


def atomic(path,value):
    path=Path(path);tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value,allow_nan=False),encoding='utf8');tmp.replace(path)


def read(path,default=None):
    try:return json.loads(Path(path).read_text(encoding='utf8'))
    except (OSError,ValueError):return default


def stop_owned(process):
    """Only our new session/tree; SIGKILL also catches a late descendant fork."""
    try:children=psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:children=[]
    if os.name=='posix':
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
    _stop_tree(process.pid)
    process.wait(timeout=1)
    live=[]
    for child in children:
        try:
            if child.is_running() and child.status()!=psutil.STATUS_ZOMBIE:live.append(child.pid)
        except psutil.NoSuchProcess:pass
    if live:raise RuntimeError('Owned native descendants still live:'+str(live))
    return dict(live_orphan_pids=live)


def supervise(process,deadline,clock=time.perf_counter,sleep=time.sleep,stop=stop_owned):
    cut=False
    while process.poll() is None:
        remaining=deadline-clock()
        if remaining<=0:cut=True;break
        sleep(min(.05,remaining))
    stop_started=clock();cleanup=stop(process)
    return dict(cut=cut,returncode=process.returncode,stop_started_at=stop_started,cleanup_seconds=clock()-stop_started,**cleanup)


def engine(data,budget,seed,folder,resume=None):
    """Original control90 parameters; only watchdog bookkeeping and gap change."""
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    original=b.make_block,b.judge,b.sw.run_cli,b.SEP,b.sw.SEP,b.core.GAP,b.core.SAFE_GAP,b.sw.EXE
    old_make,judge,old_cli=original[:3]
    saved=read(resume,{}) if resume else {};blocks=saved.get('blocks',[]).copy()
    best=[saved.get('output')];best_n=[saved.get('n',-1)];stage=['start'];calls=[0];grow=[saved.get('grow_calls',0)]
    def set_stage(value):stage[0]=value;atomic(folder/'stage.json',dict(stage=value))
    def save():
        if best[0] is not None:
            atomic(folder/'checkpoint.json',dict(output=best[0],n=best_n[0],blocks=blocks,
                stage=stage[0],grow_calls=grow[0],construction_gap=GAP,margin_certified=True))
    def publish(output,verdict):
        # Use the original verdict plus direct audit, avoiding the observer hook.
        if verdict['valid'] and verdict['n']>best_n[0] and b.safety.margin_audit(data,output)['margin_ok']:
            best[0]=output;best_n[0]=verdict['n']
        save()
    def observed(instance,output):
        verdict=judge(instance,output)
        if instance is data:publish(output,verdict)
        return verdict
    def make(instance,k,seconds,block_seed,work):
        calls[0]+=1;set_stage(f'block[{calls[0]}]/k={k}')
        if resume:
            return next((block for block in blocks if block['k']==k),None)
        value=old_make(instance,k,seconds,block_seed,work)
        if value:
            raw=b.st.warm_doc(data,value['items'],k);kept=certify(data,raw,k)
            if kept and kept['length']<=data['L']+1e-6:
                blocks.append(dict(k=k,items=kept['items'],length=kept['length']))
                set_stage('compose/checkpoint')
                seq=b.compose(data,blocks)
                items=b.place_blocks(data,seq,0.) # original composition, safe box gaps; no extra search
                output=b.to_output(data,b.st.warm_doc(data,items,sum(block['k'] for block in seq)))
                observed(data,output)
                return value
        return None
    def grow_cli(doc,work,seconds,block_seed,*args,**kwargs):
        set_stage(f'grow[{grow[0]}]');grow[0]+=1;save()
        # Resume keeps the original grow seed sequence rather than restarting it.
        return old_cli(doc,work,seconds,block_seed+(saved.get('grow_calls',0) if resume else 0),*args,**kwargs)
    try:
        b.make_block=make;b.judge=observed;b.sw.run_cli=grow_cli
        b.SEP=b.sw.SEP=b.core.GAP=b.core.SAFE_GAP=GAP
        if not base.has_avx2():b.sw.EXE=base.ROOT/'budget31v2/native/sparrow_deadline'
        set_stage('engine/start')
        output,meta=b.solve(data,budget,seed,folder/'work',block_share=.9,max_pieces=96)
        set_stage('engine/final_check');observed(data,output)
        atomic(folder/'engine_meta.json',meta)
    finally:
        b.make_block,b.judge,b.sw.run_cli,b.SEP,b.sw.SEP,b.core.GAP,b.core.SAFE_GAP,b.sw.EXE=original


def branch(inp,folder,budget,seed,deadline,resume=None):
    folder.mkdir(parents=True,exist_ok=True)
    command=[sys.executable,str(Path(__file__).resolve()),'--input',str(inp),'--output',str(folder/'unused.json'),
        '--budget',str(budget),'--seed',str(seed),'--engine-worker','--engine-folder',str(folder)]
    if resume:command+=['--resume',str(resume)]
    with (folder/'process.log').open('w',encoding='utf8') as stream:
        process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=os.name=='posix')
        try:
            psutil.Process(process.pid).cpu_affinity(sorted(psutil.Process().cpu_affinity())[:3])
            status=supervise(process,deadline)
        except BaseException:stop_owned(process);raise
    return read(folder/'checkpoint.json',{}),dict(status,stage=read(folder/'stage.json',{}).get('stage','startup'))


def solve(data,budget=120,seed=42,workdir=None,branch_fn=None,clock=time.perf_counter):
    if budget!=120:raise ValueError('V3 is preregistered only for the120s contest budget')
    branch_fn=branch_fn or branch;start=clock();deadline=start+TOTAL
    folder=Path(workdir or 'work');folder.mkdir(parents=True,exist_ok=True)
    inp=folder/'instance.json';atomic(inp,data)
    estimate=math.floor(data['L']*data['W']/b.core.kit_area(data))
    snapshot,info=branch_fn(inp,folder/'blocks',TOTAL,seed,start+CUT)
    meta=dict(block_abort_s=info.get('stop_started_at',clock())-start if info['cut'] else None,abort_stage=info['stage'] if info['cut'] else None,
        fallback_seconds=0.,fallback_used=False,chosen=None,engine_status=info,default_promoted=False,
        default_estimate=estimate,default_estimate_kind='existing_default_area_upper_bound',
        construction_gap_engine=GAP,paid_default_profile='original_gap102',internal_budget=TOTAL)
    candidates=[];block=snapshot.get('output');block_n=snapshot.get('n',-1)
    # Checkpoint was certified in our worker; expensive final regrading happens
    # after allocating the reserve, so it cannot consume the fallback's35s.
    if not snapshot.get('margin_certified') or block_n<estimate:
        remaining=deadline-clock()-1.
        if remaining<RESERVE:raise RuntimeError(f'Actual fallback reserve violated:{remaining:.6f}s')
        meta.update(fallback_used=True,fallback_seconds=remaining,fallback_started_s=clock()-start)
        try:
            fallback,details=base.default.solve(data,profile='gap102',budget=remaining,seed=seed,
                workdir=folder/'default_fallback',threads=3,rot_mode='hybrid')
            meta['fallback_meta']=details;candidates.append(('fallback',fallback))
        except Exception as error:meta['fallback_error']=str(error)
    elif snapshot.get('blocks') and deadline-clock()-1>=RESERVE:
        remaining=deadline-clock()-1
        resumed,details=branch_fn(inp,folder/'compression',remaining,seed,deadline-1,folder/'blocks/checkpoint.json')
        meta.update(compression_seconds=remaining,compression_status=details)
        if resumed.get('output'):candidates.append(('block',resumed['output']))
    else:meta['compression_skipped']='Area bound already reached with no retained native blocks'
    if block:candidates.append(('block',block))
    safe=[]
    for name,output in candidates:
        if base.checked(data,output) and output.get('placements'):safe.append((b.judge(data,output)['n'],name,output))
    meta['candidate_counts']={name:max((n for n,which,_ in safe if which==name),default=None) for name in ['block','fallback']}
    if safe:
        n,name,output=max(safe,key=lambda value:(value[0],value[1]=='block'))
        meta.update(chosen=name,source=name,selection_reason='max_checked_kit_count;block_on_tie')
    else:
        output=base.minimum(data);meta.update(chosen='fallback',source='checked_minimum',selection_reason='Neither branch had a valid margin-safe layout')
    before=output
    try:output,jitter=b.safety.micro_jitter(data,output,seed,deadline=deadline-.2)
    except Exception as error:output=before;jitter=dict(error=str(error))
    if not base.checked(data,output):output=before
    meta.update(jitter=jitter,elapsed=clock()-start)
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--engine-worker',action='store_true');p.add_argument('--engine-folder');p.add_argument('--resume')
    a=p.parse_args();data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    if a.engine_worker:engine(data,a.budget,a.seed,Path(a.engine_folder),a.resume);return
    dest=Path(a.output);dest.parent.mkdir(parents=True,exist_ok=True)
    output,meta=solve(data,a.budget,a.seed,dest.parent/'work')
    meta.update(b.judge(data,output),margin=b.safety.margin_audit(data,output))
    dest.write_text(json.dumps(output,allow_nan=False),encoding='utf8')
    dest.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
