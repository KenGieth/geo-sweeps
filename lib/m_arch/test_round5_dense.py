import os,time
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


@pytest.mark.skipif(os.environ.get('ROUND5_NATIVE_QUAL')!='1',reason='Native Actions-only qualification')
def test_native_zero_explore_long_warm_compression_is_valid(tmp_path):
    instance=data();raw,info=d.stable.run_minimise(d.b.sw.instance_doc(instance,2),tmp_path/'cold',6,42,workers=3,
        executable=os.environ['SPARROW_BLOCK_EXE'])
    raw=d.b.st.unnest(raw);assert raw
    compressed,info=d.run_compress(raw,tmp_path/'compress',5,142);assert compressed and info['returncode']==0
    assert d.column(instance,instance,compressed,dict(k=2,rows=1,height=100))
