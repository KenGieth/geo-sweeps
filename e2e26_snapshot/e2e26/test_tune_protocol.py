import copy,importlib
import pytest


def cohort():
    spec=importlib.import_module('tune_spec').specification
    plan=dict(mode='search',seed=42,variants=[1,2,3,4],repositories=['main/repo','wibu/repo','ken/repo'],
        cases=[dict(id=str(i),source='BTC',input_sha256='input') for i in range(3)],
        blocks=[dict(case_id=str(i),k=2,configs=['default','a','b','c','d']) for i in range(3)])
    rows=[dict(case_id='1',source='BTC',input_sha256='input',variant=v,method=m,**spec(plan,1,v,m),
          repository='wibu/repo',run_id='run',plan_sha256='plan',source_manifest_sha256='sources',hostname='host',cpus=[0,1,2],
          native_seconds=40,method_timeout=50,pair_timeout=120) for v in plan['variants'] for m in ['baseline','trial']]
    return plan,rows


def test_search_requires_four_paired_configuration_probes():
    m=importlib.import_module('tune_rejudge');plan,rows=cohort()
    assert m.validate_partition(plan,rows,'wibu/repo','run','plan','sources')==1


@pytest.mark.parametrize('mutation',['missing','seed','k','settings','binary','hostname','cpus','native_seconds','repository'])
def test_probe_partition_rejects_mixed_or_unfair_results(mutation):
    m=importlib.import_module('tune_rejudge');plan,rows=cohort();rows=copy.deepcopy(rows)
    if mutation=='missing':rows.pop()
    elif mutation=='cpus':rows[0]['cpus']=[0,1]
    else:rows[0][mutation]='wrong'
    with pytest.raises(ValueError):m.validate_partition(plan,rows,'wibu/repo','run','plan','sources')


def test_confirmation_uses_fresh_seeds_and_unmodified_deadline_control():
    spec=importlib.import_module('tune_spec').specification;plan,_=cohort()
    plan.update(mode='confirmation',variants=list(range(10)),confirmation_seeds=list(range(20261213,20261223)),selected_settings='selected.json')
    assert spec(plan,1,0,'baseline')==dict(k=2,seed=20261214,binary='budget31v2/native/sparrow_deadline',settings=None)
    assert spec(plan,1,9,'trial')['settings']=='selected.json'
