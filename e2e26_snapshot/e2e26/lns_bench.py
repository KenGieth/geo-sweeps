"""Same-host fixed-strip component comparison with independent artifact regrading."""
import argparse,json,os,platform,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_arch'),str(ROOT/'lib/m_check')]
from analyze import sha,decrypt,verify_manifest
from benchmark_fair import run_process,scored_verdict
from checker import check_files,parse_instance
from safety import margin_audit
from e2e_lns_probe import output_width
from lns_audit import repro_equal
import psutil


def frozen():
    for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():
        assert sha(ROOT/name)==digest,'Source drift:'+name
    return json.loads((ROOT/'e2e26/PLAN_LNS.json').read_text())


def evaluate(case,folder,execution):
    inp=ROOT/'lns_data'/case['file'];out=folder/'output.json';data=json.loads(inp.read_text())
    assert sha(inp)==case['input_sha256']
    verdict=check_files(inp,out);score=scored_verdict(parse_instance(data),verdict,execution)
    audit=margin_audit(data,json.loads(out.read_text())) if out.exists() else dict(margin_ok=False)
    width=output_width(data,json.loads(out.read_text())) if verdict['valid'] and verdict['n']==case['target_kits'] else None
    return dict(**score,margin=audit,width_after=width,
        mm_per_second=(case['seed_width']-width)/execution['wall_seconds'] if width is not None and score['accepted'] else None)


def worker(index):
    plan=frozen();case=plan['cases'][index];repo=os.environ['GITHUB_REPOSITORY']
    assert repo==plan['repositories'][index%3] and case['split']=='dev'
    assert sha(ROOT/'lns_data'/case['seed_file'])==case['seed_sha256']
    cpus=sorted(psutil.Process().cpu_affinity())[:3];assert len(cpus)==3
    os.environ.update(SPARROW_GROW_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'),
        SPARROW_BLOCK_EXE=str(ROOT/'budget31v2/native/sparrow_deadline'))
    out=ROOT/'lns_out';out.mkdir();rows=[]
    methods=plan['methods'];shift=index%2
    for method in methods[shift:]+methods[:shift]:
        folder=out/method;folder.mkdir()
        execution=run_process([sys.executable,str(Path(__file__).resolve()),'solve','--case',str(index),'--method',method,
            '--output',str(folder/'output.json')],plan['hard_seconds'],cpus,folder/'process.log')
        metric=folder/'output.metrics.json'
        row=dict(case_id=case['id'],family=case['family'],source=case['source'],method=method,seed=42,
            input_sha256=case['input_sha256'],seed_sha256=case['seed_sha256'],
            width_before=case['seed_width'],target_kits=case['target_kits'],execution=execution,
            **evaluate(case,folder,execution),metric=json.loads(metric.read_text()) if metric.exists() else None,
            hostname=platform.node(),cpus=cpus,repository=repo,run_id=os.environ['GITHUB_RUN_ID'],
            plan_sha256=sha(ROOT/'e2e26/PLAN_LNS.json'),sources_sha256=sha(ROOT/'e2e26/SOURCES.json'))
        rows.append(row)
        print(json.dumps(dict(case_id=case['id'],method=method,mm_per_second=row['mm_per_second'],valid=row['accepted'])),flush=True)
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    manifest={p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file()}
    (out/'manifest.json').write_text(json.dumps(manifest))
    (out/'DONE.json').write_text(json.dumps(dict(rows=2,manifest_sha256=sha(out/'manifest.json'))))


def solve(index,method,output):
    from e2e_lns_probe import solve as probe
    plan=frozen();case=plan['cases'][index]
    data=json.loads((ROOT/'lns_data'/case['file']).read_text());seed=json.loads((ROOT/'lns_data'/case['seed_file']).read_text())
    result,meta=probe(data,seed,method,plan['internal_seconds'],42,output.parent/'work',case['original_L'])
    output.write_text(json.dumps(result));output.with_suffix('.metrics.json').write_text(json.dumps(meta))


def verify():
    plan=frozen();repo=os.environ['GITHUB_REPOSITORY'];shard=plan['repositories'].index(repo)
    expected={c['id']:c for i,c in enumerate(plan['cases']) if i%3==shard};rows=[]
    for archive in sorted((ROOT/'probe-artifacts').glob('lns-probe-*/evidence.tar.enc')):
        dest=ROOT/'verified/raw'/archive.parent.name;decrypt(archive,dest)
        folder=dest/'lns_out';verify_manifest(folder,expected_rows=2)
        peers=[json.loads(s) for s in (folder/'rows.jsonl').read_text().splitlines()]
        assert len({(r['hostname'],tuple(r['cpus'])) for r in peers})==1
        for row in peers:
            case=expected[row['case_id']]
            assert row['repository']==repo and row['run_id']==os.environ['GITHUB_RUN_ID']
            assert row['plan_sha256']==sha(ROOT/'e2e26/PLAN_LNS.json') and row['sources_sha256']==sha(ROOT/'e2e26/SOURCES.json')
            assert row['input_sha256']==case['input_sha256'] and row['seed_sha256']==case['seed_sha256']
            assert row['execution']['wall_seconds']<=plan['hard_seconds']+2 and len(row['cpus'])==3
            score=evaluate(case,folder/row['method'],row['execution'])
            assert all(repro_equal(row[k],v) for k,v in score.items()),'Independent score/width mismatch'
            row.update(score)
            rows.append(row)
    assert {(r['case_id'],r['method']) for r in rows}=={(c,m) for c in expected for m in plan['methods']}
    assert len(rows)==len(expected)*2
    out=ROOT/'verified';out.mkdir(exist_ok=True)
    (out/'rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    (out/'receipt.json').write_text(json.dumps(dict(repository=repo,rows=len(rows),independently_rejudged=True,
        plan_sha256=sha(ROOT/'e2e26/PLAN_LNS.json'),sources_sha256=sha(ROOT/'e2e26/SOURCES.json'))))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['worker','solve','verify'])
    p.add_argument('--case',type=int);p.add_argument('--method',choices=['global','windows','hybrid']);p.add_argument('--output',type=Path)
    a=p.parse_args()
    if a.action=='worker':worker(a.case)
    elif a.action=='solve':solve(a.case,a.method,a.output)
    else:verify()
