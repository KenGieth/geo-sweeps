import importlib
import pytest


def instance(m):
    data=dict(L=6000,W=1500,pieces=[dict(id='p',quantity=1,vertices=[[0,0],[200,0],[200,200],[0,200]])])
    items=[dict(item_id=0,transformation=dict(rotation=0,translation=[i*201.025,0])) for i in range(6)]
    return data,m.b.st.warm_doc(data,items,6)


def test_sparse_windows_are_disjoint_and_within_requested_sizes():
    m=importlib.import_module('e2e_window_lns');data,doc=instance(m)
    windows=m.select_windows(data,doc['solution']['layout']['placed_items'])
    assert windows and all(600<=w['right']-w['left']<=1200 for w in windows)
    assert len({i for w in windows for i in w['indices']})==sum(len(w['indices']) for w in windows)


@pytest.mark.parametrize('mode',['improve','missing','wrong_count'])
def test_window_repair_preserves_every_piece_and_only_keeps_certified_result(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_window_lns');data,doc=instance(m)
    def native(payload,folder,seconds,seed,**kw):
        assert kw['workers']==1
        if mode=='missing':return None,dict(returncode=1)
        count=sum(p['demand'] for p in payload['items'])
        if mode=='wrong_count':count-=1
        items=[dict(item_id=0,transformation=dict(rotation=0,translation=[m.b.SEP,m.b.SEP+i*201.025])) for i in range(count)]
        return dict(solution=dict(layout=dict(placed_items=items))),dict(returncode=0)
    monkeypatch.setattr(m.stable,'run_minimise',native)
    out,meta=m.repair(data,doc,10,42,tmp_path,executable='native')
    assert meta['valid'] and len(out['solution']['layout']['placed_items'])==6
    if mode=='improve':assert meta['width_after']<meta['width_before']-500
    else:assert meta['width_after']==pytest.approx(meta['width_before'])
