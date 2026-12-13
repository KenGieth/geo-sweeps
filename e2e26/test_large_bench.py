import json,shutil
from pathlib import Path
import pytest
import large_bench as m


def setup(tmp_path,monkeypatch,cohort='reference'):
    monkeypatch.setattr(m,'ROOT',tmp_path)
    checker=tmp_path/'lib/m_check/checker.py';checker.parent.mkdir(parents=True);checker.write_text('hash fixture only')
    (tmp_path/'e2e26/large').mkdir(parents=True);(tmp_path/'data').mkdir()
    (tmp_path/'e2e26/SOURCES.json').write_text(json.dumps({'lib/m_check/checker.py':m.sha(checker)}))
    cases=[]
    for i in range(6):
        file=f'set_{i:06d}.json';path=tmp_path/'data'/file
        path.write_text(json.dumps(dict(L=100+i,W=100,pieces=[dict(id='c',quantity=1,radius=10)])))
        cases.append(dict(id=file[:-5],source='BTC',family=str(i),split='test_locked' if cohort.startswith('locked') else 'dev',file=file,input_sha256=m.sha(path)))
    plan=dict(cases=cases,methods=['next','minh:3'] if cohort=='reference' else ['next'],seed=42,
        repositories=['owner/repo','other/repo','third/repo'],checker_sha256=m.sha(checker),data_dir='data')
    (tmp_path/f'e2e26/large/{cohort}.json').write_text(json.dumps(plan))
    monkeypatch.setenv('GITHUB_REPOSITORY','owner/repo');monkeypatch.setenv('GITHUB_RUN_ID','123')
    monkeypatch.setenv('MINH_DIR','third_party_runtime_only')
    monkeypatch.setattr(m.psutil.Process,'cpu_affinity',lambda self:[0,1,2])
    return plan


@pytest.mark.parametrize('valid',[True,False])
def test_mock_process_pairs_and_independent_evidence_regrade(tmp_path,monkeypatch,valid):
    plan=setup(tmp_path,monkeypatch)
    def process(cmd,budget,cpus,log):
        assert budget==120 and cpus==[0,1,2]
        output=Path(cmd[cmd.index('--output')+1] if '--output' in cmd else cmd[cmd.index('-o')+1])
        output.write_text(json.dumps(dict(placements=[dict(piece_id='c',set_id=1,center=[20,20] if valid else [-20,20])])) )
        log.write_text('mock process; no solver execution')
        return dict(status='OK',wall_seconds=.5)
    monkeypatch.setattr(m,'run_process',process)
    saved={}
    for batch in [0,1]:
        m.worker('reference',0,batch)
        saved[str(batch)]=tmp_path/f'saved_{batch}';shutil.move(tmp_path/'large_out',saved[str(batch)])
        artifacts=tmp_path/f'large-artifacts/large-reference-{batch}';artifacts.mkdir(parents=True)
        (artifacts/'evidence.tar.enc').write_bytes(b'mock encrypted artifact')
    monkeypatch.setattr(m,'decrypt',lambda archive,dest:shutil.copytree(saved[archive.parent.name.split('-')[-1]],dest/'large_out'))
    m.verify('reference',0)
    rows=[json.loads(s) for s in (tmp_path/'large_verified/rows.jsonl').read_text().splitlines()]
    assert len(rows)==4 and all(r['accepted']==valid for r in rows)
    assert {r['case_id'] for r in rows}=={plan['cases'][0]['id'],plan['cases'][3]['id']}


def test_locked_guard_requires_exact_frozen_commit(tmp_path,monkeypatch):
    setup(tmp_path,monkeypatch,'locked')
    with pytest.raises(AssertionError):m.load('locked')
    monkeypatch.setenv('E2E_LOCKED_AUTH','frozen_once');monkeypatch.setenv('FREEZE_COMMIT','abc')
    monkeypatch.setattr(m.subprocess,'check_output',lambda *a,**k:'abc\n')
    assert m.load('locked')['cases'][0]['split']=='test_locked'
    monkeypatch.setenv('FREEZE_COMMIT','changed')
    with pytest.raises(AssertionError):m.load('locked')


def test_six_shards_cover790_once_and_are_balanced():
    cases=[dict(id=str(i)) for i in range(790)]
    shards=[m.partition(cases,i,6) for i in range(6)]
    assert [len(s) for s in shards]==[132,132,132,132,131,131]
    ids=[c['id'] for s in shards for c in s]
    assert len(ids)==len(set(ids))==790 and set(ids)=={c['id'] for c in cases}
