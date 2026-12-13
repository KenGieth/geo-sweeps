"""One 40-second cold block probe, not a full contest solver."""
import argparse,json,math
from pathlib import Path
import stable_blocks as stable
b=stable.b


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',required=True);p.add_argument('--output',required=True)
    p.add_argument('--k',type=int,required=True);p.add_argument('--seed',type=int,required=True)
    p.add_argument('--binary',required=True);p.add_argument('--settings');p.add_argument('--budget',type=float,default=40)
    a=p.parse_args();assert 4<=a.budget<=60 and a.k>=1
    inp=Path(a.input);out=Path(a.output);out.parent.mkdir(parents=True,exist_ok=True)
    data=json.loads(inp.read_text(encoding='utf-8-sig'));attempts=[]
    options=['--tune-file',a.settings] if a.settings else []
    block=stable.make_block(data,a.k,a.budget,a.seed,out.parent/'work'/f'block_{a.k}',
                            attempts=attempts,workers=3,executable=a.binary,cli_options=options)
    log=dict(blocks=[dict(k=a.k,length=block['length'])] if block else [],block_attempts=attempts)
    if block:
        wide=dict(data,L=math.ceil(max(float(data['L']),block['length']+1)))
        result=b.to_output(wide,b.st.warm_doc(data,block['items'],a.k));verdict=b.judge(wide,result)
        meta=dict(verdict,retained=True,mm_per_kit=block['length']/a.k,log=log,wide_instance_L=wide['L'])
    else:result={'placements':[]};meta=dict(retained=False,mm_per_kit=None,log=log)
    out.write_text(json.dumps(result,allow_nan=False),encoding='utf8')
    out.with_suffix('.metrics.json').write_text(json.dumps(meta,indent=2),encoding='utf8')


if __name__=='__main__':main()
