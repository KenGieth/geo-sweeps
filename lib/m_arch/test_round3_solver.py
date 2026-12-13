import json,os,subprocess,sys,time
from pathlib import Path
import psutil
import pytest
import round3_solver as v


def fake(n,safe=True):return dict(placements=[{}],n=n,safe=safe)


@pytest.fixture
def mocked(monkeypatch):
    monkeypatch.setattr(v.base,'checked',lambda d,o:bool(o and o.get('safe')))
    monkeypatch.setattr(v.b,'judge',lambda d,o:dict(n=o.get('n',0),valid=o.get('safe',False)))
    monkeypatch.setattr(v.b.core,'kit_area',lambda d:1.)
    monkeypatch.setattr(v.b.safety,'micro_jitter',lambda d,o,*a,**kw:(o,{}))
    return dict(L=10,W=10,pieces=[])


@pytest.mark.parametrize('stage',['block[2]/k=2','block[3]/k=3','grow[0]'])
def test_independent_watchdog_interrupts_later_block_or_grow_at65(mocked,monkeypatch,tmp_path,stage):
    clock=[0.];stopped=[];provided=[]
    class Hung:
        returncode=None
        def poll(self):
            if clock[0]>=95:self.returncode=0
            return self.returncode
    process=Hung()
    def stop(proc):stopped.append(clock[0]);proc.returncode=-9;return dict(live_orphan_pids=[])
    def branch(*args,**kwargs):
        status=v.supervise(process,65,clock=lambda:clock[0],sleep=lambda s:clock.__setitem__(0,clock[0]+s),stop=stop)
        return dict(output=fake(2),n=2,margin_certified=True),dict(status,stage=stage)
    def fallback(*a,**kw):provided.append(kw['budget']);clock[0]+=kw['budget'];return fake(4),{}
    monkeypatch.setattr(v.base.default,'solve',fallback)
    out,meta=v.solve(mocked,workdir=tmp_path,branch_fn=branch,clock=lambda:clock[0])
    assert stopped==pytest.approx([65]) and clock[0]<110
    assert provided[0]>=35 and meta['fallback_seconds']==provided[0]
    assert out['n']==4 and meta['chosen']=='fallback' and meta['abort_stage']==stage


@pytest.mark.parametrize('block_n,fallback_n,chosen',[(2,5,'fallback'),(5,3,'block'),(4,4,'block')])
def test_choose_better_checked_branch(mocked,monkeypatch,tmp_path,block_n,fallback_n,chosen):
    clock=[0.]
    def branch(*a,**kw):clock[0]=65;return dict(output=fake(block_n),n=block_n,margin_certified=True),dict(cut=True,stage='block[2]')
    monkeypatch.setattr(v.base.default,'solve',lambda *a,**kw:(fake(fallback_n),dict(requested_budget_seconds=kw['budget'])))
    out,meta=v.solve(mocked,workdir=tmp_path,branch_fn=branch,clock=lambda:clock[0])
    assert out['n']==max(block_n,fallback_n) and meta['chosen']==chosen
    assert meta['fallback_used'] and meta['fallback_seconds']>=35


def test_no_native_result_still_receives_paid_default(mocked,monkeypatch,tmp_path):
    clock=[65.];seen=[]
    def branch(*a,**kw):clock[0]=130;return {},dict(cut=True,stage='block[3]')
    def fallback(*a,**kw):seen.append(kw['budget']);return fake(3),{}
    monkeypatch.setattr(v.base.default,'solve',fallback)
    out,meta=v.solve(mocked,workdir=tmp_path,branch_fn=branch,clock=lambda:clock[0])
    assert out['n']==3 and seen==pytest.approx([39]) and meta['chosen']=='fallback'


def test_actual_reserve_violation_is_not_hidden_by_a_log_flag(mocked,tmp_path):
    clock=[0.]
    def branch(*a,**kw):clock[0]=72;return {},dict(cut=True,stage='grow[0]')
    with pytest.raises(RuntimeError,match='reserve violated'):
        v.solve(mocked,workdir=tmp_path,branch_fn=branch,clock=lambda:clock[0])


def test_area_bound_uses_reserved_window_for_compression(mocked,monkeypatch,tmp_path):
    clock=[0.];calls=[]
    def branch(inp,folder,budget,seed,deadline,resume=None):
        calls.append((budget,resume));clock[0]=65 if resume is None else 100
        return dict(output=fake(100),n=100,margin_certified=True,blocks=[{}]),dict(cut=True,stage='grow[0]')
    monkeypatch.setattr(v.base.default,'solve',lambda *a,**kw:pytest.fail('No fallback can beat the area bound'))
    out,meta=v.solve(mocked,workdir=tmp_path,branch_fn=branch,clock=lambda:clock[0])
    assert len(calls)==2 and calls[1][0]>=35 and calls[1][1] is not None
    assert out['n']==100 and meta['chosen']=='block' and not meta['fallback_used']


def test_checkpoint_before_second_block_and_restore_hooks(monkeypatch,tmp_path):
    data=dict(L=20,W=20,pieces=[dict(id='a',quantity=1,vertices=[[0,0],[4,0],[4,4],[0,4]])])
    block=dict(k=1,length=4,items=[dict(item_id=0,transformation=dict(rotation=0.,translation=[0.,0.]))])
    def make(data,k,*a):
        if k==2:raise RuntimeError('mock later native hang')
        return block
    def solve(data,budget,seed,folder,**kw):
        v.b.make_block(data,1,40,seed,folder/'block1')
        v.b.make_block(data,2,40,seed+1,folder/'block2')
    monkeypatch.setattr(v.b,'make_block',make);monkeypatch.setattr(v.b,'solve',solve)
    hooks=(v.b.make_block,v.b.judge,v.b.sw.run_cli,v.b.SEP,v.b.sw.SEP,v.b.core.GAP,v.b.core.SAFE_GAP,v.b.sw.EXE)
    with pytest.raises(RuntimeError,match='later native hang'):v.engine(data,105,42,tmp_path)
    checkpoint=v.read(tmp_path/'checkpoint.json')
    assert checkpoint['n']>=3 and checkpoint['margin_certified']
    assert v.base.checked(data,checkpoint['output'])
    assert v.read(tmp_path/'stage.json')['stage']=='block[2]/k=2'
    assert hooks==(v.b.make_block,v.b.judge,v.b.sw.run_cli,v.b.SEP,v.b.sw.SEP,v.b.core.GAP,v.b.core.SAFE_GAP,v.b.sw.EXE)


@pytest.mark.skipif(os.name!='posix',reason='Native deployment is Linux; session-group cleanup qualifies remotely')
def test_no_output_process_and_descendant_are_stopped_without_live_orphan(tmp_path):
    record=tmp_path/'pid.txt'
    code="import subprocess,sys,time;from pathlib import Path;c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);Path(sys.argv[1]).write_text(str(c.pid));time.sleep(60)"
    process=subprocess.Popen([sys.executable,'-c',code,str(record)],start_new_session=True)
    deadline=time.perf_counter()+3
    try:
        while not record.exists() and time.perf_counter()<deadline:time.sleep(.01)
        assert record.exists();child=int(record.read_text())
        status=v.supervise(process,time.perf_counter()+.05)
        assert status['cut'] and not status['live_orphan_pids']
        assert process.poll() is not None
        try:assert psutil.Process(child).status()==psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:pass
    finally:
        if process.poll() is None:v.stop_owned(process)
