import importlib,json
import pytest


@pytest.mark.parametrize('nested',[False,True])
def test_block_length_is_reconstructed_from_native_coordinates(tmp_path,nested):
    m=importlib.import_module('block_metrics')
    data=dict(L=6000,W=1500,pieces=[dict(id='p',quantity=1,vertices=[[0,0],[10,0],[10,10],[0,10]])])
    native=tmp_path/('work/engine/block_1' if nested else 'work/block_1');out=native/'output';out.mkdir(parents=True)
    (native/'input.json').write_text(json.dumps(dict(items=[dict(demand=1)])))
    result=dict(solution=dict(strip_width=10,layout=dict(placed_items=[dict(item_id=0,transformation=dict(rotation=0,translation=[0,0]))])))
    (out/'final_kit.json').write_text(json.dumps(result))
    rows=m.observe_blocks(data,tmp_path,dict(log=dict(blocks=[dict(k=1,length=10)])),42)
    assert rows==[dict(k=1,seed=42,retained=True,valid=True,margin_ok=True,length=10.,mm_per_kit=10.)]


def test_missing_native_output_remains_an_explicit_failed_observation(tmp_path):
    m=importlib.import_module('block_metrics');native=tmp_path/'work/block_2_1';native.mkdir(parents=True)
    (native/'input.json').write_text(json.dumps(dict(items=[dict(demand=2)])))
    meta=dict(log=dict(block_attempts=[dict(attempts=[dict(folder=native.name,seed=1043,kept=False)])]))
    row=m.observe_blocks(dict(pieces=[dict(quantity=1)]),tmp_path,meta,42)[0]
    assert row['seed']==1043 and not row['retained'] and row['mm_per_kit'] is None
