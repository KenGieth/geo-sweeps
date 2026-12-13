import importlib,json,sys
import pytest


@pytest.mark.parametrize('native_ok',[True,False])
def test_native_block_adapter_preserves_complete_quantities_and_explicit_config(tmp_path,monkeypatch,native_ok):
    m=importlib.import_module('e2e_tune_block');data=dict(L=6000,W=1500,pieces=[dict(id='p',quantity=1,vertices=[[0,0],[10,0],[10,10],[0,10]])])
    inp=tmp_path/'in.json';out=tmp_path/'output.json';cfg=tmp_path/'cfg.json'
    inp.write_text(json.dumps(data));cfg.write_text('{}')
    def make(data,k,seconds,seed,folder,**kw):
        assert k==1 and seconds==40 and kw['workers']==3 and kw['cli_options']==['--tune-file',str(cfg)]
        return dict(k=1,length=10,items=[dict(item_id=0,transformation=dict(rotation=0,translation=[0,0]))]) if native_ok else None
    monkeypatch.setattr(m.stable,'make_block',make)
    monkeypatch.setattr(sys,'argv',['probe','--input',str(inp),'--output',str(out),'--k','1','--seed','42','--binary','tuned','--settings',str(cfg)])
    m.main();meta=json.loads(out.with_suffix('.metrics.json').read_text())
    assert meta['retained']==native_ok
    if native_ok:assert meta['mm_per_kit']==10 and meta['n']==1
    else:assert json.loads(out.read_text())=={'placements':[]}
