import importlib,json,sys
import pytest


@pytest.mark.parametrize('mode',['blocks','grow','bad_block','native_error','compose_error'])
def test_pipeline_keeps_certified_incumbent_and_deadline(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_simd_pipeline');b=m.b;clock=[0.]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    def default(*a,**kw):clock[0]+=8;return dict(placements=[],test_n=9),{}
    monkeypatch.setattr(m.default,'solve',default)
    monkeypatch.setattr(b.core,'kit_area',lambda data:100.)
    monkeypatch.setattr(b,'judge',lambda data,out:dict(valid=True,n=out.get('test_n',9)))
    monkeypatch.setattr(b.safety,'margin_audit',lambda *a:dict(margin_ok=True))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    monkeypatch.setattr(m.parallel,'select_executable',lambda *a:'plain')
    def blocks(data,ks,seconds,seed,folder,exe):
        assert ks==[3,4,3] and seconds<=83
        clock[0]+=seconds-4
        if mode=='native_error':return [],[dict(error='native failed')]
        return [dict(k=3,length=300,items=[])],[dict(k=3,seed=42,workers=1)]
    monkeypatch.setattr(m.parallel,'make_blocks',blocks)
    def compose(*a):
        if mode=='compose_error':raise RuntimeError('compose failed')
        return [dict(k=3,length=300,items=[])]
    monkeypatch.setattr(b,'compose',compose)
    monkeypatch.setattr(b,'compose_exact',lambda *a:[dict(k=3,length=300,items=[])])
    monkeypatch.setattr(b,'place_blocks',lambda *a,**kw:[])
    monkeypatch.setattr(b.st,'warm_doc',lambda *a:{})
    monkeypatch.setattr(b.st,'unnest',lambda x:x)
    def output(data,doc):return dict(placements=[],test_n=11 if doc.get('grown') else (8 if mode=='bad_block' else 10))
    monkeypatch.setattr(b,'to_output',output)
    monkeypatch.setattr(m.fixes,'prepare_grow',lambda *a,**kw:({},dict(width=6100,valid=True)))
    def run(doc,folder,seconds,*a):
        clock[0]+=seconds
        return (dict(solution=dict(strip_width=6000),grown=True) if mode=='grow' else None),dict(cli_seconds=seconds,returncode=0)
    monkeypatch.setattr(m.fixes,'run_cli',run)
    out,meta=m.solve(dict(L=6000,W=1500,pieces=[dict(quantity=10)]),workdir=tmp_path)
    assert clock[0]<=105 and meta['margin']['margin_ok']
    if mode=='grow':assert meta['n']==11
    elif mode=='blocks':assert meta['n']==10
    else:assert meta['n']==9


def test_cli_contract(tmp_path,monkeypatch):
    m=importlib.import_module('e2e_simd_pipeline');inp=tmp_path/'in.json';out=tmp_path/'out.json';inp.write_text('{}')
    monkeypatch.setattr(m,'solve',lambda *a,**kw:({'placements':[]},{'n':0}))
    monkeypatch.setattr(sys,'argv',['solver','--input',str(inp),'--output',str(out)])
    m.main();assert json.loads(out.read_text())=={'placements':[]}
