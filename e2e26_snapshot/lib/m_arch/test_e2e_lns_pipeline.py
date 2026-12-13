import importlib
import pytest


@pytest.mark.parametrize('mode',['good','error'])
def test_lns_controller_restores_hooks_and_uses_upstream_plain_defaults(tmp_path,monkeypatch,mode):
    m=importlib.import_module('e2e_lns_pipeline');b=m.b
    original_solve=b.solve;original_place=b.place_blocks;original_run=m.base.fixes.run_cli
    original_make=m.base.stable.make_block
    calls=[]
    def native(*a,**kw):
        assert kw['executable'].name=='sparrow_deadline' and kw['cli_options']==[]
        calls.append('cold')
    monkeypatch.setattr(m.base.stable,'make_block',native)
    def engine(data,budget,seed,folder,block_share,max_pieces):
        assert block_share==.5 and max_pieces==96
        b.make_block(data,1,10,seed,folder/'block')
        b.sw.run_cli({},folder/'grow',35,seed,6000,3,.002)
        if mode=='error':raise RuntimeError('test')
        return dict(placements=[]),dict(log={})
    monkeypatch.setattr(b,'solve',engine)
    monkeypatch.setattr(m.hybrid,'repair',lambda *a,**k:({},dict(cli_seconds=1,returncode=0)))
    def base(data,budget,seed,folder):
        old_make=b.make_block;old_run=b.sw.run_cli
        try:
            b.make_block=lambda *a,**k:m.base.stable.make_block(*a,**k)
            b.sw.run_cli=m.base.fixes.run_cli
            return b.solve(data,budget,seed,folder,block_share=.9,max_pieces=96)
        finally:b.make_block=old_make;b.sw.run_cli=old_run
    monkeypatch.setattr(m.base,'solve',base)
    previous_solve=b.solve
    if mode=='error':
        with pytest.raises(RuntimeError):m.solve({},105,42,tmp_path)
    else:
        _,meta=m.solve({},105,42,tmp_path)
        assert meta['log']['repair_mode']=='target_screen_then_windows'
    assert b.solve is previous_solve and b.place_blocks is original_place
    assert m.base.fixes.run_cli is original_run and m.base.stable.make_block is native and calls==['cold']
