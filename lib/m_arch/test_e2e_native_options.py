import importlib


def test_explicit_binary_workers_and_tuning_path_do_not_change_legacy_split(tmp_path,monkeypatch):
    m=importlib.import_module('stable_blocks');seen=[]
    class Process:
        returncode=0
        def __init__(self,cmd,**kw):seen.extend(cmd)
        def wait(self,timeout):pass
    monkeypatch.setattr(m.subprocess,'Popen',Process)
    m.run_minimise({},tmp_path/'work',40,42,workers=3,executable='tuned-native',
                   cli_options=['--tune-file',str(tmp_path/'config with spaces.json')])
    assert seen[0]=='tuned-native' and seen[-2:]==['--tune-file',str(tmp_path/'config with spaces.json')]
    assert seen[seen.index('--workers')+1]=='3'
    assert seen[seen.index('-e')+1]=='31' and seen[seen.index('-c')+1]=='8'
