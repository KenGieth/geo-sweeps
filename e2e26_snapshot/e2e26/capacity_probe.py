"""Data-key/source/CPU preflight only; no solver or native process execution."""
import hashlib,json,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():assert sha(ROOT/name)==digest
cases=json.loads((ROOT/'e2e26/DEV40.json').read_text())['cases']
for c in cases:assert sha(ROOT/'e2e26_data'/c['file'])==c['input_sha256']
cpus=sorted(os.sched_getaffinity(0));assert len(cpus)>=3
result=dict(repository=os.environ['GITHUB_REPOSITORY'],run_id=os.environ['GITHUB_RUN_ID'],data_key_valid=True,
    verified_dev_inputs=len(cases),available_cpus=len(cpus),avx2='avx2' in Path('/proc/cpuinfo').read_text(),
    source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'),solver_executed=False,locked_inputs_opened=False)
(ROOT/'capacity.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
