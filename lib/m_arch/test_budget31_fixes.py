"""Reproductions; no native solver runs on this machine."""
import importlib
import pytest


def test_refinement_uses_active_repeated_length_not_worst_unused_block():
    f=importlib.import_module('budget31_fixes')
    unused=dict(k=1,length=9999.)
    once=dict(k=2,length=100.)
    repeated=dict(k=4,length=160.)
    index,log=f.select_refinement([unused,once,repeated],[once,repeated,repeated,repeated])
    assert index==2 and log['copies']==3 and log['contribution_mm']==480
    assert log['k']==4 and log['kits_in_composition']==12
    assert f.select_refinement([unused],[])[0] is None


def test_deadline_patch_checks_inner_improvement_loop():
    f=importlib.import_module('budget31_fixes')
    source='while n_iter_no_improvement < self.config.iter_no_imprv_limit {\nwork();\n}'
    assert '&& !term.kill()' in f.patch_deadline(source)
    with pytest.raises(ValueError): f.patch_deadline('different upstream source')


def test_grow_keeps_nonoverlapping_block_boxes(tmp_path,monkeypatch):
    f=importlib.import_module('budget31_fixes')
    calls=[]
    monkeypatch.setattr(f.b,'place_blocks',lambda data,seq,deadline,**kw:calls.append((deadline,kw)) or [])
    monkeypatch.setattr(f.b.st,'warm_doc',lambda *a:{'solution':{'strip_width':6100}})
    monkeypatch.setattr(f.b,'to_output',lambda *a:{'placements':[]})
    def judge(data,out):
        assert type(data['L']) is int, 'Unchanged checker schema requires integer sheet dimensions'
        return {'valid':True}
    monkeypatch.setattr(f.b,'judge',judge)
    monkeypatch.setattr(f.b.safety,'margin_audit',lambda *a:{'margin_ok':True})
    doc,log=f.prepare_grow({'L':6000},[{'k':1}],2)
    assert calls[0][0]==0 and calls[0][1]['extra']>=2
    assert log['valid'] and log['width']==6100
    doc,log=f.prepare_grow({'L':6000},[{'k':1}],2,slide_deadline=123.)
    assert calls[-1][0]==123. and log['slide']
    monkeypatch.setattr(f.b,'judge',lambda *a:{'valid':False})
    assert f.prepare_grow({'L':6000},[],2)[0] is None


def test_cli_graceful_stop_is_bounded_and_captures_logs(tmp_path,monkeypatch):
    f=importlib.import_module('budget31_fixes')
    class Process:
        returncode=0
        calls=[]
        def __init__(self,*a,**kw):
            self.calls.append(('launch',a,kw))
            out=tmp_path/'run/output';out.mkdir(parents=True)
            (out/'final_kit.json').write_text('{"solution": {"strip_width":6000}}')
        def wait(self,timeout):
            self.calls.append(('wait',timeout))
            if len([x for x in self.calls if x[0]=='wait'])==1:
                raise f.subprocess.TimeoutExpired('fixture',timeout)
        def send_signal(self,signal):self.calls.append(('signal',signal))
        def kill(self):self.calls.append(('kill',))
    monkeypatch.setattr(f.subprocess,'Popen',Process)
    doc,info=f.run_cli({},tmp_path/'run',30,42,6000,3,.002)
    assert doc['solution']['strip_width']==6000
    assert info['stop_signal_sent'] and not info['hard_killed']
    assert sum(x[1] for x in Process.calls if x[0]=='wait')<=30


def test_cli_hard_kill_preserves_timeout_status(tmp_path,monkeypatch):
    f=importlib.import_module('budget31_fixes')
    class Process:
        returncode=-9
        waits=0
        def __init__(self,*a,**kw):pass
        def wait(self,timeout):
            self.waits+=1
            if self.waits<3:raise f.subprocess.TimeoutExpired('fixture',timeout)
        def send_signal(self,sig):pass
        def kill(self):pass
    monkeypatch.setattr(f.subprocess,'Popen',Process)
    doc,info=f.run_cli({},tmp_path/'run',30,42,6000,3,.002)
    assert doc is None and info['returncode']=='timeout' and info['hard_killed']


def test_fractional_warm_extent_passes_real_unchanged_checker_schema(monkeypatch):
    f=importlib.import_module('budget31_fixes')
    real_judge=f.b.judge;seen=[]
    monkeypatch.setattr(f.b,'place_blocks',lambda *a,**kw:[])
    monkeypatch.setattr(f.b.st,'warm_doc',lambda *a:{'solution':{'strip_width':6100.125}})
    monkeypatch.setattr(f.b,'to_output',lambda *a:{'placements':[]})
    def judge(data,out):
        seen.append(data['L'])
        return real_judge(data,out)
    monkeypatch.setattr(f.b,'judge',judge)
    data={'L':6000,'W':1500,'pieces':[{'id':'p','quantity':1,'vertices':[[0,0],[2,0],[0,2]]}]}
    doc,log=f.prepare_grow(data,[],0)
    assert doc is not None and log['valid'] and seen==[6102]
