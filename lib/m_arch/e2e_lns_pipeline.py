"""50% cold-block allocation; short target screen then bounded window repair.

All native searches share the original105s internal clock. Tuned constants,
SIMD and parallel cold-block scheduling remain disabled after rejection.
"""
import argparse,json,time
from pathlib import Path
import e2e_tuned_pipeline as base
import e2e_lns_hybrid as hybrid
b=base.b
ROOT=Path(__file__).resolve().parents[2]


def solve(data,budget=105,seed=42,workdir=None):
    previous_solve,previous_place=b.solve,b.place_blocks
    previous_make,previous_grow=base.stable.make_block,base.fixes.run_cli
    events=[]
    def blocks(*args,**kwargs):
        kwargs.update(executable=ROOT/'budget31v2/native/sparrow_deadline',cli_options=[])
        return previous_make(*args,**kwargs)
    def schedule(data,budget,seed,folder,**kwargs):
        return previous_solve(data,budget,seed,folder,block_share=.5,max_pieces=96)
    def place(data,seq,slide_deadline,**kwargs):
        return previous_place(data,seq,min(slide_deadline,time.perf_counter()+2),**kwargs)
    def grow(doc,folder,seconds,grow_seed,target,workers,shrink):
        result,meta=hybrid.repair(data,doc,seconds,grow_seed,folder,target)
        events.append(meta);return result,meta
    try:
        b.solve=schedule;b.place_blocks=place;base.stable.make_block=blocks;base.fixes.run_cli=grow
        output,meta=base.solve(data,budget,seed,workdir)
    finally:
        b.solve=previous_solve;b.place_blocks=previous_place
        base.stable.make_block=previous_make;base.fixes.run_cli=previous_grow
    meta.setdefault('log',{}).update(repair_mode='target_screen_then_windows',repair_events=events,
        block_share=.5,slide_seconds_cap=2,parameter_setting='upstream plain defaults;deadlinefix;no tuned parameters')
    return output,meta


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--budget',type=float,default=105);p.add_argument('--seed',type=int,default=42)
    a=p.parse_args();out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    result,meta=solve(json.loads(Path(a.input).read_text(encoding='utf-8-sig')),a.budget,a.seed,out.parent/'work')
    out.write_text(json.dumps(result,allow_nan=False));out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2))


if __name__=='__main__':main()
