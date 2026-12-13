import importlib
import pytest


@pytest.mark.parametrize('shape',['one','circle','many'])
def test_selected_engine_receives_original_instance_and_seed(tmp_path,monkeypatch,shape):
    m=importlib.import_module('e2e_solver')
    piece=dict(id='a',quantity=40 if shape=='many' else 1)
    piece.update(radius=20) if shape=='circle' else piece.update(vertices=[[0,0],[10,0],[10,10],[0,10]])
    data=dict(L=6000,W=1500,pieces=[piece]);out=dict(placements=[{}],test_n=5,safe=True)
    def engine(instance,budget,seed,folder,**kwargs):
        assert instance is data and seed==123 and budget==105 and kwargs['block_share']==.9
        return out,dict(source='blocks')
    monkeypatch.setattr(m.b,'solve',engine)
    monkeypatch.setattr(m,'checked',lambda d,o: bool(o.get('safe')))
    monkeypatch.setattr(m.b.safety,'micro_jitter',lambda d,o,*a,**k:(o,{}))
    result,meta=m.solve(data,120,123,tmp_path,engine='control90')
    assert result is out and meta['engine']=='control90' and not meta['default_promoted']


@pytest.mark.parametrize('mode',['error','unsafe','empty','late','fallback_error','late_jitter'])
def test_native_crash_and_fallback_share_one_deadline(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_solver');clock=[0.];seen=[]
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(m,'checked',lambda d,o:o.get('safe',False))
    monkeypatch.setattr(m,'minimum',lambda d:dict(placements=[],safe=True,minimum=True))
    def engine(*a,**kw):
        clock[0]=104 if mode=='late' else 90
        if mode in ['error','fallback_error']:raise RuntimeError('Sparrow died')
        return dict(placements=[],safe=mode not in ['unsafe','late'],test_n=0),{}
    monkeypatch.setattr(m.b,'solve',engine)
    def fallback(*a,**kw):
        seen.append(kw['budget']);assert 5<kw['budget']<=105-clock[0]-1
        clock[0]+=kw['budget']
        if mode=='fallback_error':raise RuntimeError('fallback failed')
        return dict(placements=[{}],safe=True),{}
    monkeypatch.setattr(m.default,'solve',fallback)
    monkeypatch.setattr(m.b.safety,'micro_jitter',lambda d,o,*a,**k:(dict(placements=[],safe=False) if mode=='late_jitter' else o,{}))
    result,meta=m.solve({},120,42,tmp_path,engine='control90')
    assert clock[0]<=105 and result['safe'] and meta['elapsed']<=105
    assert bool(seen)==(mode!='late')


def test_no_avx2_routes_to_pinned_plain_binary_and_restores_hook(tmp_path,monkeypatch):
    m=importlib.import_module('e2e_solver');old=m.b.sw.EXE
    monkeypatch.setattr(m,'has_avx2',lambda:False)
    monkeypatch.setattr(m,'checked',lambda d,o:True)
    monkeypatch.setattr(m.b.safety,'micro_jitter',lambda d,o,*a,**k:(o,{}))
    def engine(*a,**kw):
        assert m.b.sw.EXE.name=='sparrow_deadline'
        return dict(placements=[{}]),{}
    monkeypatch.setattr(m.b,'solve',engine)
    _,meta=m.solve({},120,42,tmp_path)
    assert m.b.sw.EXE==old and meta['no_avx2_plain_fallback']


def test_checker_contract_and_bounded_minimum_restore_gaps(monkeypatch):
    m=importlib.import_module('e2e_solver')
    data=dict(L=6000,W=1500,pieces=[dict(id='a',quantity=1,radius=20)])
    assert m.checked(data,dict(placements=[])) and not m.checked(data,dict(placements='bad'))
    old=(m.b.core.GAP,m.b.core.SAFE_GAP);calls=[]
    def shelf(d,n,mode):
        calls.append((n,mode));assert m.b.core.GAP==1.021
        return None if mode==0 else dict(placements=[dict(piece_id='a',set_id=1,center=[20,20])])
    monkeypatch.setattr(m.b.core,'shelf_pack',shelf)
    assert len(m.minimum(data)['placements'])==1 and calls==[(1,0),(1,1)]
    assert (m.b.core.GAP,m.b.core.SAFE_GAP)==old
    monkeypatch.setattr(m.b.core,'shelf_pack',lambda *a:(_ for _ in ()).throw(RuntimeError('failure')))
    assert m.minimum(data)==dict(placements=[]) and (m.b.core.GAP,m.b.core.SAFE_GAP)==old


@pytest.mark.parametrize('engine,module',[('paired','e2e_geometry_pipeline'),('windows','e2e_lns_pipeline')])
def test_selected_module_dispatch_and_jitter_error_preserve_incumbent(tmp_path,monkeypatch,engine,module):
    import sys,types
    m=importlib.import_module('e2e_solver');out=dict(placements=[{}])
    monkeypatch.setitem(sys.modules,module,types.SimpleNamespace(solve=lambda *a,**k:(out,{})))
    monkeypatch.setattr(m,'checked',lambda d,o:True)
    monkeypatch.setattr(m.b.safety,'micro_jitter',lambda *a,**k:(_ for _ in ()).throw(RuntimeError('jitter')))
    result,meta=m.solve({},120,42,tmp_path,engine=engine)
    assert result is out and meta['jitter']['error']=='jitter'


def test_cli_budget_and_configuration_contract(tmp_path,monkeypatch):
    import json,sys
    m=importlib.import_module('e2e_solver')
    with pytest.raises(ValueError):m.solve({},float('nan'))
    with pytest.raises(ValueError):m.solve({},engine='unselected')
    inp=tmp_path/'in.json';out=tmp_path/'out.json'
    inp.write_text(json.dumps(dict(L=6000,W=1500,pieces=[dict(id='a',quantity=1,radius=20)])))
    monkeypatch.setattr(m,'ROOT',tmp_path)
    monkeypatch.setattr(m,'solve',lambda *a,**k:(dict(placements=[]),dict(n=0)))
    monkeypatch.setattr(sys,'argv',['solve','--input',str(inp),'--output',str(out),'--budget','120'])
    m.main();assert json.loads(out.read_text())==dict(placements=[])
