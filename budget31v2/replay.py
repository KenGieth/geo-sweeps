"""Same two historical warm documents; paired old/patched inner deadline."""
import hashlib
import json
from pathlib import Path
import sys
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib/m_arch'),str(ROOT/'budget31')]
import sblocks as b
from analyze import decrypt,verify_manifest

psutil.Process().cpu_affinity(sorted(psutil.Process().cpu_affinity())[:3])
dest=ROOT/'replay';dest.mkdir()
decrypt(ROOT/'old-artifact/evidence.tar.enc',dest)
raw=dest/'budget31_out';verify_manifest(raw)
rows=[]
for seed in [42,314159]:
    work=raw/f'lt_chenh_kich_thuoc_040_{seed}_budget525/work'
    inp=work/'grow_0/input.json';doc=json.loads(inp.read_text())
    for method,binary in [('old',ROOT/'lib/m_rot/bin/sparrow_target'),('rebuilt_control',ROOT/'native/sparrow_reference'),('deadline',ROOT/'native/sparrow_deadline')]:
        b.sw.EXE=binary
        result,info=b.sw.run_cli(doc,dest/f'{seed}_{method}',38,seed+100,6000.,3,.002)
        result=b.st.unnest(result)
        row=dict(seed=seed,method=method,input_sha256=hashlib.sha256(inp.read_bytes()).hexdigest(),**info,
            output_exists=result is not None,width=result['solution']['strip_width'] if result else None)
        rows.append(row);print(json.dumps(row),flush=True)
(dest/'summary.json').write_text(json.dumps(rows,indent=2))
