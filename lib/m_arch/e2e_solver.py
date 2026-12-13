"""Selected research engine, paid original-default fallback, checked minimum.

The contest budget is120s; at most105s is requested internally, preserving
the existing110s acceptance ceiling and process/startup/output headroom.
"""
import argparse,json,math,time
from pathlib import Path
import sblocks as b
import solver_v2 as default
ROOT=Path(__file__).resolve().parents[2]


def has_avx2():
    path=Path('/proc/cpuinfo')
    return path.exists() and 'avx2' in path.read_text()


def checked(data,output):
    try:return b.judge(data,output)['valid'] and b.safety.margin_audit(data,output)['margin_ok']
    except (KeyError,ValueError,TypeError):return False


def minimum(data):
    # Construct only one kit, avoiding an unbounded full-instance optimization.
    old_gap,old_safe=b.core.GAP,b.core.SAFE_GAP
    try:
        b.core.GAP=b.core.SAFE_GAP=1.021
        for mode in (0,1):
            output=b.core.shelf_pack(data,1,mode)
            if output and checked(data,output):return output
    except Exception:pass
    finally:b.core.GAP,b.core.SAFE_GAP=old_gap,old_safe
    return dict(placements=[])


def solve(data,budget=120,seed=42,workdir=None,engine='control90'):
    if not math.isfinite(budget) or not 8<=budget<=120:raise ValueError('Budget must be in [8,120]')
    if engine not in ['control90','paired','windows']:raise ValueError('Unselected engine')
    start=time.perf_counter();total=min(105.,budget-1);deadline=start+total
    folder=Path(workdir or 'work');folder.mkdir(parents=True,exist_ok=True)
    meta=dict(engine=engine,default_promoted=False,requested_budget=budget,internal_budget=total)
    previous=b.sw.EXE;plain=not has_avx2();meta['no_avx2_plain_fallback']=plain
    try:
        if plain:b.sw.EXE=ROOT/'budget31v2/native/sparrow_deadline'
        if engine=='control90':
            output,info=b.solve(data,total,seed,folder/'engine',block_share=.9,max_pieces=96)
        elif engine=='paired':
            from e2e_geometry_pipeline import solve as selected
            output,info=selected(data,total,seed,folder/'engine',mode='pairs',use_tuned=False)
        else:
            from e2e_lns_pipeline import solve as selected
            output,info=selected(data,total,seed,folder/'engine')
        meta['engine_meta']=info;meta['source']='selected_engine'
    except Exception as error:
        output=dict(placements=[]);meta.update(engine_error=str(error),source='engine_failed')
    finally:b.sw.EXE=previous
    if not checked(data,output) or not output.get('placements'):
        remaining=deadline-time.perf_counter()-1
        if remaining>5:
            try:
                output,info=default.solve(data,profile='gap102',budget=remaining,seed=seed,
                    workdir=folder/'default_fallback',threads=3,rot_mode='hybrid')
                meta.update(source='timed_original_default',fallback_meta=info)
            except Exception as error:meta['fallback_error']=str(error)
        if not checked(data,output) or not output.get('placements'):
            output=minimum(data);meta['source']='checked_minimum'
    if not checked(data,output):output=dict(placements=[]);meta['source']='checked_empty'
    before=output
    try:output,jitter=b.safety.micro_jitter(data,output,seed,deadline=deadline-.2)
    except Exception as error:output=before;jitter=dict(error=str(error))
    if not checked(data,output):output=before
    meta.update(jitter=jitter,elapsed=time.perf_counter()-start)
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=120);p.add_argument('--seed',type=int,default=42)
    a=p.parse_args();output=Path(a.output);output.parent.mkdir(parents=True,exist_ok=True)
    path=ROOT/'e2e26/RETAINED.json';config=json.loads(path.read_text()) if path.exists() else dict(engine='control90')
    data=json.loads(Path(a.input).read_text(encoding='utf-8-sig'))
    result,meta=solve(data,a.budget,a.seed,output.parent/'work',config['engine'])
    meta.update(b.judge(data,result),margin=b.safety.margin_audit(data,result))
    output.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    output.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
