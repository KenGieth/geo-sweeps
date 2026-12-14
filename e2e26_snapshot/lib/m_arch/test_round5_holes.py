import json,os,time
from pathlib import Path
import pytest
import round5_holes as h


def rect(pid,w=4,height=4):return dict(id=pid,quantity=1,vertices=[[0,0],[w,0],[w,height],[0,height]])
def placed(pid,set_id,x,y=0,w=4,height=4):return dict(piece_id=pid,set_id=set_id,vertices=[[x,y],[x+w,y],[x+w,y+height],[x,y+height]])


def test_accept_complete_only_keeps_old_fixed(tmp_path):
    data=dict(L=20,W=10,pieces=[rect('a'),rect('b',2,2)])
    old=dict(placements=[placed('a',1,0),placed('b',1,18,w=2,height=2)])
    candidate=dict(placements=old['placements']+[placed('a',2,7),placed('b',2,14,w=2,height=2)])
    result=h.accept(data,old,candidate,2,42,time.perf_counter()+2)
    assert result and result['placements'][:2]==old['placements'] and h.base.checked(data,result)
    partial=dict(placements=old['placements']+[placed('a',2,7)])
    assert h.accept(data,old,partial,2,42,time.perf_counter()+2) is None
    candidate['placements'][0]=placed('a',1,1)
    assert h.accept(data,old,candidate,2,42,time.perf_counter()+2) is None


def test_outside_and_overlap_rejected():
    data=dict(L=10,W=4,pieces=[rect('a')]);old=dict(placements=[placed('a',1,0)])
    for x in [3.,7.]:
        assert h.accept(data,old,dict(placements=old['placements']+[placed('a',2,x)]),2,42,time.perf_counter()+1) is None


def test_timeout_retains_atomic_checked_json(tmp_path):
    data=dict(L=10,W=4,pieces=[rect('a')]);old=dict(placements=[placed('a',1,0)])
    dest=tmp_path/'output.json'
    result,meta=h.fill(data,old,time.perf_counter()+.2,42,tmp_path/'work',dest)
    assert json.loads(dest.read_text())==old==result and meta['added_kits']==0


def test_unchanged_layout_is_not_regraded_for_logging_counts(monkeypatch,tmp_path):
    original=h.b.judge;calls=[]
    def count(*args):calls.append(1);return original(*args)
    monkeypatch.setattr(h.b,'judge',count)
    data=dict(L=10,W=4,pieces=[rect('a')]);old=dict(placements=[placed('a',1,0)])
    result,meta=h.fill(data,old,time.perf_counter()+.2,42,tmp_path/'work',tmp_path/'output.json')
    assert result==old and meta['added_kits']==0 and len(calls)==1


@pytest.mark.skipif(os.name!='posix',reason='POSIX process-tree qualification on Actions')
def test_hung_native_is_killed_without_losing_atomic_output(tmp_path):
    fake=tmp_path/'hang';fake.write_text('#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n');fake.chmod(0o755)
    data=dict(L=10,W=4,pieces=[rect('a')]);old=dict(placements=[placed('a',1,0)]);dest=tmp_path/'output.json'
    start=time.perf_counter();result,meta=h.fill(data,old,start+1.5,42,tmp_path/'work',dest,exe=fake)
    assert time.perf_counter()-start<2.5 and json.loads(dest.read_text())==old==result
    assert meta['events'] and meta['events'][0]['execution']['cut']


@pytest.mark.skipif(not os.environ.get('ITHACK_HOLE_EXE'),reason='native Actions-only qualification')
@pytest.mark.parametrize('circles',[False,True])
def test_native_inserts_inside_layout_not_just_tail(tmp_path,circles):
    if circles:
        data=dict(L=40,W=20,pieces=[dict(id='a',quantity=1,radius=3)])
        old=dict(placements=[dict(piece_id='a',set_id=1,center=[3,3]),dict(piece_id='a',set_id=2,center=[37,17])])
    else:
        data=dict(L=40,W=20,pieces=[rect('a'),rect('b',2,2)])
        old=dict(placements=[placed('a',1,0),placed('b',1,10,w=2,height=2),placed('a',2,36),placed('b',2,36,18,w=2,height=2)])
    assert h.base.checked(data,old)
    dest=tmp_path/'output.json';result,meta=h.fill(data,old,time.perf_counter()+5,42,tmp_path/'work',dest)
    assert meta['added_kits']>=1 and result['placements'][:len(old['placements'])]==old['placements']
    assert h.base.checked(data,json.loads(dest.read_text()))
