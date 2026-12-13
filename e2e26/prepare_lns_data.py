"""Data-only reconstruction from frozen Step1 cold blocks; no native solver."""
import argparse,json,os,sys,tarfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'budget31'),str(ROOT/'lib/m_arch')]
from analyze import sha,decrypt,verify_manifest
import sblocks as b
from e2e_proxy_block import certify


def main():
    p=argparse.ArgumentParser();p.add_argument('--shard',type=int,required=True);p.add_argument('--source-run',required=True);a=p.parse_args()
    roster=json.loads((ROOT/'e2e26/DEV40.json').read_text());expected={c['id']:c for i,c in enumerate(roster['cases']) if i%3==a.shard}
    output=ROOT/'lns_inputs';(output/'lns_data').mkdir(parents=True);cases=[];skipped=[]
    archives=sorted((ROOT/'source-artifacts').glob('e2e26-*/evidence.tar.enc'));assert len(archives)==len(expected)
    for archive in archives:
        dest=ROOT/'lns_raw'/archive.parent.name;decrypt(archive,dest);raw=dest/'budget31_out';verify_manifest(raw,expected_rows=2)
        rows=[json.loads(s) for s in (raw/'rows.jsonl').read_text().splitlines()]
        row=next(r for r in rows if r['method']=='grow35');case=expected[row['case_id']]
        assert row['run_id']==a.source_run and row['input_sha256']==case['input_sha256']
        source=ROOT/'e2e26_data'/case['file'];assert sha(source)==case['input_sha256']
        data=json.loads(source.read_text());folder=raw/f"{case['id']}_42_grow35";metric=json.loads((folder/'output.metrics.json').read_text())
        blocks=[]
        kept={e['folder']:e for e in metric['log']['block_attempts'] if e.get('kept')}
        for native in (folder/'work').glob('block_*'):
            if native.name not in kept:continue
            k=kept[native.name]['k'];result=b.st.unnest(json.loads((native/'output/final_kit.json').read_text()))
            block=certify(data,result,k)
            if block:blocks.append(block)
        events=metric['log'].get('grow',[]);target=events[0]['target'] if events else row['n']+1
        seq=b.compose_exact(blocks,target) if blocks else None
        if not seq:skipped.append(dict(case_id=case['id'],reason='no certified exact composition'));continue
        items=b.place_blocks(data,seq,0.,extra=2.)
        doc=b.st.warm_doc(data,items,target);candidate=certify(data,doc,target)
        if not candidate:skipped.append(dict(case_id=case['id'],reason='seed certification'));continue
        doc=candidate['_doc'];width=candidate['length'];wide=dict(data,L=__import__('math').ceil(max(data['L'],width+1)))
        file=case['id']+'.json';seed_file=case['id']+'.seed.json'
        (output/'lns_data'/file).write_text(json.dumps(wide),encoding='utf8')
        (output/'lns_data'/seed_file).write_text(json.dumps(doc),encoding='utf8')
        cases.append(dict(case,file=file,seed_file=seed_file,input_sha256=sha(output/'lns_data'/file),
            original_input_sha256=case['input_sha256'],seed_sha256=sha(output/'lns_data'/seed_file),
            seed_width=width,target_kits=target,original_L=data['L'],original_source_run=a.source_run))
    (output/'metadata.json').write_text(json.dumps(dict(cases=cases,skipped=skipped,shard=a.shard,source_run=a.source_run,
        construction='Shortest exact n+1 composition of frozen certified Step1 blocks;no slide;guillotine gaps preserved;original checker'),indent=2))
    with tarfile.open(ROOT/'lns-inputs.tar.gz','w:gz',compresslevel=1) as archive:archive.add(output,arcname='lns_inputs')
    print(json.dumps(dict(shard=a.shard,cases=len(cases),skipped=skipped)))


if __name__=='__main__':main()
