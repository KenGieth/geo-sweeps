"""Only mocks/math locally; native continuation is qualified on Actions."""
import importlib
import json
import pytest


def test_required_length_matches_integer_composition_and_requires_k4():
    m=importlib.import_module('adaptive_k4')
    blocks=[dict(k=1,length=732.),dict(k=2,length=790.2),dict(k=3,length=868.2),dict(k=4,length=1429.55)]
    r=m.required_length({'L':6000},blocks,20)
    assert r['max_length']==pytest.approx(1260.6)
    assert r['copies4']==2 and r['remainder_kits']==12
    blocks[-1]['length']=r['max_length']
    assert sum(block['k'] for block in m.b.compose({'L':6000},blocks))==20
    blocks[-1]['length']+=.1
    assert sum(block['k'] for block in m.b.compose({'L':6000},blocks))==19
    assert m.required_length({'L':6000},blocks,3) is None


def test_probe_reserves_grow_and_second_stage_requires_predicted_gain():
    m=importlib.import_module('adaptive_k4')
    assert m.probe_seconds(43,16)==15
    assert m.probe_seconds(30,16)==0
    yes=m.continue_decision(1400,1200,14,1100,28)
    assert yes['continue'] and yes['seconds']==25 and yes['estimated_seconds']==7
    assert not m.continue_decision(1400,1399,14,1100,28)['continue']
    assert not m.continue_decision(1400,1400,14,1100,28)['continue']


@pytest.mark.parametrize('mode',['gain','stalled','invalid','exception','no_time','no_k4'])
def test_adaptive_budget_uses_same_seed_and_keeps_best_block(tmp_path,monkeypatch,mode):
    m=importlib.import_module('adaptive_k4');clock=[0.]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(m.b.core,'kit_area',lambda data:100.)
    monkeypatch.setattr(m.b,'compose',lambda *a:[])
    source=tmp_path/'block_4/output/final_kit.json';source.parent.mkdir(parents=True);source.write_text('{}')
    original=[dict(k=3,length=870,items=[]),dict(k=4,length=1400.,items=[])]
    if mode=='no_k4':original=original[:1]
    calls=[]
    def follow(data,old,source,seconds,seed,folder,attempts):
        calls.append((seconds,seed));clock[0]+=seconds
        if mode=='exception':raise RuntimeError('fixture native error')
        if mode=='invalid':return None,dict(kept=False)
        width=1000. if len(calls)>1 else 1200.
        if mode=='stalled':width=1400.
        result=dict(k=4,length=width,items=[])
        return result,dict(kept=True,source_doc=str(source))
    monkeypatch.setattr(m,'followup',follow)
    attempts=[dict(k=4,folder='block_4',seconds_requested=16)]
    deadline=30 if mode=='no_time' else 43
    blocks,log=m.improve({'L':6000,'W':1500},original,19,deadline,tmp_path,10,attempts)
    assert all(seed==10 for _,seed in calls)
    assert clock[0]<=deadline-3
    if mode=='gain':assert blocks[-1]['length']==1000 and len(calls)==2
    else:assert blocks==original
    if mode in ['no_time','no_k4']:assert not calls


@pytest.mark.parametrize('valid,margin,n,accepted',[(True,True,4,True),(True,False,4,False),(False,False,0,False),(True,True,3,False)])
def test_warm_continuation_loads_previous_native_doc_and_certifies(tmp_path,monkeypatch,valid,margin,n,accepted):
    m=importlib.import_module('adaptive_k4');source=tmp_path/'previous.json'
    source.write_text('{"solution":{"marker":7}}');seen=[]
    def run(doc,*a,**kw):seen.append(doc);return doc,dict(returncode=0,cli_seconds=12.)
    monkeypatch.setattr(m.stable,'run_minimise',run)
    monkeypatch.setattr(m.b.st,'unnest',lambda x:x)
    monkeypatch.setattr(m.b.st,'tile_from_result',lambda *a:([],1100.,1400.))
    monkeypatch.setattr(m.b.st,'warm_doc',lambda *a:{})
    monkeypatch.setattr(m.b,'to_output',lambda *a:{'placements':[]})
    monkeypatch.setattr(m.b,'judge',lambda *a:dict(valid=valid,n=n))
    monkeypatch.setattr(m.b.safety,'margin_audit',lambda *a:dict(margin_ok=margin))
    attempts=[]
    result,info=m.followup({'L':6000,'W':1500},dict(k=4),source,14,10,tmp_path/'next',attempts)
    assert seen[0]['solution']['marker']==7 and len(attempts)==1
    assert (result is not None)==accepted and info['kept']==accepted
