import json
import pytest
import round2_periodic as p


def data():return dict(L=100,W=20,pieces=[dict(id='a',quantity=1,vertices=[[0,0],[10,0],[10,10],[0,10]])])


@pytest.mark.parametrize('m',[2,3])
def test_repeat_complete_kits_and_seams(m):
    block=dict(k=1,length=10,items=[dict(item_id=0,transformation=dict(rotation=0,translation=[0,0]))])
    output,doc=p.repeat(data(),block,m,1.021)
    assert p.b.judge(data(),output)['n']==m
    assert p.b.safety.margin_audit(data(),output)['margin_ok']
    assert [i['transformation']['translation'][0] for i in doc['solution']['layout']['placed_items']]==pytest.approx([j*11.021 for j in range(m)])


def test_repeat_rejects_area_or_extent():
    block=dict(k=100,length=10,items=[])
    assert p.repeat(data(),block,2,1.021) is None


def test_circle_replication_uses_true_radius():
    instance=dict(L=100,W=20,pieces=[dict(id='c',quantity=1,radius=2)])
    block=dict(k=1,length=4,items=[dict(item_id=0,transformation=dict(rotation=0,translation=[2,2]))])
    output,_=p.repeat(instance,block,3,1.01)
    assert p.b.judge(instance,output)['n']==3
    assert p.b.safety.margin_audit(instance,output)['minimum_gap_lower_bound_mm']==pytest.approx(1.01)
    block.update(k=1,length=60)
    assert p.repeat(data(),block,2,1.021) is None


def test_periodic_native_counts_and_no_invented_result(monkeypatch,tmp_path):
    seen=[]
    def native(doc,folder,seconds,seed,workers):
        assert p.b.sw.EXE==p.ROOT/'budget31v2/native/sparrow_deadline'
        seen.append((doc['items'][0]['demand'],seconds,seed,workers))
        return None,dict(mock=True)
    monkeypatch.setattr(p.stable,'run_minimise',native)
    monkeypatch.setattr(p.base,'has_avx2',lambda:False)
    old=p.b.SEP,p.b.sw.SEP
    output,meta=p.periodic(data(),97,42,tmp_path,.9,1.01)
    assert not output['placements'] and len(seen)==2
    assert all(k*m<=20 for (k,_,_,_),m in zip(seen,[2,3]))
    assert all(seconds<=24 and seed==42 and workers==1 for _,seconds,seed,workers in seen)
    assert (p.b.SEP,p.b.sw.SEP)==old


def test_portfolio_partitions_cpus_and_checks_both_outputs(monkeypatch,tmp_path):
    config=dict(script='lib/m_arch/e2e_solver.py',args=[])
    monkeypatch.setattr(p.Path,'read_text',lambda path,*a,**kw:json.dumps(config) if path.name=='BASE.json' else '{}')
    class Process:
        def cpu_affinity(self):return [1,2,3]
    monkeypatch.setattr(p.psutil,'Process',Process)
    assigned=[]
    monkeypatch.setattr(p,'run_process',lambda cmd,seconds,cpus,log: assigned.append(cpus) or dict(status='PROCESS_ERROR'))
    monkeypatch.setattr(p.base,'minimum',lambda d:dict(placements=[]))
    monkeypatch.setattr(p.b.safety,'micro_jitter',lambda d,o,*a,**kw:(o,{}))
    monkeypatch.setattr(p.base,'checked',lambda d,o:True)
    output,meta=p.solve(data(),tmp_path/'input.json',tmp_path/'output.json')
    assert sorted(assigned)==[[1,2],[3]] and meta['source']=='checked_minimum'
    assert sum(len(c) for c in assigned)==3
