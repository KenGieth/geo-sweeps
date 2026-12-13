import importlib
import pytest


@pytest.mark.parametrize('cut',[55,65])
@pytest.mark.parametrize('valid',[False,True])
def test_cutoff_is_inside_native_grace_and_fallback_has35s(tmp_path,monkeypatch,cut,valid):
    m=importlib.import_module('round2_solver');clock=[0.];b=m.b
    monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    original_make=b.make_block;original_run=b.run_minimise
    def native(doc,folder,seconds,seed,workers):
        assert seconds+2.5<=cut-clock[0]
        clock[0]+=seconds+2
        return 'raw'
    monkeypatch.setattr(b,'run_minimise',native)
    def make(d,k,s,seed,folder):
        b.run_minimise({},folder,s,seed,3)
        return dict(items=[],length=100) if valid else None
    monkeypatch.setattr(b,'make_block',make)
    monkeypatch.setattr(m.b.st,'warm_doc',lambda *a:{})
    monkeypatch.setattr(m,'certify',lambda *a:dict(length=100))
    def engine(d,budget,seed,folder,engine):
        try:
            b.make_block(d,1,90,seed,tmp_path/'b')
            assert valid
            return dict(placements=[]),dict(source='selected_engine')
        except m.ColdAbort:
            remaining=105-clock[0]-1
            assert remaining>=35
            return dict(placements=[]),dict(source='timed_original_default',fallback_meta=dict(requested_budget_seconds=remaining))
    monkeypatch.setattr(m.base,'solve',engine)
    _,meta=m.solve(dict(L=6000),cut=cut,workdir=tmp_path)
    assert b.make_block is make and b.run_minimise is native
    assert meta['fallback_used']==(not valid) and meta['fallback_reserve_met']
    assert meta['certified_block_before_cutoff']==valid


def test_hooks_restore_when_outer_controller_raises(tmp_path,monkeypatch):
    m=importlib.import_module('round2_solver');make=m.b.make_block;run=m.b.run_minimise
    monkeypatch.setattr(m.base,'solve',lambda *a,**k:(_ for _ in ()).throw(RuntimeError('failure')))
    with pytest.raises(RuntimeError):m.solve({},workdir=tmp_path)
    assert m.b.make_block is make and m.b.run_minimise is run


def test_finished_empty_cold_branch_forces_fallback_even_for_valid_shelf(tmp_path,monkeypatch):
    m=importlib.import_module('round2_solver');old=m.b.solve
    monkeypatch.setattr(m.b,'solve',lambda *a,**k:({'placements':[]},{}))
    def controller(*a,**k):
        with pytest.raises(m.ColdAbort):m.b.solve({},105,42,tmp_path)
        return dict(placements=[]),dict(source='timed_original_default',fallback_meta=dict(requested_budget_seconds=100))
    monkeypatch.setattr(m.base,'solve',controller)
    _,meta=m.solve({},workdir=tmp_path)
    assert meta['fallback_used'] and meta['block_abort_s'] is not None


def test_cli_saves_original_checker_and_margin(tmp_path,monkeypatch):
    import json,sys
    m=importlib.import_module('round2_solver');inp=tmp_path/'in.json';out=tmp_path/'out.json'
    inp.write_text(json.dumps(dict(L=100,W=100,pieces=[dict(id='c',quantity=1,radius=10)])))
    monkeypatch.setattr(m,'solve',lambda *a,**k:(dict(placements=[]),dict(fallback_used=False)))
    monkeypatch.setattr(sys,'argv',['solve','--input',str(inp),'--output',str(out),'--cut','55'])
    m.main();metric=json.loads(out.with_suffix('.metrics.json').read_text())
    assert metric['valid'] and metric['margin']['margin_ok']
