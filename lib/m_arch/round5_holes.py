"""Own complete-kit insertion; immutable old layout, jagua collision, paid time."""
import json,os,subprocess,sys,time
from pathlib import Path
import e2e_solver as base
import round3_solver as process_control
b=base.b;ROOT=base.ROOT;atomic=process_control.atomic


def accept(data,old,candidate,target,seed,deadline):
    before=old['placements'];after=candidate.get('placements',[])
    if after[:len(before)]!=before or len(after)<=len(before):return None
    verdict=b.judge(data,candidate)
    if not verdict['valid'] or verdict['n']!=target:return None
    # Apply existing jitter only to new pieces: previously accepted pieces stay fixed.
    new=json.loads(json.dumps(dict(placements=after[len(before):])))
    for q in new['placements']:q['set_id']=1
    try:new,_=b.safety.micro_jitter(data,new,seed,deadline=deadline)
    except Exception:return None
    for q in new['placements']:q['set_id']=target
    result=dict(placements=before+new['placements'])
    if result['placements'][:len(before)]!=before or not base.checked(data,result):return None
    return result


def fill(data,incumbent,deadline,seed,folder,output_path,exe=None):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    initial=b.judge(data,incumbent)
    assert initial['valid'] and b.safety.margin_audit(data,incumbent)['margin_ok']
    original_n=n=initial['n']
    atomic(output_path,incumbent);events=[];start=time.perf_counter();original=incumbent
    area_bound=int(data['L']*data['W']/b.core.kit_area(data))
    while time.perf_counter()<deadline-1:
        if n>=area_bound:break
        work=folder/('target_'+str(n+1));work.mkdir();inp=work/'input.json';old=work/'incumbent.json';candidate=work/'candidate.json'
        atomic(inp,data);atomic(old,incumbent);remaining=deadline-time.perf_counter()-0.7
        if remaining<=0:break
        command=[str(exe or os.environ.get('ITHACK_HOLE_EXE',ROOT/'e2e26/round5/native-bin/ithack-fixed-hole')),
            str(inp),str(old),str(candidate),str(remaining),str(seed),str(n+1)]
        with (work/'native.log').open('w',encoding='utf8') as stream:
            process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=os.name=='posix')
            execution=process_control.supervise(process,deadline-.4)
        event=dict(target=n+1,requested_seconds=remaining,execution=execution,accepted=False)
        try:
            lines=(work/'native.log').read_text().splitlines()
            event['native_status']=next((json.loads(line) for line in reversed(lines) if line.startswith('{')),None)
        except (OSError,ValueError):pass
        events.append(event)
        if not candidate.exists():break
        try:found=accept(data,incumbent,json.loads(candidate.read_text()),n+1,seed,deadline)
        except (ValueError,OSError,KeyError):found=None
        if found is None:event['reason']='rejected_schema_checker_margin_or_fixed_prefix';break
        atomic(output_path,found)
        # The serialized artifact is the accepted incumbent and is graded again.
        reread=json.loads(Path(output_path).read_text())
        if not base.checked(data,reread) or reread['placements'][:len(incumbent['placements'])]!=incumbent['placements']:
            atomic(output_path,incumbent);event['reason']='readback_rejected';break
        incumbent=reread;n+=1;event.update(accepted=True,n=n)
    assert incumbent['placements'][:len(original['placements'])]==original['placements']
    return incumbent,dict(events=events,elapsed=time.perf_counter()-start,added_kits=n-original_n,old_fixed=True)
