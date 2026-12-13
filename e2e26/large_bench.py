"""Fixed plans for large E2E audit; locked runs require a frozen commit.

Only final layouts, metadata and process logs enter evidence archives. Native
working directories and third-party source stay outside those archives.
"""
import argparse,json,math,os,platform,shutil,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_check'),str(ROOT/'lib/m_arch')]
from analyze import sha,decrypt,verify_manifest
from benchmark_fair import run_process,scored_verdict
from checker import check_files,parse_instance
from safety import margin_audit
from lns_audit import repro_equal
import psutil


def partition(cases,shard,nshards=3):return [c for i,c in enumerate(cases) if i%nshards==shard]


def batch_size(cohort):return 1 if cohort in ['reference','locked_reference'] else 2


def load(cohort):
    for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():
        assert sha(ROOT/name)==digest,'Runtime drift:'+name
    plan=json.loads((ROOT/f'e2e26/large/{cohort}.json').read_text())
    assert len({c['id'] for c in plan['cases']})==len(plan['cases'])
    if cohort.startswith('locked'):
        assert os.environ.get('E2E_LOCKED_AUTH')=='frozen_once'
        assert os.environ.get('FREEZE_COMMIT')==subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
        assert all(c['split']=='test_locked' for c in plan['cases'])
    else:assert all(c['split']!='test_locked' for c in plan['cases'])
    assert sha(ROOT/'lib/m_check/checker.py')==plan['checker_sha256']
    return plan


def regrade(plan,case,folder,execution):
    inp=ROOT/plan['data_dir']/case['file'];assert sha(inp)==case['input_sha256']
    data=json.loads(inp.read_text());output=folder/'output.json'
    verdict=check_files(inp,output);score=scored_verdict(parse_instance(data),verdict,execution)
    try:audit=margin_audit(data,json.loads(output.read_text()))
    except (OSError,ValueError):audit=dict(margin_ok=False)
    return dict(**score,margin=audit,checker_errors=verdict['errors'])


def worker(cohort,shard,batch):
    plan=load(cohort);repo=os.environ['GITHUB_REPOSITORY'];assert repo==plan['repositories'][shard]
    size=batch_size(cohort);cases=partition(plan['cases'],shard,len(plan['repositories']))[batch*size:batch*size+size];assert cases
    cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
    os.environ.update(PS_NATIVE_EXE=str(ROOT/'lib/m_warm/bin/rebuilt_irregular'),SBLOCK_SHRINK='.002',
        SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
    evidence=ROOT/'large_out';evidence.mkdir();rows=[]
    methods=plan['methods']
    for case in cases:
        inp=ROOT/plan['data_dir']/case['file'];assert sha(inp)==case['input_sha256']
        shift=(int(case['id'][4:]) if case['source']=='BTC' else batch)%len(methods)
        for method in methods[shift:]+methods[:shift]:
            name=case['id']+'_'+method.replace(':','_');work=ROOT/'large_work'/name;work.mkdir(parents=True)
            output=work/'output.json';out=evidence/name;out.mkdir()
            if method=='next':
                cmd=[sys.executable,str(ROOT/'e2e26/solve_next.py'),'--input',str(inp),'--output',str(output),'--budget','120','--seed',str(plan['seed'])]
            else:
                assert method=='minh:3' and cohort in ['reference','locked_reference']
                os.environ['PYTHONPATH']=os.environ['MINH_DIR']
                cmd=[sys.executable,'-m','nest.solve_sparrow',str(inp),'-o',str(output),'--time','110','--threads','3']
            execution=run_process(cmd,120,cpus,work/'process.log')
            os.environ.pop('PYTHONPATH',None)
            for path in [output,output.with_suffix('.metrics.json'),work/'process.log']:
                if path.exists():shutil.copyfile(path,out/path.name)
            row=dict(case_id=case['id'],source=case['source'],family=case['family'],split=case['split'],method=method,
                seed=plan['seed'],input_sha256=case['input_sha256'],execution=execution,**regrade(plan,case,out,execution),
                cpus=cpus,hostname=platform.node(),repository=repo,run_id=os.environ['GITHUB_RUN_ID'],cohort=cohort,
                budget_seconds=120,plan_sha256=sha(ROOT/f'e2e26/large/{cohort}.json'),source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))
            rows.append(row);print(json.dumps(dict(case_id=case['id'],method=method,n=row['n'],accepted=row['accepted'])),flush=True)
    (evidence/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    manifest={p.relative_to(evidence).as_posix():sha(p) for p in evidence.rglob('*') if p.is_file()}
    (evidence/'manifest.json').write_text(json.dumps(manifest))
    (evidence/'DONE.json').write_text(json.dumps(dict(rows=len(rows),manifest_sha256=sha(evidence/'manifest.json'))))


def verify(cohort,shard):
    plan=load(cohort);repo=os.environ['GITHUB_REPOSITORY'];assert repo==plan['repositories'][shard]
    cases={c['id']:c for c in partition(plan['cases'],shard,len(plan['repositories']))};rows=[]
    archives=sorted((ROOT/'large-artifacts').glob('large-'+cohort+'-*/evidence.tar.enc'))
    assert len(archives)==math.ceil(len(cases)/batch_size(cohort))
    for archive in archives:
        dest=ROOT/'large_verified/raw'/archive.parent.name;decrypt(archive,dest)
        folder=dest/'large_out'
        raw=[json.loads(s) for s in (folder/'rows.jsonl').read_text().splitlines()]
        verify_manifest(folder,expected_rows=len(raw));assert len(raw) in [len(plan['methods']),2*len(plan['methods'])]
        for row in raw:
            case=cases[row['case_id']];name=row['case_id']+'_'+row['method'].replace(':','_')
            assert row['repository']==repo and row['run_id']==os.environ['GITHUB_RUN_ID'] and row['seed']==plan['seed']
            assert row['input_sha256']==case['input_sha256'] and row['split']==case['split']
            assert row['plan_sha256']==sha(ROOT/f'e2e26/large/{cohort}.json') and row['source_manifest_sha256']==sha(ROOT/'e2e26/SOURCES.json')
            assert len(row['cpus'])==3 and row['budget_seconds']==120
            score=regrade(plan,case,folder/name,row['execution'])
            assert all(repro_equal(row[k],v) for k,v in score.items()),'Independent regrade mismatch'
            row.update(score);rows.append(row)
    expected={(c,m) for c in cases for m in plan['methods']}
    assert len(rows)==len(expected) and {(r['case_id'],r['method']) for r in rows}==expected
    for case in cases:
        peers=[r for r in rows if r['case_id']==case]
        assert len({(r['hostname'],tuple(r['cpus'])) for r in peers})==1
    out=ROOT/'large_verified';out.mkdir(exist_ok=True)
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    (out/'receipt.json').write_text(json.dumps(dict(cohort=cohort,repository=repo,run_id=os.environ['GITHUB_RUN_ID'],
        rows=len(rows),independently_rejudged=True,checker_sha256=plan['checker_sha256'],
        source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['worker','verify'])
    p.add_argument('--cohort',required=True,choices=['holdout','reference','btc','locked','locked_reference'])
    p.add_argument('--shard',type=int,required=True);p.add_argument('--batch',type=int)
    a=p.parse_args()
    if a.action=='worker':worker(a.cohort,a.shard,a.batch)
    else:verify(a.cohort,a.shard)
