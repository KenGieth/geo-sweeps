import importlib
import pytest


@pytest.mark.parametrize('mode',['excess','grow','bad_warm','error'])
@pytest.mark.parametrize('module',['sblocks_budget_v2','sblocks_budget_v3','sblocks_budget_v4'])
def test_v2_keeps_fallback_and_uses_active_contribution(tmp_path,monkeypatch,mode,module):
    m=importlib.import_module(module);b=m.b
    clock=[0.];monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(m.default,'solve',lambda *a,**kw:({'placements':[]},{}))
    monkeypatch.setattr(b.core,'kit_area',lambda data:100.)
    calls=[]
    def block(data,k,seconds,seed,folder):
        clock[0]+=seconds;calls.append(k)
        return dict(k=k,length={1:900.,2:100.,3:150.,4:200.}[k],items=[])
    monkeypatch.setattr(b,'make_block',block)
    if hasattr(m,'stable'):
        monkeypatch.setattr(m.stable,'make_block',lambda *args,**kwargs:block(*args))
    def compose(*args):
        if mode=='error':raise RuntimeError('compose failed')
        return []
    monkeypatch.setattr(b,'compose',compose)
    monkeypatch.setattr(b,'compose_exact',lambda blocks,n:[blocks[1],blocks[3],blocks[3]])
    monkeypatch.setattr(b,'judge',lambda data,out:dict(valid=True,n=out.get('test_n',9)))
    monkeypatch.setattr(b,'to_output',lambda *a:dict(placements=[],test_n=10))
    width=6500 if mode=='excess' else 6100
    monkeypatch.setattr(m.fixes,'prepare_grow',lambda *a,**kw: (None if mode=='bad_warm' else {'solution':{'strip_width':width}},dict(width=width,valid=mode!='bad_warm')))
    def run(doc,folder,seconds,*a):
        clock[0]+=seconds
        return {'solution':{'strip_width':6000}},dict(cli_seconds=seconds,returncode=0,hard_killed=False,stop_signal_sent=False)
    monkeypatch.setattr(m.fixes,'run_cli',run)
    monkeypatch.setattr(b.st,'unnest',lambda x:x)
    monkeypatch.setattr(b.safety,'margin_audit',lambda *a:dict(margin_ok=True))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    out,meta=m.solve({'L':6000,'W':1500,'pieces':[{'quantity':10}]},workdir=tmp_path)
    assert clock[0]<=105
    if mode=='excess':
        assert calls[-1]==4 and meta['log']['refine']['selection']['copies']==2
    elif mode=='grow':assert meta['source']=='grow' and meta['n']==10
    elif mode=='bad_warm':assert meta['n']==9 and meta['log']['grow'][0]['skipped']=='invalid_warm'
    else:assert meta['source']=='default_on_error'
