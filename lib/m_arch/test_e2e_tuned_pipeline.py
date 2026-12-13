import importlib
import pytest


@pytest.mark.parametrize('mode',['valid','empty','error','bad_margin','late_bad_margin'])
def test_tuned_controller_restores_adapter_and_pays_for_fallback(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_tuned_pipeline');b=m.b;clock=[0.]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    original_make=b.make_block;original_run=b.sw.run_cli
    def block(*a,**kw):
        assert kw['workers']==3 and kw['cli_options'][0]=='--tune-file'
        assert kw['executable'].name=='sparrow_tuned_plain'
    monkeypatch.setattr(m.stable,'make_block',block)
    def run(*a,**kw):
        assert b.make_block is not original_make and b.sw.run_cli is m.fixes.run_cli
        b.make_block({},1,10,42,tmp_path/'mock')
        clock[0]+=104.5 if mode=='late_bad_margin' else 90
        if mode=='error':raise RuntimeError('native failed')
        return dict(placements=[],test_n=0 if mode=='empty' else 10,safe=mode not in ['bad_margin','late_bad_margin']),dict(source='blocks',log={})
    monkeypatch.setattr(b,'solve',run)
    monkeypatch.setattr(b,'judge',lambda data,out:dict(valid=True,n=out.get('test_n',0)))
    monkeypatch.setattr(b.safety,'margin_audit',lambda data,out:dict(margin_ok=out.get('safe',True)))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    def fallback(*a,**kw):
        assert kw['budget']<=105-clock[0]-1
        clock[0]+=kw['budget'];return dict(placements=[],test_n=9,safe=True),{}
    monkeypatch.setattr(m.default,'solve',fallback)
    out,meta=m.solve({},workdir=tmp_path)
    assert b.make_block is original_make and b.sw.run_cli is original_run
    assert clock[0]<=105 and meta['margin']['margin_ok']
    if mode=='valid':assert meta['n']==10 and meta['source']=='blocks'
    elif mode=='late_bad_margin':assert meta['n']==0
    else:assert meta['n']==9 and meta['source']=='timed_default'


def test_cli_contract(tmp_path,monkeypatch):
    import json,sys
    m=importlib.import_module('e2e_tuned_pipeline');inp=tmp_path/'in.json';out=tmp_path/'out.json';inp.write_text('{}')
    monkeypatch.setattr(m,'solve',lambda *a,**kw:({'placements':[]},{'n':0}))
    monkeypatch.setattr(sys,'argv',['solve','--input',str(inp),'--output',str(out)])
    m.main();assert json.loads(out.read_text())=={'placements':[]}
