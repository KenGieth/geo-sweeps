"""Bounded guillotine windows: outside pieces fixed during each native repair.

After repair, a rigid suffix translation closes the newly created free space.
Only a complete original-piece layout passing the unchanged margin audit is kept.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json,math,time
from pathlib import Path
import numpy as np
import sblocks as b
import stable_blocks as stable


def bounds(data,items):
    result=[]
    for item in items:
        piece=data['pieces'][item['item_id']];tr=item['transformation']
        if 'radius' in piece:
            x,y=tr['translation'];r=piece['radius'];result.append((x-r,y-r,x+r,y+r))
        else:
            v=b.core.transform(piece['vertices'],tr['rotation'],tr['translation'])
            result.append((*v.min(axis=0),*v.max(axis=0)))
    return np.asarray(result,float)


def select_windows(data,items,limit=3):
    boxes=bounds(data,items);groups=[]
    for i in sorted(range(len(items)),key=lambda i:boxes[i,0]):
        if not groups or boxes[i,0]>groups[-1]['right']+1e-6:
            groups.append(dict(left=float(boxes[i,0]),right=float(boxes[i,2]),indices=[i]))
        else:
            groups[-1]['right']=max(groups[-1]['right'],float(boxes[i,2]));groups[-1]['indices'].append(i)
    areas=[math.pi*p['radius']**2 if 'radius' in p else b.Polygon(p['vertices']).area for p in data['pieces']]
    candidates=[]
    for start in range(len(groups)):
        ids=[]
        for end in range(start,len(groups)):
            ids+=groups[end]['indices'];span=groups[end]['right']-groups[start]['left']
            if span>1200:break
            if span<600 or len(ids)<2:continue
            area=sum(areas[items[i]['item_id']] for i in ids)
            left_ids=[i for g in groups[:start] for i in g['indices']]
            right_ids=[i for g in groups[end+1:] for i in g['indices']]
            candidates.append(dict(left=groups[start]['left'],right=groups[end]['right'],indices=list(ids),
                left_ids=left_ids,right_ids=right_ids,density=area/(span*data['W'])))
    chosen=[];used=set()
    for window in sorted(candidates,key=lambda w:(w['density'],w['left'])):
        if used.intersection(window['indices']):continue
        chosen.append(window);used.update(window['indices'])
        if len(chosen)==limit:break
    return sorted(chosen,key=lambda w:w['left'])


def repair(data,doc,seconds=35,seed=42,folder=None,executable=None,cli_options=()):
    start=time.perf_counter();deadline=start+seconds
    folder=Path(folder or 'window_work');folder.mkdir(parents=True,exist_ok=True)
    original=doc['solution']['layout']['placed_items'];initial=bounds(data,original)
    width_before=float(initial[:,2].max()-initial[:,0].min())
    target=min(Counter(i['item_id'] for i in original)[j]//p['quantity'] for j,p in enumerate(data['pieces']))
    windows=select_windows(data,original);events=[]
    def job(index,window):
        indices=window['indices'];counts=Counter(original[i]['item_id'] for i in indices);types=sorted(counts)
        sub=dict(L=data['L'],W=data['W'],pieces=[dict(data['pieces'][t],id=j,quantity=counts[t]) for j,t in enumerate(types)])
        mapping={t:i for i,t in enumerate(types)};payload=b.sw.instance_doc(sub,1)
        placed=[]
        for i in indices:
            old=original[i];tr=old['transformation'];x,y=tr['translation']
            placed.append(dict(item_id=mapping[old['item_id']],transformation=dict(rotation=tr['rotation'],
                translation=[x-window['left']+b.SEP,y+b.SEP])))
        payload['strip_height']=float(data['W'])+2*b.SEP
        payload['solution']=dict(strip_width=window['right']-window['left']+2*b.SEP,
            layout=dict(container_id=0,placed_items=placed,density=0),density=0,run_time_sec=0)
        remaining=deadline-time.perf_counter()-3
        if remaining<4:return None,dict(reason='short_budget')
        result,info=stable.run_minimise(payload,folder/f'window_{index}',remaining,seed+index,
                                      workers=1,executable=executable,cli_options=cli_options)
        result=b.st.unnest(result)
        if not result:return None,dict(native=info,reason='no_output')
        found=result['solution']['layout']['placed_items']
        if Counter(types[q['item_id']] for q in found)!=counts:return None,dict(native=info,reason='quantity')
        expanded=[dict(item_id=types[q['item_id']],transformation=q['transformation']) for q in found]
        local,width,height=b.st.tile_from_result(data,dict(solution=dict(layout=dict(placed_items=expanded))))
        if height>data['W']+1e-6:return None,dict(native=info,reason='height')
        return dict(items=local,width=width),dict(native=info,width=width,density=window['density'])
    results=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending=[pool.submit(job,i,w) for i,w in enumerate(windows)]
        for future in pending:
            try:results.append(future.result())
            except Exception as error:results.append((None,dict(error=str(error))))
    current=json.loads(json.dumps(original))
    for window,(candidate,event) in zip(windows,results):
        events.append(event)
        if not candidate:continue
        boxes=bounds(data,current);left=window['left_ids'];right=window['right_ids']
        x0=float(boxes[left,2].max()+b.SEP) if left else 0.
        right_start=float(boxes[right,0].min()) if right else float(boxes[:,2].max()+b.SEP)
        available=right_start-b.SEP-x0
        if candidate['width']>available+1e-6:continue
        by_type={}
        for i in window['indices']:by_type.setdefault(original[i]['item_id'],[]).append(i)
        for item in candidate['items']:
            i=by_type[item['item_id']].pop();tr=item['transformation'];x,y=tr['translation']
            current[i]=dict(item_id=item['item_id'],transformation=dict(rotation=tr['rotation'],translation=[x+x0,y]))
        delta=max(0.,right_start-(x0+candidate['width']+b.SEP))
        for i in right:current[i]['transformation']['translation'][0]-=delta
        event.update(applied=True,suffix_shift=delta)
    result=b.st.warm_doc(data,current,target)
    wide=dict(data,L=math.ceil(max(float(data['L']),width_before+1)))
    output=b.to_output(wide,result);verdict=b.judge(wide,output)
    valid=verdict['valid'] and verdict['n']==target and b.safety.margin_audit(wide,output)['margin_ok']
    after=bounds(data,current);width_after=float(after[:,2].max()-after[:,0].min())
    if not valid or width_after>width_before:
        result=doc;width_after=width_before
    return result,dict(valid=True,width_before=width_before,width_after=width_after,windows=events,
        selected_windows=len(windows),elapsed=time.perf_counter()-start,rejected_candidate=not valid)
