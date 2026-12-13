"""Small mocks only: no native programs are executed."""
import importlib
import pytest

def test_schedule_leaves_a_real_grow_window_and_validates_bounds():
    m=importlib.import_module('sblocks_budget')
    schedule=m.schedule(105,.525)
    assert schedule['block_seconds']==pytest.approx(55.125)
    assert schedule['grow_min_seconds']==25
    assert schedule['post_seconds']>=6
    with pytest.raises(ValueError):m.schedule(105,.9)

@pytest.mark.parametrize('limit',[.04,.01])
def test_grow_attempt_slides_exact_next_kit_and_reports_observed_time(tmp_path,monkeypatch,limit):
    m=importlib.import_module('sblocks_budget');b=m.b
    clock=[0.];monkeypatch.setattr(m.time,'perf_counter',lambda:clock[0])
    output={'placements':[]};doc={'width':6100}
    monkeypatch.setattr(m.default,'solve',lambda *a,**kw:(output,{'n':1}))
    monkeypatch.setattr(b.core,'kit_area',lambda data:100.)
    def block(data,k,seconds,seed,folder):
        clock[0]+=seconds
        return dict(k=k,length=100.,items=[])
    monkeypatch.setattr(b,'make_block',block)
    monkeypatch.setattr(b,'compose',lambda *a:[])
    targets=[]
    monkeypatch.setattr(b,'compose_exact',lambda blocks,n:targets.append(n) or blocks[:1])
    slides=[]
    monkeypatch.setattr(b,'place_blocks',lambda data,seq,deadline,**kw:slides.append(deadline) or [])
    monkeypatch.setattr(b.st,'warm_doc',lambda *a:doc)
    monkeypatch.setattr(b.sw,'extents',lambda *a:6100.)
    requested=[]
    def run(doc,folder,seconds,*a):
        requested.append(seconds);clock[0]+=seconds
        return None,dict(cli_seconds=seconds,returncode=0)
    monkeypatch.setattr(b.sw,'run_cli',run)
    monkeypatch.setattr(b.st,'unnest',lambda x:x)
    monkeypatch.setattr(b,'judge',lambda *a:dict(valid=True,n=1))
    monkeypatch.setattr(b.safety,'margin_audit',lambda *a:dict(margin_ok=True))
    monkeypatch.setattr(b.safety,'micro_jitter',lambda data,out,*a,**kw:(out,{}))
    _,meta=m.solve({'L':6000,'W':1500,'pieces':[{'quantity':10}]},workdir=tmp_path,max_excess=limit)
    assert targets==[2] and slides[-1]>0
    if limit==.04:
        assert requested[0]>=25 and meta['log']['grow'][0]['seconds']>=25
    else:
        assert not requested and meta['log']['grow'][0]['skipped']=='excess_over_limit'
        assert meta['log']['refine']['seconds_requested']>=25
    assert meta['log']['grow'][0]['excess_before_mm']==100
    assert clock[0]<=105
