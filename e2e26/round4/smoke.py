"""Explicit synthetic edgeQA only; no contest/locked input is loaded."""
import argparse,hashlib,json,math,os,subprocess,sys,threading,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'lib/m_check'),str(ROOT/'lib/m_arch'),str(ROOT/'e2e26')]
import psutil
from checker import check_files,parse_instance
from safety import margin_audit
from benchmark_fair import run_process
from lns_audit import repro_equal


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fixtures():
    rectangle=lambda w,h:dict(id='p',quantity=1,vertices=[[0,0],[w,0],[w,h],[0,h]])
    ordinary=dict(L=2037,W=871,pieces=[rectangle(73.25,42.125)])
    circles=dict(L=340,W=180,pieces=[dict(id='circle',quantity=2,radius=13.125),rectangle(27.123456789,19.987654321)])
    vertices=[[float((50 if j%2==0 else 20)*math.cos(2*math.pi*j/256)),float((50 if j%2==0 else 20)*math.sin(2*math.pi*j/256))] for j in range(256)]
    pieces=[dict(id='star'+str(i),quantity=1,vertices=vertices) for i in range(40)]
    provisional=dict(L=6000,W=1500,pieces=pieces);area=sum(p.area*p.quantity for p in parse_instance(provisional).pieces.values())
    heavy=dict(provisional,L=math.ceil(44.5*area/1500));assert math.floor(heavy['L']*heavy['W']/area)==44
    precision=dict(L=2037,W=871,pieces=[dict(id='precise',quantity=1,vertices=[[.123456789,.0023456789],[27.3333333333,.876543219],[18.777777777,25.3333333333],[-.099999999,9.8888888888]])])
    return [
        dict(id='dimensions_W_gt_L',group='1',data=dict(L=120,W=260,pieces=[rectangle(19.5,31.25)]),budget=20,cpus=3),
        dict(id='circles',group='2',data=circles,budget=20,cpus=3),
        dict(id='unplaceable',group='3',data=dict(L=200,W=80,pieces=[dict(id='too_wide',quantity=1,radius=50)]),budget=20,cpus=3,expect_empty=True),
        dict(id='40pieces_256vertices_UB44',group='4',data=heavy,budget=20,cpus=3,area_UB=44,pieces_per_kit=40,vertices_per_piece=256),
        dict(id='one_core',group='5',data=ordinary,budget=20,cpus=1),
        dict(id='two_cores_noAVX2_branch',group='5',data=ordinary,budget=20,cpus=2,force_no_avx2=True),
        dict(id='serialization_precision',group='6',data=precision,budget=20,cpus=3),
        dict(id='early_atomic_kill115',group='7',data=ordinary,budget=20,cpus=3,kill_launcher_at115=True)]


def grade(case,folder):
    inp=folder/'input.json';out=folder/'output.json';verdict=check_files(inp,out)
    try:audit=margin_audit(json.loads(inp.read_text()),json.loads(out.read_text()))
    except (OSError,ValueError):audit=dict(margin_ok=False)
    return dict(valid=verdict['valid'],n=verdict['n'],margin_ok=audit['margin_ok'],margin=audit,errors=verdict['errors'])


def worker(index):
    plan=json.loads((ROOT/'e2e26/round4/SMOKE_PLAN.json').read_text());case=fixtures()[index]
    for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():assert sha(ROOT/name)==digest
    out=ROOT/'smoke_out';out.mkdir();inp=out/'input.json';output=out/'output.json'
    inp.write_text(json.dumps(case['data'],allow_nan=False));available=sorted(psutil.Process().cpu_affinity());cpus=available[:case['cpus']]
    assert len(cpus)==case['cpus']
    os.environ.update(PS_NATIVE_EXE=str(ROOT/'lib/m_warm/bin/rebuilt_irregular'),SBLOCK_SHRINK='.002',
        SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
    if case.get('force_no_avx2'):os.environ['ROUND4_FORCE_NO_AVX2']='1'
    command=[sys.executable,str(ROOT/'lib/m_arch/round4_solver.py'),'--input',str(inp),'--output',str(output),
        '--budget',str(case['budget']),'--seed','42','--flags',json.dumps(plan['flags'],separators=(',',':'))]
    # This deliberately hung launcher runs the solver for20s,then only sleeps.
    # Killing the launcher at115s tests persistence without extending solverbudget.
    if case.get('kill_launcher_at115'):
        wrapper='import subprocess,sys,time;subprocess.run(sys.argv[1:],timeout=25);print("solver finished; launcher intentionally waiting",flush=True);time.sleep(180)'
        command=[sys.executable,'-c',wrapper,*command]
    start=time.perf_counter();seen=[];done=threading.Event()
    def monitor():
        while not done.is_set():
            if output.exists():
                seen.append(dict(first_seen_s=time.perf_counter()-start,**grade(case,out)));return
            done.wait(.025)
    thread=threading.Thread(target=monitor,daemon=True);thread.start()
    try:execution=run_process(command,115 if case.get('kill_launcher_at115') else case['budget'],cpus,out/'process.log')
    finally:done.set();thread.join(timeout=3)
    verdict=grade(case,out);expected=(verdict['n']==0) if case.get('expect_empty') else verdict['n']>=1
    process_ok=execution['status']=='OK' or (case.get('kill_launcher_at115') and execution['status']=='TIMEOUT')
    early_ok=bool(seen and seen[0]['valid'] and seen[0]['margin_ok'] and seen[0]['first_seen_s']<10)
    passed=process_ok and verdict['valid'] and verdict['margin_ok'] and expected and (not case.get('kill_launcher_at115') or early_ok)
    row=dict(case_id=case['id'],edge_group=case['group'],passed=bool(passed),execution=execution,**verdict,
        early_observation=seen[0] if seen else None,input_sha256=sha(inp),output_sha256=sha(output) if output.exists() else None,
        solver_budget_seconds=case['budget'],launcher_kill_seconds=115 if case.get('kill_launcher_at115') else None,
        noAVX2_simulated_branch=case.get('force_no_avx2',False),flags=plan['flags'],
        synthetic_only=True,source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'),repository=os.environ['GITHUB_REPOSITORY'],run_id=os.environ['GITHUB_RUN_ID'],
        fixture_properties={k:v for k,v in case.items() if k not in ['data']})
    (out/'row.json').write_text(json.dumps(row,indent=2));manifest={f.name:sha(f) for f in out.iterdir() if f.is_file()}
    (out/'manifest.json').write_text(json.dumps(manifest));print(json.dumps(row),flush=True)


def verify():
    import tarfile
    out=ROOT/'smoke_verified';out.mkdir();rows=[]
    for archive in sorted((ROOT/'smoke-artifacts').glob('smoke-*/smoke-evidence.tar.enc')):
        dest=out/archive.parent.name;dest.mkdir()
        decoded=dest/'decoded.tar.gz'
        subprocess.run(['openssl','enc','-d','-aes-256-cbc','-pbkdf2','-iter','200000','-in',str(archive),'-out',str(decoded),'-pass','env:MVP_ARTIFACT_KEY'],check=True,capture_output=True)
        with tarfile.open(decoded) as tar:tar.extractall(dest,filter='data')
        folder=dest/'smoke_out';manifest=json.loads((folder/'manifest.json').read_text())
        assert all(sha(folder/name)==digest for name,digest in manifest.items())
        row=json.loads((folder/'row.json').read_text());case=next(c for c in fixtures() if c['id']==row['case_id'])
        expected=grade(case,folder);assert all(repro_equal(row[k],v) for k,v in expected.items())
        assert sha(folder/'input.json')==row['input_sha256'] and sha(folder/'output.json')==row['output_sha256']
        assert repro_equal(json.loads((folder/'input.json').read_text()),case['data'])
        rows.append(row)
    plan=json.loads((ROOT/'e2e26/round4/SMOKE_PLAN.json').read_text())
    expected_ids={fixtures()[i]['id'] for i in plan.get('indices',range(len(fixtures())))}
    assert len(rows)==len(expected_ids) and {r['case_id'] for r in rows}==expected_ids
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    (out/'receipt.json').write_text(json.dumps(dict(independently_regraded=True,synthetic_only=True,rows=len(rows),all_passed=all(r['passed'] for r in rows))))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['worker','verify']);p.add_argument('--case',type=int);a=p.parse_args()
    if a.action=='worker':worker(a.case)
    else:verify()
