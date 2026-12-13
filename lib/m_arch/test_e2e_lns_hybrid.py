import importlib
import pytest


@pytest.mark.parametrize('mode',['early','none','repair','missing'])
def test_target_screen_and_windows_share_one_budget(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_lns_hybrid')
    data=dict(L=100,W=100,pieces=[dict(id='a',quantity=1,vertices=[[0,0],[10,0],[10,10],[0,10]])])
    def doc(x):return m.b.st.warm_doc(data,[dict(item_id=0,transformation=dict(rotation=0,translation=[v,0])) for v in [0,x]],2)
    calls=[];clock=[0.]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(m.lns,'select_windows',lambda *a:[] if mode=='none' else [{}])
    def native(d,f,seconds,*a):
        calls.append(seconds);clock[0]+=seconds
        return (None if mode=='missing' else doc(60 if mode=='early' else 110)),{}
    monkeypatch.setattr(m,'GLOBAL_RUN',native)
    def repair(d,s,seconds,*a,**k):
        clock[0]+=seconds;return doc(50),dict(selected_windows=1)
    monkeypatch.setattr(m.lns,'repair',repair)
    result,meta=m.repair(data,doc(120),35,42,tmp_path,100)
    assert meta['cli_seconds']<=35 and result['solution']['strip_width']<=130
    assert calls==([35] if mode=='none' else [4])
    assert meta['stage']==('target_reached' if mode=='early' else 'global_no_windows' if mode=='none' else 'windows')
