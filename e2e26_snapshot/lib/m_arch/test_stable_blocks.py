"""Contract tests only: native replay runs on Actions."""
import importlib
import json
import pytest


@pytest.mark.parametrize('timeout',[False,True])
def test_block_search_uses_deadline_binary_and_keeps_original_explore_compress(tmp_path,monkeypatch,timeout):
    m=importlib.import_module('stable_blocks')
    monkeypatch.setenv('SPARROW_BLOCK_EXE','deadline-binary')
    class Process:
        returncode=0
        waits=[]
        sent=[]
        command=None
        def __init__(self,command,**kw):
            Process.command=command
            out=tmp_path/'block/output';out.mkdir(parents=True)
            (out/'final_kit.json').write_text('{"solution":{}}')
        def wait(self,timeout):
            self.waits.append(timeout)
            if len(self.waits)==1 and timeout_mode:raise m.subprocess.TimeoutExpired('fixture',timeout)
        def send_signal(self,sig):self.sent.append(sig)
        def kill(self):raise AssertionError('Should finish gracefully')
    timeout_mode=timeout
    monkeypatch.setattr(m.subprocess,'Popen',Process)
    result,info=m.run_minimise({'name':'kit'},tmp_path/'block',13.78125,9)
    assert Process.command[0]=='deadline-binary'
    assert Process.command[Process.command.index('-e')+1]=='10'
    assert Process.command[Process.command.index('-c')+1]=='2'
    assert result is not None and info['output_exists']
    assert sum(Process.waits)<=13.78125
    assert info['stop_signal_sent']==timeout


def test_killed_block_is_not_silently_treated_as_missing_success(tmp_path,monkeypatch):
    m=importlib.import_module('stable_blocks')
    class Process:
        returncode=-9
        waits=0
        def __init__(self,*a,**kw):pass
        def wait(self,timeout):
            self.waits+=1
            if self.waits<3:raise m.subprocess.TimeoutExpired('fixture',timeout)
        def send_signal(self,sig):pass
        def kill(self):pass
    monkeypatch.setattr(m.subprocess,'Popen',Process)
    result,info=m.run_minimise({},tmp_path/'block',13.78125,9)
    assert result is None and info['hard_killed'] and info['returncode']=='timeout'


@pytest.mark.parametrize('valid,margin,expected_n,height,accepted',[
    (True,True,3,1400,True),(False,False,0,1400,False),
    (True,False,3,1400,False),(True,True,2,1400,False),(True,True,3,1501,False)])
def test_only_complete_valid_certified_block_is_kept(tmp_path,monkeypatch,valid,margin,expected_n,height,accepted):
    m=importlib.import_module('stable_blocks');b=m.b
    monkeypatch.setattr(m,'run_minimise',lambda *a,**kw:({'solution':{}},dict(returncode=0,cli_seconds=12.,output_exists=True)))
    monkeypatch.setattr(b.sw,'instance_doc',lambda *a:{})
    monkeypatch.setattr(b.st,'unnest',lambda x:x)
    monkeypatch.setattr(b.st,'tile_from_result',lambda *a:([],868.125,height))
    monkeypatch.setattr(b.st,'warm_doc',lambda *a:{})
    monkeypatch.setattr(b,'to_output',lambda *a:{'placements':[]})
    def judge(data,out):
        assert type(data['L']) is int
        return dict(valid=valid,n=expected_n)
    monkeypatch.setattr(b,'judge',judge)
    monkeypatch.setattr(b.safety,'margin_audit',lambda *a:{'margin_ok':margin})
    attempts=[]
    block=m.make_block({'L':6000,'W':1500},3,13.78125,9,tmp_path/'block',attempts=attempts)
    assert (block is not None)==accepted
    assert attempts[0]['k']==3 and attempts[0]['seed']==9
    assert attempts[0]['kept']==accepted
