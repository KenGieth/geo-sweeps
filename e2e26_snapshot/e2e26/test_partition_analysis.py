import copy
import importlib
import pytest


def cohort():
    plan={'cases':[{'id':str(i),'source':'BTC','input_sha256':'input'} for i in range(7)],
          'seeds':[42],'methods':['control90','grow35'],
          'repositories':['main/repo','wibu/repo','ken/repo']}
    rows=[dict(case_id=str(i),source='BTC',input_sha256='input',seed=42,method=m,
          repository='wibu/repo',run_id='run',plan_sha256='plan',source_manifest_sha256='sources',
          hostname='host'+str(i),cpus=[0,1,2],budget_seconds=120,internal_seconds=105)
          for i in [1,4] for m in plan['methods']]
    return plan,rows


def test_case_partition_preserves_single_seed_and_both_methods():
    m=importlib.import_module('analyze_partition');plan,rows=cohort()
    assert m.validate_partition(plan,rows,'wibu/repo','run','plan','sources')==1


@pytest.mark.parametrize('mutation',['missing','foreign_seed','foreign_case','repository','run_id','input_sha256','cpus','hostname','plan_sha256'])
def test_partition_rejects_incomplete_or_mixed_provenance(mutation):
    m=importlib.import_module('analyze_partition');plan,rows=cohort();rows=copy.deepcopy(rows)
    if mutation=='missing':rows.pop()
    elif mutation=='foreign_seed':rows[0]['seed']=7
    elif mutation=='foreign_case':rows[0]['case_id']='0'
    elif mutation=='cpus':rows[0]['cpus']=[0,1]
    else:rows[0][mutation]='wrong'
    with pytest.raises(ValueError):m.validate_partition(plan,rows,'wibu/repo','run','plan','sources')
