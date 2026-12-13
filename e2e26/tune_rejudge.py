"""Reconstruct every native block from hashed evidence; case partition only."""
import argparse,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'budget31'))
from analyze import sha,decrypt,verify_manifest
from block_metrics import observe_blocks
from tune_spec import specification


def validate_partition(plan,rows,repo,run_id,plan_sha,sources_sha):
    index=plan['repositories'].index(repo)
    cases={c['id']:(i,c) for i,c in enumerate(plan['cases']) if i%3==index}
    expected={(c,v,m) for c in cases for v in plan['variants'] for m in ['baseline','trial']}
    actual=[(r['case_id'],r['variant'],r['method']) for r in rows]
    if len(actual)!=len(expected) or set(actual)!=expected:raise ValueError('Incomplete/foreign native probe cohort')
    for r in rows:
        if r['repository']!=repo or r['run_id']!=run_id or r['plan_sha256']!=plan_sha or r['source_manifest_sha256']!=sources_sha:
            raise ValueError('Mixed source/run/repository')
        i,c=cases[r['case_id']];spec=specification(plan,i,r['variant'],r['method'])
        if any(r[k]!=v for k,v in spec.items()):raise ValueError('Changed block,seed,binary or configuration')
        if r['input_sha256']!=c['input_sha256'] or r['source']!=c['source'] or len(r['cpus'])!=3:
            raise ValueError('Input/CPU mismatch')
        if r['native_seconds']!=40 or r['method_timeout']!=50 or r['pair_timeout']!=120:raise ValueError('Changed budgets')
    for c in cases:
        for v in plan['variants']:
            peers=[r for r in rows if r['case_id']==c and r['variant']==v]
            if len({(r['hostname'],tuple(r['cpus'])) for r in peers})!=1:raise ValueError('Unpaired CPU or host')
    return index


def main():
    p=argparse.ArgumentParser();p.add_argument('--mode',choices=['search','confirmation'],required=True)
    p.add_argument('--artifacts',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--run-id',required=True);a=p.parse_args()
    protocol=ROOT/'e2e26'/('TUNE_SEARCH.json' if a.mode=='search' else 'TUNE_CONFIRM.json')
    plan=json.loads(protocol.read_text());repo=os.environ['GITHUB_REPOSITORY'];index=plan['repositories'].index(repo)
    for name,digest in json.loads((ROOT/'e2e26/SOURCES.json').read_text()).items():assert sha(ROOT/name)==digest,'Source drift: '+name
    a.output.mkdir(parents=True);decrypt(ROOT/'e2e26/dev40.tar.enc',a.output/'inputs')
    cases={c['id']:c for c in plan['cases']}
    for c in cases.values():assert sha(a.output/'inputs/e2e26_data'/c['file'])==c['input_sha256']
    archives=sorted(a.artifacts.glob('tune-'+a.mode+'-*/evidence.tar.enc'))
    count=sum(i%3==index for i in range(len(plan['cases'])))*len(plan['variants'])
    if len(archives)!=count:raise ValueError('Missing raw probe artifacts')
    rows=[]
    for archive in archives:
        dest=a.output/'raw'/archive.parent.name;decrypt(archive,dest);folder=dest/'tune_out';verify_manifest(folder,expected_rows=2)
        for line in (folder/'rows.jsonl').read_text().splitlines():
            row=json.loads(line);data=json.loads((a.output/'inputs/e2e26_data'/cases[row['case_id']]['file']).read_text())
            method_folder=folder/row['method'];metric=method_folder/'output.metrics.json'
            meta=json.loads(metric.read_text()) if metric.exists() else {}
            observations=observe_blocks(data,method_folder,meta,row['seed'])
            if observations!=row['observations']:raise ValueError('Native coordinates/length mismatch')
            block=observations[0] if len(observations)==1 else {}
            outer=json.loads((folder/'OUTER_EXECUTION.json').read_text())
            accepted=outer['status']=='OK' and row['execution']['status']=='OK' and all(block.get(k) for k in ['retained','valid','margin_ok'])
            mm=block.get('mm_per_kit') if accepted else None
            if accepted!=row['accepted'] or mm!=row['mm_per_kit']:raise ValueError('Native score mismatch')
            rows.append(row)
    validate_partition(plan,rows,repo,a.run_id,sha(protocol),sha(ROOT/'e2e26/SOURCES.json'))
    receipt=dict(mode=a.mode,repository=repo,partition=index,run_id=a.run_id,rows=len(rows),artifacts=count,
        independently_rejudged=True,inventory_and_hashes_verified=True,plan_sha256=sha(protocol),source_manifest_sha256=sha(ROOT/'e2e26/SOURCES.json'))
    (a.output/'receipt.json').write_text(json.dumps(receipt,indent=2))
    (a.output/'verified_rows.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    print(json.dumps(receipt))


if __name__=='__main__':main()
