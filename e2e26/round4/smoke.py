"""Explicit synthetic edgeQA only; no contest/locked input is loaded."""
import argparse,hashlib,json,math,os,shlex,shutil,subprocess,sys,threading,time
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
    circles=dict(L=340,W=180,pieces=[dict(id='circle',quantity=2,radius=13),rectangle(27.123456789,19.987654321)])
    vertices=[[float((50 if j%2==0 else 20)*math.cos(2*math.pi*j/256)),float((50 if j%2==0 else 20)*math.sin(2*math.pi*j/256))] for j in range(256)]
    pieces=[dict(id='star'+str(i),quantity=2,vertices=vertices) for i in range(20)]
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


def isa_shadow(out):
    """Test-only copy: execute native subprocesses under a CPU without AVX/AVX2.

    Original sources/checker/binaries remain byte-identical. Host Python geometry
    is not CPU-emulated; every repository native executable is wrapped explicitly.
    """
    root=ROOT/'isa_shadow';root.mkdir();wrapped=[];probes=[]
    audit=out/'qemu-invocations.log';stderr=out/'qemu-stderr.log'
    probe_source=out/'cpuid.c';probe_binary=out/'cpuid'
    probe_source.write_text('#include <cpuid.h>\n#include <stdio.h>\nint main(){unsigned a,b,c,d,avx=0,avx2=0,m;__cpuid(0,m,b,c,d);__cpuid(1,a,b,c,d);avx=(c>>28)&1;if(m>=7){__cpuid_count(7,0,a,b,c,d);avx2=(b>>5)&1;}printf("{\\"AVX\\":%u,\\"AVX2\\":%u}\\n",avx,avx2);return 0;}\n')
    subprocess.run(['cc','-O0','-march=x86-64',str(probe_source),'-o',str(probe_binary)],check=True,capture_output=True)
    cpuid=json.loads(subprocess.check_output(['/usr/bin/qemu-x86_64','-cpu','Nehalem',str(probe_binary)]));assert cpuid==dict(AVX=0,AVX2=0)
    (out/'cpuid.json').write_text(json.dumps(cpuid))
    for name in json.loads((ROOT/'e2e26/SOURCES.json').read_text()):
        if name.endswith('.enc'):continue
        source=ROOT/name;target=root/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
        with source.open('rb') as stream:elf=stream.read(4)==b'\x7fELF'
        if not elf or name.endswith('.so'):continue
        actual=target.with_name(target.name+'.original-elf');target.rename(actual)
        program=("#!/bin/sh\n"+
            "printf 'START %s %s\\n' "+shlex.quote(name)+" \"$$\" >> "+shlex.quote(str(audit))+"\n"+
            "/usr/bin/qemu-x86_64 -cpu Nehalem "+shlex.quote(str(actual))+" \"$@\" 2>> "+shlex.quote(str(stderr))+"\n"+
            "qa_code=$?\nprintf 'EXIT %s %s %s\\n' "+shlex.quote(name)+" \"$$\" \"$qa_code\" >> "+shlex.quote(str(audit))+"\nexit \"$qa_code\"\n")
        target.write_text(program);target.chmod(0o755);actual.chmod(0o755);wrapped.append(name)
    for name in ['budget31v2/native/sparrow_deadline']:
        completed=subprocess.run([str(root/name),'--help'],capture_output=True,text=True,timeout=8)
        probes.append(dict(binary=name,returncode=completed.returncode,help_stdout_sha256=hashlib.sha256(completed.stdout.encode()).hexdigest()))
    return root,dict(cpu_model='Nehalem',AVX=False,AVX2=False,method='qemu-user native subprocess emulation',
        host_python_emulated=False,cpuid=cpuid,wrapped_binaries=wrapped,startup_probes=probes,
        qemu_version=subprocess.check_output(['/usr/bin/qemu-x86_64','--version'],text=True).splitlines()[0])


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
    isa=None
    if case.get('force_no_avx2') and plan.get('qemu_native_ISA'):
        shadow,isa=isa_shadow(out);command[1]=str(shadow/'lib/m_arch/round4_solver.py')
        os.environ.update(PS_NATIVE_EXE=str(shadow/'lib/m_warm/bin/rebuilt_irregular'),
            SPARROW_BLOCK_EXE=str(shadow/'budget31v2/native/sparrow_deadline'),SPARROW_GROW_EXE=str(shadow/'budget31v2/native/sparrow_deadline'))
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
    if isa:
        # Original 20s short-budget solver intentionally skips expensive blocks
        # (budget-14s divided among4blocks <4s), so explicitly exercise both
        # native search engines within the remaining same-input20s allowance.
        import round4_solver as research
        research.b.sw.EXE=shadow/'budget31v2/native/sparrow_deadline'
        research.base.default.warm.native.EXE=shadow/'lib/m_warm/bin/rebuilt_irregular'
        checks={}
        for name in ['packingsolver','sparrow']:
            try:
                if name=='packingsolver':
                    native=research.base.default.warm.native
                    with research.b.safety.construction_gap(1.021,native,native.core):
                        candidate=research.base.default.warm.invoke(case['data'],1,2,42,out/'isa_ps','release')['output']
                else:
                    doc=research.b.run_minimise(research.b.sw.instance_doc(case['data'],1),out/'isa_sparrow',5,42,workers=2)
                    candidate=research.b.to_output(case['data'],doc) if doc else dict(placements=[])
                path=out/('isa_'+name+'_output.json');path.write_text(json.dumps(candidate,allow_nan=False))
                v=check_files(inp,path);a=margin_audit(case['data'],json.loads(path.read_text()))
                checks[name]=dict(valid=v['valid'],n=v['n'],margin_ok=a['margin_ok'],passed=v['valid'] and v['n']>=1 and a['margin_ok'])
            except Exception as error:checks[name]=dict(passed=False,error=str(error))
        isa['native_packing_checks']=checks;isa['same_input_execution_seconds']=time.perf_counter()-start
        events=(out/'qemu-invocations.log').read_text();errors=(out/'qemu-stderr.log').read_text()
        isa['invocation_starts']=events.count('START ');isa['pipeline_native_invocations']=isa['invocation_starts']-len(isa['startup_probes'])
        isa['no_illegal_instruction']=not any(x in errors.lower() for x in ['illegal instruction','signal 4','uncaught target signal']) and not any(line.split()[-1]=='132' for line in events.splitlines() if line.startswith('EXIT '))
        isa['passed']=all(p['returncode']==0 for p in isa['startup_probes']) and isa['pipeline_native_invocations']>0 and isa['no_illegal_instruction'] and all(c['passed'] for c in checks.values()) and isa['same_input_execution_seconds']<=20
    passed=process_ok and verdict['valid'] and verdict['margin_ok'] and expected and (not case.get('kill_launcher_at115') or early_ok) and (isa is None or isa['passed'])
    row=dict(case_id=case['id'],edge_group=case['group'],passed=bool(passed),execution=execution,**verdict,
        early_observation=seen[0] if seen else None,input_sha256=sha(inp),output_sha256=sha(output) if output.exists() else None,
        solver_budget_seconds=case['budget'],launcher_kill_seconds=115 if case.get('kill_launcher_at115') else None,
        noAVX2_simulated_branch=case.get('force_no_avx2',False) and isa is None,native_ISA_emulation=isa,flags=plan['flags'],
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
        if row.get('native_ISA_emulation'):
            isa=row['native_ISA_emulation'];assert json.loads((folder/'cpuid.json').read_text())==isa['cpuid']==dict(AVX=0,AVX2=0)
            events=(folder/'qemu-invocations.log').read_text();errors=(folder/'qemu-stderr.log').read_text().lower()
            assert events.count('START ')-len(isa['startup_probes'])==isa['pipeline_native_invocations']
            for name,check in isa['native_packing_checks'].items():
                path=folder/('isa_'+name+'_output.json')
                if path.exists():
                    v=check_files(folder/'input.json',path);a=margin_audit(case['data'],json.loads(path.read_text()))
                    assert check['valid']==v['valid'] and check['n']==v['n'] and check['margin_ok']==a['margin_ok']
                    assert check['passed']==(v['valid'] and v['n']>=1 and a['margin_ok'])
                else:assert not check['passed']
            no_illegal=not any(x in errors for x in ['illegal instruction','signal 4','uncaught target signal']) and not any(line.split()[-1]=='132' for line in events.splitlines() if line.startswith('EXIT '))
            assert isa['no_illegal_instruction']==no_illegal
            expected_isa=all(p['returncode']==0 for p in isa['startup_probes']) and isa['pipeline_native_invocations']>0 and no_illegal and all(c['passed'] for c in isa['native_packing_checks'].values()) and isa['same_input_execution_seconds']<=20
            assert isa['passed']==expected_isa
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
