import contextlib,json,os,time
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


@pytest.mark.parametrize('fallback_n,fallback_valid,expected',[(95,True,95),(80,True,90),(100,False,90)])
def test_safe_complete_baseline_atomic_and_best_valid_fallback(monkeypatch,tmp_path,fallback_n,fallback_valid,expected):
    clock=[0.];calls=[]
    def output(n,valid=True):return dict(placements=[{}]*n,n=n,valid=valid)
    def baseline(_):
        calls.append('baseline')
        return output(90,len(calls)>1),{}
    @contextlib.contextmanager
    def gap(value,native,core):
        assert value==1.02
        yield {}
    def fallback(*args,**kwargs):
        checkpoint=json.loads((tmp_path/'engine_checkpoint.json').read_text())
        assert checkpoint['n']==90 and checkpoint['valid']
        assert kwargs['profile']=='gap102' and kwargs['seed']==42 and kwargs['threads']==3
        assert kwargs['budget']>=35
        return output(fallback_n,fallback_valid),{}
    monkeypatch.setattr(d.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(d.b.core,'baseline',baseline)
    monkeypatch.setattr(d.b.safety,'construction_gap',gap)
    monkeypatch.setattr(d.base,'checked',lambda _,o:o['valid'])
    monkeypatch.setattr(d.b,'judge',lambda _,o:dict(n=o['n'],valid=o['valid']))
    monkeypatch.setattr(d.b.safety,'margin_audit',lambda _,o:dict(margin_ok=o['valid']))
    monkeypatch.setattr(d.b.safety,'micro_jitter',lambda _,o,*a,**kw:(o,{}))
    monkeypatch.setattr(d.base,'minimum',lambda _:pytest.fail('Complete safe baseline must be preserved'))
    monkeypatch.setattr(d,'specs',lambda _:[])
    monkeypatch.setattr(d.base.default,'solve',fallback)
    result,meta=d.solve(data(),105,42,tmp_path/'engine')
    assert calls==['baseline','baseline'] and result['n']==expected
    assert meta['safe_baseline_n']==90


def test_cold_and_compression_leave_real_fallback_time(monkeypatch,tmp_path):
    clock=[0.];observed=[];out=dict(placements=[{}],n=1,valid=True)
    monkeypatch.setattr(d.time,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(d.b.core,'baseline',lambda _:(out,{}))
    monkeypatch.setattr(d.base,'checked',lambda _,o:o['valid'])
    monkeypatch.setattr(d.b,'judge',lambda _,o:dict(n=o['n'],valid=o['valid']))
    monkeypatch.setattr(d.b.safety,'margin_audit',lambda _,o:dict(margin_ok=o['valid']))
    monkeypatch.setattr(d.b.safety,'micro_jitter',lambda _,o,*a,**kw:(o,{}))
    monkeypatch.setattr(d,'specs',lambda _:[dict(k=1,rows=1,height=100)]*6)
    monkeypatch.setattr(d.b.sw,'instance_doc',lambda *a:{})
    monkeypatch.setattr(d.b.st,'unnest',lambda x:x)
    monkeypatch.setattr(d,'column',lambda *a:dict(k=1,length=100,items=[]))
    monkeypatch.setattr(d.b,'compose',lambda *a:[])
    def cold(doc,folder,seconds,*args,**kwargs):
        clock[0]+=seconds
        return {'cold':True},{}
    def compress(raw,folder,seconds,seed):
        observed.append(('compress',seconds));clock[0]+=seconds
        return None,{}
    def fallback(*args,**kwargs):
        observed.append(('fallback',kwargs['budget']))
        assert kwargs['budget']>=35
        clock[0]+=kwargs['budget']-2
        return out,{}
    monkeypatch.setattr(d.stable,'run_minimise',cold)
    monkeypatch.setattr(d,'run_compress',compress)
    monkeypatch.setattr(d.base.default,'solve',fallback)
    result,meta=d.solve(data(),105,42,tmp_path/'engine')
    assert observed[0][0]=='compress' and observed[-1][0]=='fallback'
    assert clock[0]<102 and result['n']==1


@pytest.mark.skipif(os.environ.get('ROUND5_NATIVE_QUAL')!='1',reason='Native Actions-only qualification')
def test_native_zero_explore_long_warm_compression_is_valid(tmp_path):
    instance=data();raw,info=d.stable.run_minimise(d.b.sw.instance_doc(instance,2),tmp_path/'cold',6,42,workers=3,
        executable=os.environ['SPARROW_BLOCK_EXE'])
    raw=d.b.st.unnest(raw);assert raw
    compressed,info=d.run_compress(raw,tmp_path/'compress',5,142);assert compressed and info['returncode']==0
    assert d.column(instance,instance,compressed,dict(k=2,rows=1,height=100))
