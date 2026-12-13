"""Mock-clock contracts; never starts a native solver on the laptop."""
import importlib
import pytest


@pytest.mark.parametrize('mode',['grow','excess','bad_warm','error'])
def test_backward_reservation_and_safe_fallback(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_grow35');b=m.b
    clock=[0.];monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    def fallback(*a,**kw):
        clock[0]+=8
        return {'placements':[]},{}
    monkeypatch.setattr(m.default,'solve',fallback)
    monkeypatch.setattr(b.core,'kit_area',lambda data:100.)
    calls=[]
    def block(data,k,seconds,seed,folder,**kw):
        clock[0]+=seconds;calls.append(k)
        return dict(k=k,length={1:900.,2:100.,3:150.,4:200.}[k],items=[])
    monkeypatch.setattr(m.stable,'make_block',block)
    def compose(*a):
        if mode=='error':raise RuntimeError('compose failed')
        return []
    monkeypatch.setattr(b,'compose',compose)
    monkeypatch.setattr(b,'compose_exact',lambda blocks,n:[blocks[1],blocks[3],blocks[3]])
    monkeypatch.setattr(b,'judge',lambda data,out:dict(valid=True,n=out.get('test_n',9)))
    monkeypatch.setattr(b,'to_output',lambda *a:dict(placements=[],test_n=10))
    width=6500 if mode=='excess' else 6100
    def prepare(*a,**kw):
        clock[0]+=2
        return (None if mode=='bad_warm' else {},dict(width=width,valid=mode!='bad_warm'))
    monkeypatch.setattr(m.fixes,'prepare_grow',prepare)
    def run(doc,folder,seconds,*a):
        assert seconds>=35
        clock[0]+=seconds
        return {'solution':{'strip_width':6000}},dict(cli_seconds=seconds,returncode=0)
    monkeypatch.setattr(m.fixes,'run_cli',run)
    monkeypatch.setattr(b.st,'unnest',lambda x:x)
    monkeypatch.setattr(b.safety,'margin_audit',lambda *a:dict(margin_ok=True))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    out,meta=m.solve({'L':6000,'W':1500,'pieces':[{'quantity':10}]},workdir=tmp_path)
    assert clock[0]<=105
    if mode=='grow':
        assert meta['grow_seconds']>=35 and meta['n_plus_1_success']
        assert meta['excess_mm_before']==100 and meta['excess_mm_after']==0
    elif mode=='excess':
        assert meta['grow_seconds']==0 and not meta['n_plus_1_success']
        assert calls[-1]==4 and meta['log']['refine']['selection']['copies']==2
    elif mode=='bad_warm':assert meta['n']==9
    else:assert meta['source']=='default_on_error'


@pytest.mark.parametrize('budget',[0,59,106,float('nan')])
def test_rejects_out_of_protocol_budget(budget):
    m=importlib.import_module('e2e_grow35')
    with pytest.raises(ValueError):m.schedule(budget,.525)


def test_cli_serializes_output_and_required_diagnostics(tmp_path,monkeypatch):
    import json,sys
    m=importlib.import_module('e2e_grow35')
    inp=tmp_path/'input.json';out=tmp_path/'out.json'
    inp.write_text('{}')
    diagnostics=dict(grow_seconds=35,excess_mm_before=10,excess_mm_after=0,n_plus_1_success=True)
    monkeypatch.setattr(m,'solve',lambda *a,**kw:({'placements':[]},diagnostics))
    monkeypatch.setattr(sys,'argv',['solver','--input',str(inp),'--output',str(out)])
    m.main()
    assert json.loads(out.read_text())=={'placements':[]}
    assert json.loads(out.with_suffix('.metrics.json').read_text())==diagnostics
