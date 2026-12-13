import importlib
import pytest


@pytest.mark.parametrize('missing',[False,True])
def test_stable_runner_used_for_initial_blocks_and_refinement(tmp_path,monkeypatch,missing):
    m=importlib.import_module('sblocks_budget_v3');b=m.b
    clock=[0.];monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(m.default,'solve',lambda *a,**kw:({'placements':[]},{}))
    monkeypatch.setattr(b.core,'kit_area',lambda data:100.)
    def forbidden(*a,**kw):raise AssertionError('Legacy block search must not be called')
    monkeypatch.setattr(b,'make_block',forbidden)
    calls=[]
    def make(data,k,seconds,seed,folder,attempts):
        clock[0]+=seconds;calls.append((k,seed,folder.name))
        kept=not(missing and k==3)
        attempts.append(dict(k=k,seed=seed,kept=kept))
        return dict(k=k,length=100*k,items=[]) if kept else None
    monkeypatch.setattr(m.stable,'make_block',make)
    monkeypatch.setattr(b,'compose',lambda *a:[])
    monkeypatch.setattr(b,'compose_exact',lambda blocks,n:[blocks[-1]]*2)
    monkeypatch.setattr(b,'judge',lambda *a:dict(valid=True,n=9))
    monkeypatch.setattr(m.fixes,'prepare_grow',lambda *a,**kw:({'solution':{'strip_width':6500}},dict(width=6500,valid=True)))
    monkeypatch.setattr(b.safety,'margin_audit',lambda *a:dict(margin_ok=True))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    _,meta=m.solve({'L':6000,'W':1500,'pieces':[{'quantity':10}]},seed=7,workdir=tmp_path)
    assert [c[:2] for c in calls[:4]]==[(1,7),(2,8),(3,9),(4,10)]
    assert calls[-1]==(4,2007,'refine_block')
    assert len(meta['log']['block_attempts'])==5
    assert meta['log']['refine']['selection']['k']==4
    assert clock[0]<=105 and meta['n']==9
