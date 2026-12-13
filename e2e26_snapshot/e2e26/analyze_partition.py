"""Rejudge only this repository's preassigned DEV40 case pairs on its runner.

No cross-repository personal access token is distributed to Actions. Global
bootstrap is computed from these independently verified rows after download.
"""
import argparse,json,os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_check'),str(ROOT/'lib/m_arch')]
from analyze import sha,decrypt,verify_manifest
from block_metrics import observe_blocks


def validate_partition(plan,rows,repo,run_id,plan_sha,sources_sha):
    try:index=plan['repositories'].index(repo)
    except ValueError:raise ValueError('Unplanned repository')
    seeds=plan['seeds'];partition_cases=[c for i,c in enumerate(plan['cases']) if i%3==index]
    expected={(c['id'],s,m) for c in partition_cases for s in seeds for m in plan['methods']}
    actual=[(r['case_id'],r['seed'],r['method']) for r in rows]
    if len(actual)!=len(expected) or set(actual)!=expected:raise ValueError('Incomplete or foreign partition')
    cases={c['id']:c for c in plan['cases']}
    for r in rows:
        if r['repository']!=repo or r['run_id']!=run_id or r['plan_sha256']!=plan_sha or r['source_manifest_sha256']!=sources_sha:
            raise ValueError('Mixed source/repository/run')
        if r['input_sha256']!=cases[r['case_id']]['input_sha256'] or r['source']!=cases[r['case_id']]['source']:
            raise ValueError('Input provenance mismatch')
        if len(r['cpus'])!=3 or r['budget_seconds']!=120 or r['internal_seconds']!=105:
            raise ValueError('Budget/CPU mismatch')
    for c in [c['id'] for c in partition_cases]:
        for s in seeds:
            peers=[r for r in rows if r['case_id']==c and r['seed']==s]
            if len({(r['hostname'],tuple(r['cpus'])) for r in peers})!=1:raise ValueError('Unpaired host/affinity')
    return index


def main():
    from checker import check_files,parse_instance
    from benchmark_fair import scored_verdict
    from safety import margin_audit
    p=argparse.ArgumentParser();p.add_argument('--artifacts',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--run-id',required=True)
    p.add_argument('--cohort',choices=['dev','val'],default='dev');a=p.parse_args()
    proto=ROOT/'e2e26';plan_path=proto/('PLAN_VAL.json' if a.cohort=='val' else 'PLAN.json');plan=json.loads(plan_path.read_text())
    repo=os.environ['GITHUB_REPOSITORY'];index=plan['repositories'].index(repo)
    for name,digest in json.loads((proto/'SOURCES.json').read_text()).items():
        if sha(ROOT/name)!=digest:raise ValueError('Source drift: '+name)
    a.output.mkdir(parents=True);decrypt(ROOT/plan.get('data_archive','e2e26/dev40.tar.enc'),a.output/'inputs')
    cases={c['id']:c for c in plan['cases']}
    for c in cases.values():
        if sha(a.output/'inputs'/plan.get('data_dir','e2e26_data')/c['file'])!=c['input_sha256']:raise ValueError('Input drift')
    prefix='e2e26-val' if a.cohort=='val' else 'e2e26'
    archives=list(a.artifacts.glob(prefix+'-*/evidence.tar.enc'))
    expected_artifacts=sum(i%3==index for i in range(len(plan['cases'])))
    if len(archives)!=expected_artifacts:raise ValueError('Need every assigned original artifact')
    rows=[]
    for archive in sorted(archives):
        dest=a.output/'raw'/archive.parent.name;decrypt(archive,dest)
        folder=dest/'budget31_out';verify_manifest(folder,expected_rows=len(plan['methods']))
        for line in (folder/'rows.jsonl').read_text().splitlines():
            row=json.loads(line);case=cases[row['case_id']]
            inp=a.output/'inputs'/plan.get('data_dir','e2e26_data')/case['file']
            out=folder/f'{row["case_id"]}_{row["seed"]}_{row["method"]}'/'output.json'
            data=json.loads(inp.read_text());verdict=check_files(inp,out)
            score=scored_verdict(parse_instance(data),verdict,row['execution'])
            if any(score[k]!=row[k] for k in score):raise ValueError('Independent score mismatch')
            audit=margin_audit(data,json.loads(out.read_text())) if out.exists() else {'margin_ok':False}
            if row.get('margin') and row['margin']['margin_ok']!=audit['margin_ok']:raise ValueError('Margin mismatch')
            output_folder=out.parent;metric=out.with_suffix('.metrics.json')
            meta=json.loads(metric.read_text()) if metric.exists() else {}
            if observe_blocks(data,output_folder,meta,row['seed'])!=row['block_observations']:
                raise ValueError('Block length provenance mismatch')
            row['margin']=audit;rows.append(row)
    validate_partition(plan,rows,repo,a.run_id,sha(plan_path),sha(proto/'SOURCES.json'))
    receipt=dict(repository=repo,partition=index,run_id=a.run_id,rows=len(rows),artifacts=expected_artifacts,
        independently_rejudged=True,inventory_and_hashes_verified=True,plan_sha256=sha(plan_path),
        source_manifest_sha256=sha(proto/'SOURCES.json'))
    (a.output/'receipt.json').write_text(json.dumps(receipt,indent=2))
    (a.output/'verified_rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    print(json.dumps(receipt))


if __name__=='__main__':main()
