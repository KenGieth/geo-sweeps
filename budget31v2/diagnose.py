"""Remote read-only geometry audit of the two historical warm starts and replays."""
import json
import math
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_arch')]
from analyze import decrypt,verify_manifest
import sblocks as b
from budget31_fixes import prepare_grow

dest=ROOT/'analysis/diagnostics';dest.mkdir(parents=True)
decrypt(ROOT/'native-diagnostic/old-artifact/evidence.tar.enc',dest/'old')
decrypt(ROOT/'native-diagnostic/replay/replay.tar.enc',dest/'replay')
raw=dest/'old/budget31_out';verify_manifest(raw)
data=json.loads((ROOT/'analysis/inputs/budget31_data/lt_chenh_kich_thuoc_040.json').read_text())
rows=[]
for seed in [42,314159]:
    work=raw/f'lt_chenh_kich_thuoc_040_{seed}_budget525/work'
    original=json.loads((work/'grow_0/input.json').read_text())
    blocks=[]
    for k in [1,2,3]:
        result=b.st.unnest(json.loads((work/f'block_{k}/output/final_kit.json').read_text()))
        items,w,h=b.st.tile_from_result(data,result)
        blocks.append(dict(k=k,items=items,length=w))
    seq=b.compose_exact(blocks,20)
    safe,warm=prepare_grow(data,seq,20)
    for name,doc in [('original_slid',original),('disjoint_boxes',safe),
                     ('deadline_output',b.st.unnest(json.loads((dest/f'replay/replay/{seed}_deadline/output/final_kit.json').read_text())))]:
        if doc is None:
            rows.append(dict(seed=seed,mode=name,invalid_warm=True));continue
        width=b.sw.extents(data,doc)
        wide=dict(data,L=math.ceil(max(data['L'],width+1)))
        out=b.to_output(wide,doc);verdict=b.judge(wide,out);audit=b.safety.margin_audit(wide,out)
        row=dict(seed=seed,mode=name,width=width,checker_valid=verdict['valid'],n=verdict['n'],
            errors=verdict['errors'][:5],margin=audit)
        rows.append(row)
(ROOT/'analysis/diagnostics.json').write_text(json.dumps(rows,indent=2))
print(json.dumps({'historical_geometry_audits':len(rows)}))
