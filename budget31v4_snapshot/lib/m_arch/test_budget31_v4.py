import importlib
import pytest


@pytest.mark.parametrize('mode',['accepted','rejected','error'])
def test_adaptive_recomposition_is_checked_and_keeps_incumbent(tmp_path,monkeypatch,mode):
    m=importlib.import_module('sblocks_budget_v4');b=m.b;clock=[0.]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(m.default,'solve',lambda *a,**kw:({'placements':[]},{}))
    monkeypatch.setattr(b.core,'kit_area',lambda data:100.)
    def make(data,k,seconds,seed,folder,attempts):
        clock[0]+=seconds
        return dict(k=k,length=1000*k,items=[])
    monkeypatch.setattr(m.stable,'make_block',make)
    monkeypatch.setattr(b,'compose',lambda data,blocks: [blocks[-1]]*3 if blocks[-1]['length']==100 else [])
    def improve(data,blocks,n,deadline,folder,seed,attempts):
        clock[0]+=20;assert seed==10 and n==9
        if mode=='error':raise RuntimeError('fixture adaptive failure')
        updated=list(blocks);updated[-1]=dict(k=4,length=100,items=[])
        return updated,dict(changed=True,runs=[])
    monkeypatch.setattr(m.adaptive,'improve',improve)
    monkeypatch.setattr(b,'place_blocks',lambda *a,**kw:[])
    monkeypatch.setattr(b.st,'warm_doc',lambda *a:{})
    monkeypatch.setattr(b,'to_output',lambda *a:dict(placements=[],test_n=12))
    monkeypatch.setattr(b,'judge',lambda data,out:dict(valid=True,n=out.get('test_n',9)))
    monkeypatch.setattr(b.safety,'margin_audit',lambda data,out:dict(margin_ok=not(mode=='rejected' and out.get('test_n')==12)))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    _,meta=m.solve({'L':6000,'W':1500,'pieces':[{'quantity':10}]},seed=7,workdir=tmp_path)
    assert clock[0]<=105
    if mode=='accepted':assert meta['n']==12 and meta['source']=='adaptive_k4'
    else:assert meta['n']==9 and meta['source']=='default_budgeted'
