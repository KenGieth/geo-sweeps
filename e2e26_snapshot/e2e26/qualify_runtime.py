"""Generated integration fixtures only; never competition or locked inputs."""
import argparse,json,os,sys,time
from pathlib import Path
import psutil
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'lib/m_arch'),str(ROOT/'budget31')]
os.environ.update(PS_NATIVE_EXE=str(ROOT/'lib/m_warm/bin/rebuilt_irregular'),SBLOCK_SHRINK='.002',
    SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
from analyze import sha
import e2e_solver as solver


def main():
    p=argparse.ArgumentParser();p.add_argument('--case',type=int,required=True);a=p.parse_args()
    for path,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():assert sha(ROOT/path)==digest
    cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3;psutil.Process().cpu_affinity(cpus)
    names=['one_piece','circles','many_small_pieces','plain_without_avx2_route','native_termination']
    square=lambda size:[[0,0],[size,0],[size,size],[0,size]]
    data=dict(L=600,W=300,pieces=[dict(id='a',quantity=1,vertices=square(80))])
    if a.case==1:data['pieces']=[dict(id='c',quantity=2,radius=60)]
    if a.case==2:data=dict(L=400,W=200,pieces=[dict(id=f'p{i}',quantity=13,vertices=square(10+i)) for i in range(3)])
    solver.b.safety.parse_instance(data)  # Reject a bad integration fixture before any search.
    if a.case==3:solver.has_avx2=lambda:False
    if a.case==4:
        def terminated(*args,**kwargs):raise RuntimeError('Injected native process termination')
        solver.b.run_minimise=terminated
        import stable_blocks
        stable_blocks.run_minimise=terminated
    folder=ROOT/'qualification'/names[a.case];folder.mkdir(parents=True,exist_ok=True)
    inp=folder/'input.json';out=folder/'output.json';inp.write_text(json.dumps(data))
    sys.argv=['solve_next.py','--input',str(inp),'--output',str(out),'--budget','70','--seed','42']
    start=time.perf_counter();solver.main();wall=time.perf_counter()-start
    output=json.loads(out.read_text());verdict=solver.b.judge(data,output);margin=solver.b.safety.margin_audit(data,output)
    assert verdict['valid'] and verdict['n']>=1 and margin['margin_ok'] and wall<=80
    meta=json.loads(out.with_suffix('.metrics.json').read_text())
    if a.case==3:assert meta['no_avx2_plain_fallback']
    if a.case==4:assert meta['source'] in ['timed_original_default','checked_minimum','selected_engine']
    receipt=dict(fixture=names[a.case],valid=True,n=verdict['n'],margin=margin,wall=wall,cpus=cpus,
        no_avx2_is_route_injection_not_non_avx_hardware=True,native_failure_is_injected=True,
        source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))
    (folder/'receipt.json').write_text(json.dumps(receipt,indent=2));print(json.dumps(receipt))


if __name__=='__main__':main()
