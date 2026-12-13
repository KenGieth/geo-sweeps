import importlib,json
import pytest


@pytest.mark.parametrize('mode',['good','missing','incomplete','refined'])
def test_proxy_block_certifies_unpacked_original_quantities(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_proxy_block')
    square=[[0,0],[10,0],[10,10],[0,10]]
    data=dict(L=6000,W=1500,pieces=[dict(id='a',quantity=1,vertices=square),dict(id='b',quantity=1,vertices=square)])
    children=[dict(original_type=0,rotation=0,translation=[0,0]),dict(original_type=1,rotation=0,translation=[21,0])]
    if mode=='incomplete':children.pop()
    plan=dict(data=dict(L=6000,W=1500,pieces=[dict(id='proxy',quantity=1,vertices=[[0,0],[31,0],[31,10],[0,10]])]),children=[children],metrics={})
    calls=[]
    def native(doc,folder,seconds,seed,**kwargs):
        calls.append(doc)
        if len(calls)>1 and mode=='refined':
            return dict(solution=dict(layout=dict(placed_items=[
                dict(item_id=0,transformation=dict(rotation=0,translation=[0,0])),
                dict(item_id=1,transformation=dict(rotation=0,translation=[11.025,0]))]))),dict(returncode=0,cli_seconds=0)
        if mode=='missing' or len(calls)>1:return None,dict(returncode=1,cli_seconds=0)
        return dict(solution=dict(layout=dict(placed_items=[dict(item_id=0,transformation=dict(rotation=0,translation=[0,0]))]))),dict(returncode=0,cli_seconds=0)
    monkeypatch.setattr(m.stable,'run_minimise',native)
    attempts=[];result=m.make_block(data,plan,1,12,42,tmp_path/'block',attempts=attempts,executable='native')
    assert (result is not None)==(mode in ['good','refined'])
    if result:
        assert result['length']==pytest.approx(21.025 if mode=='refined' else 31)
        assert json.loads((tmp_path/'block/certified_raw.json').read_text())['solution']
    assert attempts[0]['kept']==(mode in ['good','refined'])
