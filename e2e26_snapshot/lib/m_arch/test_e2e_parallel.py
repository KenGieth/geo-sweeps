import importlib
import threading
import pytest


def test_no_avx2_uses_plain_and_missing_simd_uses_plain(tmp_path):
    m=importlib.import_module('e2e_parallel')
    plain=tmp_path/'plain';simd=tmp_path/'simd';plain.touch()
    assert m.select_executable(plain,simd,'avx2')==plain
    simd.touch()
    assert m.select_executable(plain,simd,'sse2')==plain
    assert m.select_executable(plain,simd,'sse2 avx2 fma')==simd


def test_sizes_target_24_to_40_pieces_without_four_k_cap():
    m=importlib.import_module('e2e_parallel')
    assert m.block_sizes(1,100)==list(range(24,41))
    assert m.block_sizes(10,100)==[3,4]
    assert m.block_sizes(40,100)==[1]
    assert m.block_sizes(20,1)==[1]


def test_three_simultaneous_single_worker_jobs_and_deterministic_seeds(tmp_path,monkeypatch):
    m=importlib.import_module('e2e_parallel');barrier=threading.Barrier(3)
    observed=[]
    def make(data,k,seconds,seed,folder,attempts,workers,executable):
        barrier.wait(timeout=3)
        assert workers==1 and executable=='simd'
        observed.append((k,seed));attempts.append(dict(k=k,seed=seed,kept=True))
        return dict(k=k,length=100*k,items=[])
    monkeypatch.setattr(m.stable,'make_block',make)
    blocks,log=m.make_blocks({},[1,2,3],12,42,tmp_path,'simd')
    assert [(b['k'],b['length']/b['k']) for b in blocks]==[(1,100),(2,100),(3,100)]
    assert sorted(observed)==[(1,42),(2,43),(3,44)]
    assert all(e['workers']==1 for e in log)


def test_failed_native_block_does_not_discard_other_blocks(tmp_path,monkeypatch):
    m=importlib.import_module('e2e_parallel')
    def make(data,k,*a,**kw):
        if k==1:raise RuntimeError('native failed')
        return dict(k=k,length=150,items=[])
    monkeypatch.setattr(m.stable,'make_block',make)
    blocks,log=m.make_blocks({},[1,2],12,42,tmp_path,'plain')
    assert [b['k'] for b in blocks]==[2] and 'native failed' in log[0]['error']


def test_short_budget_never_starts_native(tmp_path,monkeypatch):
    m=importlib.import_module('e2e_parallel')
    monkeypatch.setattr(m.stable,'make_block',lambda *a,**kw:pytest.fail('Must not start'))
    assert m.make_blocks({},[1],3,42,tmp_path,'plain')==([],[])
