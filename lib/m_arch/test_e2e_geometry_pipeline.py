import importlib,json
import pytest


@pytest.mark.parametrize('mode',['mrr','pairs'])
@pytest.mark.parametrize('tuned',[False,True])
def test_geometry_controller_compares_arms_and_restores_native_adapter(tmp_path,monkeypatch,mode,tuned):
    m=importlib.import_module('e2e_geometry_pipeline');clock=[0.]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    def build(data,seconds=8,paired=True):
        clock[0]+=.1
        return dict(data=data,children=[],metrics=dict(paired_piece_count=2 if paired else 0,mode='pairs' if paired else 'mrr'))
    monkeypatch.setattr(m.pairs,'build_proxy_plan',build)
    calls=[]
    def block(data,plan,k,seconds,seed,folder,**kw):
        clock[0]+=seconds;calls.append((plan['metrics']['mode'],seconds,kw['executable'].name))
        return dict(k=k,length=90 if plan['metrics']['mode']=='pairs' else 100,items=[],_doc=dict(solution={}))
    monkeypatch.setattr(m.proxy,'make_block',block)
    original=m.base.stable.make_block
    def solve(data,budget,seed,folder):
        result=m.base.stable.make_block(data,1,30,seed,tmp_path/'block',attempts=[])
        return {'placements':[]},dict(n=10,source='blocks',log={},chosen_length=result['length'])
    monkeypatch.setattr(m.base,'solve',solve)
    result,meta=m.solve(dict(pieces=[dict(quantity=2)]),105,42,tmp_path,mode,tuned)
    assert m.base.stable.make_block is original
    assert meta['chosen_length']==(90 if mode=='pairs' else 100)
    assert sum(v[1] for v in calls)<=30 and clock[0]<=105
    assert all(v[2]==('sparrow_tuned_plain' if tuned else 'sparrow_deadline') for v in calls)


def test_preprocessing_failure_uses_paid_final_equivalent(tmp_path,monkeypatch):
    m=importlib.import_module('e2e_geometry_pipeline')
    monkeypatch.setattr(m.pairs,'build_proxy_plan',lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('geometry failed')))
    out=dict(placements=[dict(set_id=0,piece_id='c',center=[10,10])])
    monkeypatch.setattr(m.base.default,'solve',lambda *a,**kw:(out,{}))
    result,meta=m.solve(dict(L=6000,W=1500,pieces=[dict(id='c',quantity=1,radius=10)]),workdir=tmp_path)
    assert meta['n']==1 and meta['margin']['margin_ok'] and 'geometry failed' in meta['error']


def test_cli_serializes_geometry_mode(tmp_path,monkeypatch):
    import sys
    m=importlib.import_module('e2e_geometry_pipeline');inp=tmp_path/'in.json';out=tmp_path/'out.json';inp.write_text('{}')
    monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr(m,'solve',lambda *a,**kw:({'placements':[]},{'n':0}))
    monkeypatch.setattr(sys,'argv',['solver','--input',str(inp),'--output',str(out),'--mode','mrr'])
    m.main();assert json.loads(out.read_text())=={'placements':[]}
