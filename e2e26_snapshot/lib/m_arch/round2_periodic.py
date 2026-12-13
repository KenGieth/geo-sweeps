"""Own m=2/3 repeated-strip portfolio, bounded to three physical CPU slots.

One CPU constructs repeated strips while the retained block pipeline uses the
other two. Both are fresh child processes. No training or competitor code.
"""
import argparse,concurrent.futures,json,math,sys,time
from pathlib import Path
import psutil
import e2e_solver as base
import stable_blocks as stable
from e2e_proxy_block import certify
from benchmark_fair import run_process
b=base.b;ROOT=Path(__file__).resolve().parents[2]


def repeat(data,block,m,gap):
    if m not in (2,3):raise ValueError('Only m2/3 preregistered')
    if m*block['k']>math.floor(data['L']*data['W']/b.core.kit_area(data)):return None
    if m*block['length']+(m-1)*gap>data['L']+1e-6:return None
    items=[]
    for j in range(m):
        dx=j*(block['length']+gap)
        for item in block['items']:
            tr=item['transformation']
            items.append(dict(item_id=item['item_id'],transformation=dict(rotation=tr['rotation'],
                translation=[tr['translation'][0]+dx,tr['translation'][1]])))
    doc=b.st.warm_doc(data,items,m*block['k']);output=b.to_output(data,doc)
    return (output,doc) if base.checked(data,output) and b.judge(data,output)['n']==m*block['k'] else None


def periodic(data,budget,seed,folder,density=.9,gap=1.021):
    start=time.perf_counter();deadline=start+budget;folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    ub=math.floor(data['L']*data['W']/b.core.kit_area(data));events=[];best=None;bestdoc=None
    old=b.SEP,b.sw.SEP,b.sw.EXE
    try:
        b.SEP=b.sw.SEP=gap
        if not base.has_avx2():b.sw.EXE=ROOT/'budget31v2/native/sparrow_deadline'
        for index,m in enumerate((2,3)):
            k=max(1,math.floor(ub*density/m));width=(data['L']-(m-1)*gap)/m
            event=dict(m=m,k=k,seed=seed,strip_limit=width,area_upper_bound=ub,kept=False);events.append(event)
            if m*k>ub:event['skip']='area_bound';continue
            seconds=min(24.,(deadline-time.perf_counter()-15)/(2-index))
            if seconds<4:event['skip']='deadline';continue
            result,info=stable.run_minimise(b.sw.instance_doc(data,k),folder/f'm{m}',seconds,seed,workers=1)
            event['native']=info;result=b.st.unnest(result)
            block=certify(data,result,k) if result else None
            if not block:event['skip']='uncertified';continue
            event.update(mm_per_kit=block['length']/k,tile_width=block['length'])
            if block['length']>width+1e-6:event['skip']='strip_does_not_fit';continue
            candidate=repeat(data,block,m,gap)
            if candidate:
                out,doc=candidate;event.update(kept=True,n=m*k)
                if best is None or b.judge(data,out)['n']>b.judge(data,best)['n']:best,bestdoc=out,doc
        grow=[]
        while bestdoc is not None and deadline-time.perf_counter()>10:
            target=b.judge(data,best)['n']+1
            if target>ub:break
            warm=b.sw.append_kit(data,bestdoc)
            remaining=deadline-time.perf_counter()-4
            result,info=b.sw.run_cli(warm,folder/f'tail{len(grow)}',max(4,int(remaining)-3),seed+100+len(grow),float(data['L']),1,.002)
            result=b.st.unnest(result);event=dict(target=target,native=info,kept=False);grow.append(event)
            if not result:break
            out=b.to_output(data,result)
            if not base.checked(data,out) or b.judge(data,out)['n']!=target:break
            best,bestdoc=out,result;event['kept']=True
        if best is None:best=dict(placements=[])
        return best,dict(periodic_events=events,tail=grow,elapsed=time.perf_counter()-start,
            source='own_periodic_strip',density=density,construction_gap=gap)
    finally:b.SEP,b.sw.SEP,b.sw.EXE=old


def solve(data,inp,dest,budget=120,seed=42,density=.9):
    if budget!=120:raise ValueError('This research portfolio is qualified only for the120s contest budget')
    start=time.perf_counter();cpus=sorted(psutil.Process().cpu_affinity());assert len(cpus)==3
    config=json.loads((ROOT/'e2e26/round2/BASE.json').read_text())
    gap=config.get('gap') or 1.021
    if gap!=1.021:
        from round2_gap import circular
        if circular(data):gap=1.01
    folder=dest.parent/'arms';folder.mkdir();tasks=[]
    for arm,assigned,seconds in [('block',cpus[:2],107),('periodic',cpus[2:],100)]:
        sub=folder/arm;sub.mkdir();out=sub/'output.json'
        if arm=='block':
            command=[sys.executable,str(ROOT/config['script']),'--input',str(inp),'--output',str(out),
                '--budget',str(budget),'--seed',str(seed),*config.get('args',[])]
        else:
            command=[sys.executable,str(Path(__file__).resolve()),'--input',str(inp),'--output',str(out),
                '--budget','97','--seed',str(seed),'--density',str(density),'--arm','periodic','--gap',str(gap)]
        tasks.append((arm,assigned,seconds,command,out,sub/'process.log'))
    def run(task):
        arm,assigned,seconds,command,out,log=task
        execution=run_process(command,seconds,assigned,log)
        try:output=json.loads(out.read_text());metric=json.loads(out.with_suffix('.metrics.json').read_text())
        except (OSError,ValueError):output=dict(placements=[]);metric={}
        safe=execution['status']=='OK' and base.checked(data,output) and bool(output.get('placements'))
        return dict(arm=arm,cpus=assigned,execution=execution,safe=safe,metric=metric),output
    with concurrent.futures.ThreadPoolExecutor(2) as pool:results=list(pool.map(run,tasks))
    valid=[(b.judge(data,out)['n'],out,meta['arm']) for meta,out in results if meta['safe']]
    if valid:_,output,selected=max(valid,key=lambda item:item[0])
    else:output=base.minimum(data);selected='checked_minimum'
    before=output
    output,jitter=b.safety.micro_jitter(data,output,seed,deadline=start+108)
    if not base.checked(data,output):output=before
    return output,dict(source=selected,arms=[meta for meta,_ in results],jitter=jitter,
        elapsed=time.perf_counter()-start,default_promoted=False,parallel_cpu_partition=[2,1],density=density)


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--density',type=float,choices=[.9,.82],default=.9)
    p.add_argument('--arm',choices=['portfolio','periodic'],default='portfolio');p.add_argument('--gap',type=float,default=1.021)
    a=p.parse_args();dest=Path(a.output);dest.parent.mkdir(parents=True,exist_ok=True);inp=Path(a.input)
    data=json.loads(inp.read_text(encoding='utf-8-sig'))
    if a.arm=='periodic':output,meta=periodic(data,a.budget,a.seed,dest.parent/'work',a.density,a.gap)
    else:output,meta=solve(data,inp,dest,a.budget,a.seed,a.density)
    meta.update(b.judge(data,output),margin=b.safety.margin_audit(data,output))
    dest.write_text(json.dumps(output,allow_nan=False),encoding='utf8')
    dest.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
