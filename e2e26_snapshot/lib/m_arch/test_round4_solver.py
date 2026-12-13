import json
import pytest
import round4_solver as s


@pytest.fixture
def fake_env(monkeypatch):
    def output(n):return dict(placements=[{}],n=n,safe=True)
    monkeypatch.setattr(s.base,'minimum',lambda d:output(1))
    monkeypatch.setattr(s.base,'checked',lambda d,o:o.get('safe',False))
    monkeypatch.setattr(s.b,'judge',lambda d,o:dict(valid=o.get('safe',False),n=o.get('n',0)))
    monkeypatch.setattr(s.b.core,'kit_area',lambda d:1.)
    monkeypatch.setattr(s.b.safety,'micro_jitter',lambda d,o,*a,**kw:(o,{}))
    return output


@pytest.mark.parametrize('budget',[10,20,120])
def test_budget_and_atomic_early_result(fake_env,monkeypatch,tmp_path,budget):
    output=fake_env;clock=[0.];paid=[];dest=tmp_path/'output.json'
    def branch(inp,folder,seconds,seed,deadline,flags,resume=None):
        assert json.loads(dest.read_text())['n']==1
        clock[0]=deadline
        return dict(output=output(2),n=2,margin_certified=True),dict(cut=True,stage='block[3]',stop_started_at=deadline)
    def fallback(*a,**kw):paid.append(kw['budget']);return output(3),{}
    monkeypatch.setattr(s.base.default,'solve',fallback)
    out,meta=s.solve(dict(L=10,W=10),budget,workdir=tmp_path/'work',output_path=dest,branch_fn=branch,clock=lambda:clock[0])
    assert s.read(dest)==out and meta['early_output_written']
    if budget==120:assert paid[0]>=35
    assert meta['elapsed']<budget


def test_leave_watchdog_out_preserves_original_valid_engine_route(fake_env,monkeypatch,tmp_path):
    clock=[0.];flags=dict(s.DEFAULT_FLAGS,watchdog=False)
    def branch(*args,**kwargs):
        clock[0]=95
        return dict(output=fake_env(2),n=2,margin_certified=True),dict(cut=False,stage='engine/final',final=dict(valid=True,nonempty=True))
    monkeypatch.setattr(s.base.default,'solve',lambda *a,**kw:pytest.fail('Original valid engine does not trigger quality fallback'))
    out,meta=s.solve(dict(L=10,W=10),workdir=tmp_path,flags=flags,branch_fn=branch,clock=lambda:clock[0])
    assert out['n']==2 and not meta['fallback_used']


def test_frozen_tuning_configuration_only(monkeypatch):
    flags=dict(s.DEFAULT_FLAGS,pairs=False);seen=[]
    monkeypatch.setattr(s.stable,'make_block',lambda *a,**kw:seen.append(kw))
    maker,meta=s.make_factory({},105,42,flags);maker({},2,40,42,'fake')
    assert seen[0]['workers']==3 and seen[0]['cli_options']==['--tune-file',str(s.ROOT/'e2e26/tune_configs/selected.json')]
    assert seen[0]['executable']==s.ROOT/'e2e26/tuned-native/sparrow_tuned_plain'


def test_zero_wall_gap_roundtrip_and_pair_margin(tmp_path):
    data=dict(L=12,W=4,pieces=[dict(id='x',quantity=1,vertices=[[0,0],[4,0],[4,4],[0,4]])])
    out=dict(placements=[dict(set_id=i+1,piece_id='x',vertices=[[x,0],[x+4,0],[x+4,4],[x,4]]) for i,x in enumerate([0.,5.01])])
    path=tmp_path/'edge.json';s.atomic(path,out);loaded=s.read(path)
    assert s.base.checked(data,loaded) and s.b.judge(data,loaded)['n']==2
    assert s.b.safety.margin_audit(data,loaded)['minimum_gap_lower_bound_mm']>=1.0001
    bad=json.loads(json.dumps(out));bad['placements'][1]['vertices']=[[x+4,y] for x,y in bad['placements'][1]['vertices']]
    assert not s.b.judge(data,bad)['valid']
