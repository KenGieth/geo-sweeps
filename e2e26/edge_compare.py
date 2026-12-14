"""Synthetic robustness measurement only. Never imports or patches third-party code."""
import argparse,hashlib,json,os,platform,shlex,signal,subprocess,sys,tarfile,threading,time
from pathlib import Path
import psutil

ROOT=Path(__file__).resolve().parents[1]
PAYLOAD=ROOT/'edge_payload'
RESEARCH=PAYLOAD/'own'
sys.path.insert(0,str(RESEARCH/'IT_Hackathon_2026_CHECKER_20261210'))
from checker import check_files,parse_instance

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf8'))
def write(p,x):Path(p).write_text(json.dumps(x,indent=2,allow_nan=False),encoding='utf8')

def grade(inp,out):
    verdict=check_files(inp,out)
    return {k:verdict[k] for k in ['valid','n','WA','placement_count','max_rigid_residual_mm','errors']}

def stop(process):
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    process.wait(timeout=5)

def emulate_native(paths,out):
    """Wrap build artifacts only, not solver sources or tracked Minh files."""
    probe=out/'cpuid.c';probe.write_text('#include <cpuid.h>\n#include <stdio.h>\nint main(){unsigned a,b,c,d,m,x,y;__cpuid(0,m,b,c,d);__cpuid(1,a,b,c,d);x=(c>>28)&1;y=0;if(m>=7){__cpuid_count(7,0,a,b,c,d);y=(b>>5)&1;}printf("%u %u\\n",x,y);}\n')
    subprocess.run(['cc','-O0','-march=x86-64',str(probe),'-o',str(out/'cpuid')],check=True,capture_output=True)
    cpuid=subprocess.check_output(['qemu-x86_64','-cpu','Nehalem',str(out/'cpuid')],text=True).strip()
    assert cpuid=='0 0'
    wrapped=[];audit=out/'native_isa.log';stderr=out/'native_isa.stderr'
    for path in paths:
        if not path.exists():continue
        original=path.with_name(path.name+'.qa-original')
        path.rename(original)
        path.write_text('#!/bin/sh\nprintf "START %s\\n" '+shlex.quote(str(path))+' >> '+shlex.quote(str(audit))+'\nqemu-x86_64 -cpu Nehalem '+shlex.quote(str(original))+' "$@" 2>> '+shlex.quote(str(stderr))+'\nqa_rc=$?\nprintf "EXIT %s\\n" "$qa_rc" >> '+shlex.quote(str(audit))+'\nexit "$qa_rc"\n')
        path.chmod(0o755);wrapped.append(dict(path=str(path),elf_sha256=sha(original)))
    return dict(native_only=True,host_python_emulated=False,cpu_model='Nehalem',cpuid_AVX=0,cpuid_AVX2=0,wrapped=wrapped)

def run_one(command,cwd,env,budget,cpus,inp,folder,cutoff):
    output=folder/'output.json';seen=[];done=threading.Event();start=time.perf_counter()
    def observe():
        previous=None
        while not done.is_set():
            try:
                raw=output.read_bytes();digest=hashlib.sha256(raw).hexdigest()
                if digest!=previous:
                    previous=digest
                    try:json.loads(raw);parse_ok=True
                    except (ValueError,UnicodeError):parse_ok=False
                    item=dict(seconds=time.perf_counter()-start,bytes=len(raw),sha256=digest,json_parse_ok=parse_ok)
                    seen.append(item)
                    if parse_ok and not (folder/'first_observed.json').exists():(folder/'first_observed.json').write_bytes(raw)
            except OSError:pass
            done.wait(.05)
    watcher=threading.Thread(target=observe,daemon=True);watcher.start()
    # Affinity is installed before exec, so even startup and descendants share it.
    launch=['taskset','-c',','.join(map(str,cpus)),*command]
    with (folder/'process.log').open('w',encoding='utf8') as log:
        process=subprocess.Popen(launch,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        timed_out=False
        try:process.wait(timeout=max(.001,cutoff-(time.perf_counter()-start)))
        except subprocess.TimeoutExpired:timed_out=True;stop(process)
    wall=time.perf_counter()-start;done.set();watcher.join(timeout=2)
    # Stop only descendants in this launch's process group, including stray native workers.
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    verdict=grade(inp,output)
    first=grade(inp,folder/'first_observed.json') if (folder/'first_observed.json').exists() else None
    return dict(command=command,execution=dict(status='TIMEOUT' if timed_out else ('OK' if process.returncode==0 else 'CRASH_OR_ERROR'),returncode=process.returncode,wall_seconds=wall,budget_seconds=budget,hard_cutoff_seconds=cutoff,cpus=cpus),
        **verdict,output_present=output.exists(),output_sha256=sha(output) if output.exists() else None,
        observations=seen,first_observed_verdict=first,first_output_seconds=seen[0]['seconds'] if seen else None)

def worker(index,budget):
    plan=read(PAYLOAD/'PLAN.json');case=plan['cases'][index]
    for name,digest in plan['own_manifest'].items():assert sha(RESEARCH/name)==digest,name
    inp=PAYLOAD/'inputs'/case['file'];assert sha(inp)==case['input_sha256']
    minh=Path(os.environ['MINH_DIR']);build=read(ROOT/'minh_artifacts/receipt.json')
    assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=minh,text=True).strip()==build['commit']
    assert not subprocess.check_output(['git','diff','--name-only','HEAD'],cwd=minh)
    out=ROOT/'edge_out';out.mkdir();cpus=sorted(psutil.Process().cpu_affinity())[:case['cpus']];assert len(cpus)==case['cpus']
    (out/'input.json').write_bytes(inp.read_bytes());write(out/'build_receipt.json',build)
    native=RESEARCH/'IT_Hackathon_2026_PS_WARM_20261210/bin'
    for path in native.iterdir():path.chmod(0o755)
    isa=None
    if case.get('force_no_avx2'):
        paths=list(native.iterdir())+[minh/'engines/sparrow/target/release/sparrow',minh/'engines/sparrow/target-v3/release/sparrow']
        isa=emulate_native(paths,out)
    names=['own','minh'];names=names[index%2:]+names[:index%2];rows=[]
    for name in names:
        folder=out/name;folder.mkdir();output=folder/'output.json'
        env={k:v for k,v in os.environ.items() if not k.startswith(('SPARROW_','PS_','ROUND4_')) and k!='PYTHONPATH'}
        if name=='own':
            env.update(PS_NATIVE_EXE=str(native/'rebuilt_irregular'),PS_WARM_EXE=str(native/'warm_runner'))
            command=[sys.executable,str(RESEARCH/'IT_Hackathon_2026_FINAL_20261213/solve.py'),'--input',str(inp),'--output',str(output),'--budget',str(budget),'--seed','42','--threads',str(case['cpus'])]
            cwd=folder
        else:
            command=[sys.executable,'-m','nest.solve_sparrow',str(inp),'-o',str(output),'--time',str(budget),'--threads',str(case['cpus'])]
            cwd=minh
        cutoff=115 if case.get('kill_launcher_at115') and budget==120 else budget
        before=(out/'native_isa.log').read_text() if (out/'native_isa.log').exists() else ''
        row=run_one(command,cwd,env,budget,cpus,inp,folder,cutoff)
        events=(out/'native_isa.log').read_text()[len(before):] if (out/'native_isa.log').exists() else ''
        if isa:row['native_ISA']=dict(isa,invocations=events.count('START '),exit_codes=[int(x.split()[-1]) for x in events.splitlines() if x.startswith('EXIT ')],coverage='native only; host /proc/cpuinfo and Python are unchanged; SIMD selection is not forced')
        row.update(case_id=case['id'],group=case['group'],method=name,input_sha256=case['input_sha256'],budget_seconds=budget,expected_empty=case.get('expect_empty',False),
            expected_count_ok=(row['n']==0 if case.get('expect_empty') else row['n']>=1),hostname=platform.node(),cpus=cpus,minh_commit=build['commit'],minh_build_returncode=build['returncode'],minh_build_receipt=build,checker_sha256=plan['checker_sha256'],own_default_sha256=plan['own_default_sha256'],plan_sha256=sha(PAYLOAD/'PLAN.json'),run_id=os.environ['GITHUB_RUN_ID'])
        row['passed']=row['execution']['status']=='OK' and row['valid'] and row['expected_count_ok']
        write(folder/'row.json',row);rows.append(row)
    # Author's tracked code must remain untouched, including in the ISA harness.
    assert not subprocess.check_output(['git','diff','--name-only','HEAD'],cwd=minh)
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    write(out/'manifest.json',{p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()})
    print('Paired synthetic robustness measurement archived; results encrypted.',flush=True)

def verify():
    plan=read(PAYLOAD/'PLAN.json');out=ROOT/'edge_verified';out.mkdir();rows=[]
    archives=sorted((ROOT/'edge-artifacts').glob('edge-case-*/evidence.enc'));assert len(archives)==22,len(archives)
    for archive in archives:
        dest=out/archive.parent.name;dest.mkdir();decoded=dest/'evidence.tar.gz'
        subprocess.run(['openssl','enc','-d','-aes-256-cbc','-pbkdf2','-iter','200000','-in',str(archive),'-out',str(decoded),'-pass','env:MVP_ARTIFACT_KEY'],check=True,capture_output=True)
        with tarfile.open(decoded) as tar:tar.extractall(dest,filter='data')
        folder=dest/'edge_out';manifest=read(folder/'manifest.json');assert all(sha(folder/k)==v for k,v in manifest.items())
        pair=[json.loads(x) for x in (folder/'rows.jsonl').read_text().splitlines()];assert len(pair)==2
        assert pair[0]['cpus']==pair[1]['cpus'] and pair[0]['hostname']==pair[1]['hostname']
        for row in pair:
            case=next(q for q in plan['cases'] if q['id']==row['case_id']);assert sha(folder/'input.json')==case['input_sha256']==row['input_sha256']
            assert row['checker_sha256']==plan['checker_sha256'] and row['plan_sha256']==sha(PAYLOAD/'PLAN.json')
            output=folder/row['method']/'output.json'
            assert (sha(output) if output.exists() else None)==row['output_sha256']
            score=grade(folder/'input.json',output)
            assert all(score[k]==row[k] for k in score if k!='errors')
            # A missing-file PARSE message contains an archive-specific path.
            assert [e['code'] for e in score['errors']]==[e['code'] for e in row['errors']]
            rows.append(row)
    assert len(rows)==44 and len({(r['case_id'],r['budget_seconds'],r['method']) for r in rows})==44
    assert len({r['minh_commit'] for r in rows})==1
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows));write(out/'receipt.json',dict(independently_rejudged=True,rows=44,inputs=11,budgets=[20,120],minh_commit=rows[0]['minh_commit'],solver_sources_modified=False))
    print('Independent verification completed; results encrypted.')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['worker','verify']);p.add_argument('--case',type=int);p.add_argument('--budget',type=int);a=p.parse_args()
    worker(a.case,a.budget) if a.action=='worker' else verify()
