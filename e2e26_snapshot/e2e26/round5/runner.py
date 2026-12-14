"""Round5 paired cases, weighted account assignment, independently regraded."""
import argparse,json,os,platform,shutil,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'e2e26'),str(ROOT/'budget31'),str(ROOT/'lib/m_check'),str(ROOT/'lib/m_arch')]
from analyze import sha,decrypt,verify_manifest
from benchmark_fair import run_process
from large_bench import regrade
from lns_audit import repro_equal
import psutil


def load():
    for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():assert sha(ROOT/name)==digest,'Source drift:'+name
    plan=json.loads((ROOT/'e2e26/round5/PLAN.json').read_text())
    assert len({c['id'] for c in plan['cases']})==len(plan['cases'])
    assert all(c['split']!='test_locked' for c in plan['cases'])
    assert plan['seed']==42 and sha(ROOT/'lib/m_check/checker.py')==plan['checker_sha256']
    return plan


def control_floor(plan,case,folder,execution,final_n):
    saved=folder/'control90'
    if not (saved/'output.json').exists() or not (saved/'output.metrics.json').exists():
        return dict(available=False,valid_margin=False,n_preserved=False,exact_if_equal=False)
    score=regrade(plan,case,saved,execution);details=json.loads((saved/'output.metrics.json').read_text())
    return dict(available=True,n=score['n'],valid_margin=score['accepted'] and score['margin']['margin_ok'],
        n_preserved=final_n>=score['n'],exact_if_equal=final_n>score['n'] or sha(folder/'output.json')==sha(saved/'output.json'),
        engine=details.get('engine'),internal_budget=details.get('internal_budget'),
        source=details.get('source'),control90_completed=details.get('control90_completed',True),
        checkpoint_elapsed_seconds=details.get('checkpoint_elapsed_seconds'),output_sha256=sha(saved/'output.json'))


def worker(index):
    plan=load();case=plan['cases'][index];repo=os.environ['GITHUB_REPOSITORY']
    if os.environ.get('ROUND5_INFRA_ASSIGNMENT')=='true':
        infra=json.loads((ROOT/'e2e26/round5/INFRA.json').read_text())
        assert infra['epoch']==plan['epoch'] and infra['plan_sha256']==sha(ROOT/'e2e26/round5/PLAN.json')
        assert repo==infra['repository'] and index in infra['unstarted_indices']
    else:assert repo==plan['repositories'][plan['owners'][index]]
    cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
    inp=ROOT/plan['data_dir']/case['file'];assert sha(inp)==case['input_sha256']
    os.environ.update(PS_NATIVE_EXE=str(ROOT/'lib/m_warm/bin/rebuilt_irregular'),SBLOCK_SHRINK='.002',
        SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
    out=ROOT/'round5_out';out.mkdir();rows=[];names=list(plan['methods']);shift=index%len(names)
    for name in names[shift:]+names[:shift]:
        method=plan['methods'][name];work=ROOT/'round5_work'/case['id']/name;work.mkdir(parents=True)
        output=work/'output.json';folder=out/name;folder.mkdir()
        previous_pythonpath=os.environ.get('PYTHONPATH')
        if method.get('kind')=='minh_blackbox':
            assert plan['cohort']=='reference' and method['source_commit']=='eceb083bc320055a578426441c0198373790b264'
            os.environ['PYTHONPATH']=os.environ['MINH_DIR']
            command=[sys.executable,'-m','nest.solve_sparrow',str(inp),'-o',str(output),'--time','110','--threads','3']
        else:
            command=[sys.executable,str(ROOT/method['script']),'--input',str(inp),'--output',str(output),
                '--budget',str(method.get('budget',120)),'--seed','42',*method.get('args',[])]
        try:execution=run_process(command,120,cpus,work/'process.log')
        finally:
            if previous_pythonpath is None:os.environ.pop('PYTHONPATH',None)
            else:os.environ['PYTHONPATH']=previous_pythonpath
        for file in [output,output.with_suffix('.metrics.json'),work/'process.log']:
            if file.exists():shutil.copyfile(file,folder/file.name)
        if plan.get('requires_internal_control90') and name=='stack':
            saved=folder/'control90';saved.mkdir()
            bundle=work/'work/engine_work/control90_checkpoint.json'
            if bundle.exists():
                snapshot=json.loads(bundle.read_text())
                (saved/'output.json').write_text(json.dumps(snapshot['output'],allow_nan=False))
                (saved/'output.metrics.json').write_text(json.dumps(snapshot['metric'],allow_nan=False))
                shutil.copyfile(bundle,saved/'checkpoint.json')
            else:
                for src,dst in [('control90_output.json','output.json'),('control90_metrics.json','output.metrics.json')]:
                    path=work/'work/engine_work'/src
                    if path.exists():shutil.copyfile(path,saved/dst)
        metric=folder/'output.metrics.json'
        row=dict(case_id=case['id'],source=case['source'],family=case['family'],method=name,seed=42,
            split=case['split'],group=case.get('group'),execution=execution,**regrade(plan,case,folder,execution),
            metric=json.loads(metric.read_text()) if metric.exists() else None,
            cpus=cpus,hostname=platform.node(),repository=repo,run_id=os.environ['GITHUB_RUN_ID'],
            plan_sha256=sha(ROOT/'e2e26/round5/PLAN.json'),source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'),
            input_sha256=case['input_sha256'],budget_seconds=120)
        if plan.get('requires_internal_control90') and name=='stack':
            row['internal_control90']=control_floor(plan,case,folder,execution,row['n'])
        rows.append(row);print(json.dumps(dict(case_id=case['id'],method=name,n=row['n'],accepted=row['accepted'])),flush=True)
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    manifest={f.relative_to(out).as_posix():sha(f) for f in out.rglob('*') if f.is_file()}
    (out/'manifest.json').write_text(json.dumps(manifest));(out/'DONE.json').write_text(json.dumps(dict(rows=len(rows),manifest_sha256=sha(out/'manifest.json'))))


def verify():
    plan=load();repo=os.environ['GITHUB_REPOSITORY'];owner=plan['repositories'].index(repo)
    if os.environ.get('ROUND5_INFRA_ASSIGNMENT')=='true':
        infra=json.loads((ROOT/'e2e26/round5/INFRA.json').read_text());assert infra['repository']==repo and infra['epoch']==plan['epoch']
        cases={c['id']:c for i,c in enumerate(plan['cases']) if i in infra['unstarted_indices']}
    else:cases={c['id']:c for i,c in enumerate(plan['cases']) if plan['owners'][i]==owner}
    selected=os.environ.get('ROUND5_SELECTED_CASES')
    if selected:
        indices=json.loads(selected);assert len(indices)==len(set(indices))
        assert all(type(i) is int and 0<=i<len(plan['cases']) for i in indices)
        chosen={plan['cases'][i]['id'] for i in indices};assert chosen.issubset(cases)
        cases={key:value for key,value in cases.items() if key in chosen}
    archives=sorted((ROOT/'round5-artifacts').glob('round5-*/evidence.tar.enc'));assert len(archives)==len(cases)
    out=ROOT/'verified';out.mkdir();rows=[]
    for archive in archives:
        dest=out/'raw'/archive.parent.name;decrypt(archive,dest);raw=dest/'round5_out';verify_manifest(raw,expected_rows=len(plan['methods']))
        peers=[json.loads(s) for s in (raw/'rows.jsonl').read_text().splitlines()]
        assert len({(r['hostname'],tuple(r['cpus'])) for r in peers})==1
        for row in peers:
            case=cases[row['case_id']]
            assert row['repository']==repo and row['run_id']==os.environ['GITHUB_RUN_ID']
            assert row['input_sha256']==case['input_sha256'] and row['seed']==42 and row['budget_seconds']==120 and len(row['cpus'])==3
            assert row['plan_sha256']==sha(ROOT/'e2e26/round5/PLAN.json') and row['source_manifest_sha256']==sha(ROOT/'e2e26/SOURCES.json')
            score=regrade(plan,case,raw/row['method'],row['execution'])
            assert all(repro_equal(row[k],v) for k,v in score.items()),'Independent score mismatch'
            row.update(score)
            if plan.get('requires_internal_control90') and row['method']=='stack':
                floor=control_floor(plan,case,raw/row['method'],row['execution'],row['n'])
                assert repro_equal(row['internal_control90'],floor),'Independent real-control90 floor mismatch'
            rows.append(row)
    assert len(rows)==len(cases)*len(plan['methods'])
    assert {(r['case_id'],r['method']) for r in rows}=={(i,m) for i in cases for m in plan['methods']}
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    (out/'receipt.json').write_text(json.dumps(dict(repository=repo,run_id=os.environ['GITHUB_RUN_ID'],rows=len(rows),
        independently_rejudged=True,case_ids=sorted(cases),checker_sha256=plan['checker_sha256'],source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['worker','verify']);p.add_argument('--case',type=int);a=p.parse_args()
    if a.action=='worker':worker(a.case)
    else:verify()
