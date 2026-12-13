"""Remote replay of lost k3 output and a full failing-case smoke, no tuning loop."""
import hashlib,json,os
from pathlib import Path
import sys
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_arch'),str(ROOT/'lib/m_check')]
from analyze import decrypt,verify_manifest
import stable_blocks as stable
from benchmark_fair import run_process
b=stable.b
dest=ROOT/'block_preflight';dest.mkdir()
decrypt(ROOT/'old-artifact/evidence.tar.enc',dest/'history')
raw=dest/'history/budget31_out';verify_manifest(raw,expected_rows=3)
work=raw/'lt_chenh_kich_thuoc_040_7_fixed525/work'
path=work/'block_3/input.json';doc=json.loads(path.read_text())
data_path=ROOT/'budget31_data/lt_chenh_kich_thuoc_040.json'
data=json.loads(data_path.read_text())
cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
psutil.Process().cpu_affinity(cpus)
old=b.run_minimise(doc,dest/'old_k3',13.78125,9)
new,info=stable.run_minimise(doc,dest/'stable_k3',13.78125,9)
rows=[]
for name,result in [('old',old),('stable',new)]:
    result=b.st.unnest(result)
    row=dict(method=name,output_exists=result is not None,input_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        seed=9,seconds=13.78125,cpus=cpus)
    if result:
        items,w,h=b.st.tile_from_result(data,result)
        row.update(length=w,height=h)
    if name=='stable':row.update(info)
    rows.append(row)
(dest/'replay.json').write_text(json.dumps(rows,indent=2))
print(json.dumps(rows),flush=True)
assert new is not None and not info['hard_killed'], 'Stable k3 result must survive'
folder=dest/'smoke';folder.mkdir()
cmd=[sys.executable,str(ROOT/'lib/m_arch/sblocks_budget_v3.py'),'--input',str(data_path),
    '--output',str(folder/'output.json'),'--budget','105','--seed','7']
execution=run_process(cmd,120,cpus,folder/'process.log')
meta=json.loads((folder/'output.metrics.json').read_text())
(dest/'smoke_receipt.json').write_text(json.dumps(dict(execution=execution,metrics=meta),indent=2))
assert execution['status']=='OK' and meta['source']!='default_on_error'
assert meta['valid'] and meta['margin']['margin_ok'] and meta['n']>=19, 'Must recover the five-kit failing case'
assert any(e['k']==3 and e['kept'] for e in meta['log']['block_attempts'])
print(json.dumps(dict(smoke_n=meta['n'],elapsed=execution['wall_seconds'],valid=True,margin_ok=True)),flush=True)
