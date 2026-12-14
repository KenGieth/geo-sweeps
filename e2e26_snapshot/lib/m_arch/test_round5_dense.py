import json,os,time
import pytest
import round5_dense as d


def data():return dict(L=240,W=100,pieces=[dict(id='p',quantity=1,vertices=[[0,0],[20,0],[20,10],[0,10]])])


def test_geometry_widths_and_joint_k_only():
    choices=d.specs(data());assert {c['k'] for c in choices if c['rows']==1}=={1,2,3,4}
    assert {c['rows'] for c in choices}=={1,2,3}
    assert all(1<=c['k']<=4 and c['height']*c['rows']+(c['rows']-1)*d.b.SEP<=100+1e-6 for c in choices)


def test_stack_column_quantity_and_bounds():
    instance=data();sub=dict(instance,W=49)
    items=[dict(item_id=0,transformation=dict(rotation=0.,translation=[0.,0.]))]
    raw=d.b.st.warm_doc(sub,items,1);spec=dict(k=1,rows=2,height=49)
    block=d.column(instance,sub,raw,spec);assert block and block['k']==2
    out=d.b.to_output(instance,d.b.st.warm_doc(instance,block['items'],2))
    assert d.base.checked(instance,out) and d.b.judge(instance,out)['n']==2


def test_joint_k_respects_original_control_work_bound():
    instance=data();instance['pieces'][0]['quantity']=40
    choices=d.specs(instance)
    assert {q['k'] for q in choices if q['rows']==1}=={1,2}
    assert all(q['k']*40<=96 for q in choices)


@pytest.mark.parametrize('optional_n,optional_valid,raises,expected',[(91,True,False,91),(89,True,False,90),(100,False,False,90),(91,True,True,90)])
def test_real_control_first_atomic_max_and_shared_clock(monkeypatch,tmp_path,optional_n,optional_valid,raises,expected):
    clock=[0.];calls=[];original_make=d.b.make_block
    def output(n,valid=True):return dict(placements=[{}]*n,n=n,valid=valid)
    control=output(90)
    def real_control(instance,budget,seed,folder,engine):
        assert budget==120 and seed==42 and engine=='control90'
        calls.append('real_control90');clock[0]=95.
        return control,dict(internal_budget=105,engine='control90')
    def optional(instance,seed,folder,deadline,incumbent,captured,checkpoint,meta):
        assert calls==['real_control90'] and seed==42 and deadline==102.
        assert json.loads(checkpoint.read_text())['n']==90
        assert json.loads((folder/'control90_output.json').read_text())==control
        assert incumbent is control and d.b.make_block is original_make
        clock[0]+=5
        if raises:raise RuntimeError('optional failure')
        return output(optional_n,optional_valid)
    monkeypatch.setattr(d.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(d.base,'solve',real_control)
    monkeypatch.setattr(d,'improve',optional)
    monkeypatch.setattr(d.base,'checked',lambda _,o:o['valid'])
    monkeypatch.setattr(d.b,'judge',lambda _,o:dict(n=o['n'],valid=o['valid']))
    monkeypatch.setattr(d.b.safety,'margin_audit',lambda _,o:dict(margin_ok=o['valid']))
    monkeypatch.setattr(d.b.safety,'micro_jitter',lambda _,o,*a,**kw:(o,{}))
    monkeypatch.setattr(d.base.default,'solve',lambda *a,**kw:pytest.fail('Fallback is not the real control90'))
    result,meta=d.solve(data(),105,42,tmp_path/'engine')
    assert calls==['real_control90'] and result['n']==expected and clock[0]==100
    assert meta['control90_n']==90 and meta['control90_preserved']
    assert d.b.make_block is original_make
    if expected==90:assert (tmp_path/'engine_checkpoint.json').read_bytes()==(tmp_path/'engine/control90_output.json').read_bytes()


def test_control_uses_its_original_budget_even_if_tail_has_no_time(monkeypatch,tmp_path):
    clock=[0.];out=dict(placements=[{}],n=1,valid=True)
    def control(*args,**kwargs):
        assert args[1]==120
        clock[0]=104.
        return out,dict(internal_budget=105,engine='control90')
    monkeypatch.setattr(d.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(d.base,'solve',control)
    monkeypatch.setattr(d,'improve',lambda *a:pytest.fail('No independent second time allowance'))
    monkeypatch.setattr(d.base,'checked',lambda _,o:True)
    monkeypatch.setattr(d.b,'judge',lambda _,o:dict(n=o['n'],valid=True))
    monkeypatch.setattr(d.b.safety,'margin_audit',lambda _,o:dict(margin_ok=True))
    result,meta=d.solve(data(),105,42,tmp_path/'engine')
    assert result==out and meta['chosen']=='control90' and meta['elapsed']==104


def test_control_capture_hook_restored_after_control_exception(monkeypatch,tmp_path):
    original=d.b.make_block
    def failed(*a,**kw):raise RuntimeError('control failed')
    monkeypatch.setattr(d.base,'solve',failed)
    with pytest.raises(RuntimeError,match='control failed'):d.solve(data(),105,42,tmp_path/'engine')
    assert d.b.make_block is original


@pytest.mark.skipif(os.environ.get('ROUND5_NATIVE_QUAL')!='1',reason='Native Actions-only qualification')
def test_native_zero_explore_long_warm_compression_is_valid(tmp_path):
    instance=data();raw,info=d.stable.run_minimise(d.b.sw.instance_doc(instance,2),tmp_path/'cold',6,42,workers=3,
        executable=os.environ['SPARROW_BLOCK_EXE'])
    raw=d.b.st.unnest(raw);assert raw
    compressed,info=d.run_compress(raw,tmp_path/'compress',5,142);assert compressed and info['returncode']==0
    assert d.column(instance,instance,compressed,dict(k=2,rows=1,height=100))
