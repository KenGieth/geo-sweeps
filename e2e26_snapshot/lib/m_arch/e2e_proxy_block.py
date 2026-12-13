"""Native proxy block, original-piece unpack and a bounded raw-piece refinement."""
import json,math,time
from pathlib import Path
import stable_blocks as stable
import e2e_pairs as pairs
b=stable.b


def certify(data,result,k):
    items,width,height=b.st.tile_from_result(data,result)
    if height>data['W']+1e-6:return None
    doc=b.st.warm_doc(data,items,k)
    wide=dict(data,L=math.ceil(max(float(data['L']),width+1)))
    out=b.to_output(wide,doc);verdict=b.judge(wide,out)
    if not verdict['valid'] or verdict['n']!=k or not b.safety.margin_audit(wide,out)['margin_ok']:return None
    return dict(k=k,length=width,items=items,_doc=doc)


def padded_warm(data,block):
    # jagua2.0.0 inflates each item and deflates the strip by SEP/2.
    # Expanding the INTERNAL strip by2SEP, then shifting bySEP, permits the
    # contest's zero wall gap. All returned original pieces are checked again.
    doc=json.loads(json.dumps(block['_doc']))
    doc['strip_height']=float(data['W'])+2*b.SEP
    doc['solution']['strip_width']=float(block['length'])+2*b.SEP
    for item in doc['solution']['layout']['placed_items']:
        tr=item['transformation']['translation'];tr[0]+=b.SEP;tr[1]+=b.SEP
    return doc


def make_block(data,plan,k,seconds,seed,folder,attempts=None,executable=None,cli_options=(),refine=True):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
    (folder/'block_contract.json').write_text(json.dumps(dict(k=k,seed=seed,original_piece_counts=True)))
    (folder/'proxy_plan.json').write_text(json.dumps(plan))
    event=dict(k=k,seed=seed,folder=folder.name,kept=False,proxy=True)
    if attempts is not None:attempts.append(event)
    start=time.perf_counter();deadline=start+seconds
    cold_seconds=seconds-6 if refine else seconds
    if cold_seconds<4:event['reason']='short_budget';return None
    result,info=stable.run_minimise(b.sw.instance_doc(plan['data'],k),folder/'cold',cold_seconds,seed,
                                  workers=3,executable=executable,cli_options=cli_options)
    event['cold']=info;result=b.st.unnest(result)
    if not result:event['reason']='no_native_output';return None
    expanded=pairs.expand_items(data,plan,result['solution']['layout']['placed_items'])
    best=certify(data,dict(solution=dict(layout=dict(placed_items=expanded))),k)
    if not best:event['reason']='unpacked_certification';return None
    event['cold_length']=best['length']
    remaining=min(5.,deadline-time.perf_counter()-1)
    if refine and remaining>=4:
        raw,raw_info=stable.run_minimise(padded_warm(data,best),folder/'raw_refine',remaining,seed+10000,
                                       workers=3,executable=executable,cli_options=cli_options)
        event['raw_refine']=raw_info;raw=b.st.unnest(raw)
        if raw:
            refined=certify(data,raw,k)
            if refined and refined['length']<best['length']:best=refined;event['refinement_kept']=True
    (folder/'certified_raw.json').write_text(json.dumps(best['_doc']))
    event.update(kept=True,length=best['length'],elapsed=time.perf_counter()-start,mm_per_kit=best['length']/k)
    return best
