"""MRR normalization / optional pairing, with a per-block unpaired alternative."""
import argparse,json,time
from pathlib import Path
import e2e_pairs as pairs
import e2e_proxy_block as proxy
import e2e_tuned_pipeline as base
ROOT=Path(__file__).resolve().parents[2]


def _solve(data,budget=105,seed=42,workdir=None,mode='pairs',use_tuned=False):
    if mode not in ['mrr','pairs']:raise ValueError('Unknown geometry mode')
    start=time.perf_counter();folder=Path(workdir or 'work');folder.mkdir(parents=True,exist_ok=True)
    mrr=pairs.build_proxy_plan(data,paired=False)
    paired=pairs.build_proxy_plan(data,seconds=min(8,budget*.08),paired=True) if mode=='pairs' else None
    (folder/'mrr_plan.json').write_text(json.dumps(mrr))
    if paired:(folder/'paired_plan.json').write_text(json.dumps(paired))
    previous=base.stable.make_block;events=[]
    executable=ROOT/('e2e26/tuned-native/sparrow_tuned_plain' if use_tuned else 'budget31v2/native/sparrow_deadline')
    options=['--tune-file',str(ROOT/'e2e26/tune_configs/selected.json')] if use_tuned else []
    def make(data,k,seconds,block_seed,path,attempts=None,**kwargs):
        path=Path(path);path.mkdir(parents=True,exist_ok=False)
        (path/'block_contract.json').write_text(json.dumps(dict(k=k,seed=block_seed,original_piece_counts=True)))
        dual=bool(paired and paired['metrics']['paired_piece_count'])
        before=time.perf_counter();arms=[];choices=[]
        for name,plan,allocated in [('mrr',mrr,seconds/2 if dual else seconds)]+([('pairs',paired,seconds/2)] if dual else []):
            local=[]
            try:
                value=proxy.make_block(data,plan,k,allocated,block_seed,path/name,attempts=local,
                    executable=executable,cli_options=options,refine=name=='pairs')
                arms.append(dict(arm=name,attempts=local,length=value['length'] if value else None))
                if value:choices.append((value['length'],name,value))
            except Exception as error:arms.append(dict(arm=name,error=str(error)))
        event=dict(k=k,seed=block_seed,folder=path.name,kept=bool(choices),arms=arms,seconds=time.perf_counter()-before)
        if attempts is not None:attempts.append(event)
        events.append(event)
        if not choices:return None
        _,name,best=min(choices,key=lambda q:(q[0],q[1]))
        (path/'certified_raw.json').write_text(json.dumps(best['_doc']))
        event.update(length=best['length'],selected_arm=name,mm_per_kit=best['length']/k)
        return best
    try:
        base.stable.make_block=make
        out,meta=base.solve(data,budget-(time.perf_counter()-start),seed,folder/'solver')
    finally:base.stable.make_block=previous
    meta['elapsed']=time.perf_counter()-start
    log=meta.setdefault('log',{})
    log.update(geometry_mode=mode,geometry_mrr=mrr['metrics'],geometry_pair=paired['metrics'] if paired else None,
        geometry_arms=events,parameter_setting='confirmed6changes' if use_tuned else 'upstream defaults;deadlinefix')
    return out,meta


def solve(data,budget=105,seed=42,workdir=None,mode='pairs',use_tuned=False):
    start=time.perf_counter()
    try:return _solve(data,budget,seed,workdir,mode,use_tuned)
    except Exception as error:
        remaining=budget-(time.perf_counter()-start)-1
        out={'placements':[]}
        if remaining>=3:
            try:
                out,_=base.default.solve(data,profile='gap102',budget=min(105,remaining),seed=seed,
                    workdir=Path(workdir or 'work')/'geometry_error_fallback',threads=3,rot_mode='hybrid')
            except Exception:out={'placements':[]}
        if not base.b.judge(data,out)['valid'] or not base.b.safety.margin_audit(data,out)['margin_ok']:out={'placements':[]}
        return out,dict(base.b.judge(data,out),source='timed_default_geometry_error',error=str(error),
            margin=base.b.safety.margin_audit(data,out),elapsed=time.perf_counter()-start,log={'geometry_mode':mode})


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=105);p.add_argument('--seed',type=int,default=42)
    p.add_argument('--mode',choices=['mrr','pairs'],default='pairs')
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    config=ROOT/'e2e26/GEOM_CONFIG.json';settings=json.loads(config.read_text()) if config.exists() else {}
    result,meta=solve(json.loads(Path(a.input).read_text(encoding='utf-8-sig')),a.budget,a.seed,out.parent/'work',a.mode,settings.get('use_tuned',False))
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
