import importlib
import pytest


@pytest.mark.parametrize('method,mode', [('global','good'),('global','missing'),('global','unsafe'),('windows','good')])
def test_probe_only_keeps_certified_complete_strip(tmp_path,monkeypatch,method,mode):
    m=importlib.import_module('e2e_lns_probe')
    data=dict(L=6000,W=1500,pieces=[dict(id='a',quantity=1,vertices=[[0,0],[20,0],[20,20],[0,20]])])
    def doc(y):
        items=[dict(item_id=0,transformation=dict(rotation=0,translation=[i*30,y])) for i in range(2)]
        return m.b.st.warm_doc(data,items,2)
    seed=doc(0)
    def native(*args,**kwargs):
        result=doc(0)
        if mode=='unsafe':result['solution']['layout']['placed_items'][1]['transformation']['translation']=[0,0]
        return (None if mode=='missing' else result),dict(cli_seconds=0)
    monkeypatch.setattr(m.fixes,'run_cli',native)
    monkeypatch.setattr(m.lns,'repair',lambda *a,**k:(doc(0),dict(selected_windows=1)))
    result,meta=m.solve(data,seed,method,35,42,tmp_path,6000)
    assert meta['valid'] and m.b.judge(data,result)['n']==2
    assert meta['width_after']<=meta['width_before']+1e-4  # micro_jitter changes extent by micrometres
    if method=='global':assert meta['native_candidate_kept']==(mode=='good')


def test_invalid_seed_is_rejected(tmp_path):
    m=importlib.import_module('e2e_lns_probe')
    with pytest.raises(ValueError,match='seed'):
        m.solve(dict(L=6000,W=1500,pieces=[]),dict(solution=dict(layout=dict(placed_items=[]))),
                'global',35,42,tmp_path,6000)
