"""Paired compression of the same certified DEV n+1 seed; no kit tuning."""
from collections import Counter
import time
import sblocks as b
import budget31_fixes as fixes
import e2e_window_lns as lns
from e2e_proxy_block import certify


def output_width(data,output):
    pieces={p['id']:p for p in data['pieces']};boxes=[]
    for item in output['placements']:
        p=pieces[item['piece_id']]
        if 'radius' in p:
            x=item['center'][0];boxes.append((x-p['radius'],x+p['radius']))
        else:
            xs=[v[0] for v in item['vertices']];boxes.append((min(xs),max(xs)))
    return max(v[1] for v in boxes)-min(v[0] for v in boxes)


def solve(data,doc,method,seconds,seed,folder,target_width):
    start=time.perf_counter()
    original=doc['solution']['layout']['placed_items']
    if not original or not data['pieces']:raise ValueError('Uncertified seed')
    counts=Counter(p['item_id'] for p in original)
    n=min(counts[i]//p['quantity'] for i,p in enumerate(data['pieces']))
    initial=certify(data,doc,n)
    if not initial:raise ValueError('Uncertified seed')
    if method=='global':
        raw,info=fixes.run_cli(doc,folder,seconds,seed,target_width,3,.002)
    elif method=='windows':
        raw,info=lns.repair(data,doc,seconds,seed,folder)
    elif method=='hybrid':
        from e2e_lns_hybrid import repair
        raw,info=repair(data,doc,seconds,seed,folder,target_width)
    else:raise ValueError('Unknown probe method')
    candidate=certify(data,b.st.unnest(raw),n) if raw else None
    keep=bool(candidate and candidate['length']<=initial['length'])
    best=candidate if keep else initial
    output=b.to_output(data,best['_doc'])
    output,jitter=b.safety.micro_jitter(data,output,seed,deadline=start+seconds+1)
    valid=b.judge(data,output)['valid'] and b.safety.margin_audit(data,output)['margin_ok']
    if not valid:output=b.to_output(data,initial['_doc'])
    return output,dict(valid=True,width_before=initial['length'],width_after=output_width(data,output),
        n=n,method=method,native=info,native_candidate_kept=keep,jitter=jitter,
        elapsed=time.perf_counter()-start)
