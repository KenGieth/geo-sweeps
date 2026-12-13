import copy
import importlib
import pytest


def cohort():
    plan={'cases':[{'id':'a','source':'BTC','input_sha256':'input'}],
        'seeds':[42,314159,7,2026,20261213,271828],
        'methods':['control90','stable525','adaptive4'],
        'repositories':['main/repo','wibu/repo','ken/repo']}
    rows=[dict(case_id='a',source='BTC',input_sha256='input',seed=s,method=m,
        repository='wibu/repo',run_id='run',plan_sha256='plan',source_manifest_sha256='sources',
        hostname='host'+str(s),cpus=[0,1,2],budget_seconds=120,internal_seconds=105)
        for s in [314159,20261213] for m in plan['methods']]
    return plan,rows


def test_complete_partition_requires_its_two_seeds_and_all_three_methods():
    m=importlib.import_module('analyze_partition');plan,rows=cohort()
    assert m.validate_partition(plan,rows,'wibu/repo','run','plan','sources')==1


@pytest.mark.parametrize('mutation',['missing','foreign_seed','repository','run_id','input_sha256','cpus','hostname','plan_sha256'])
def test_partition_rejects_incomplete_or_mixed_provenance(mutation):
    m=importlib.import_module('analyze_partition');plan,rows=cohort();rows=copy.deepcopy(rows)
    if mutation=='missing':rows.pop()
    elif mutation=='foreign_seed':rows[0]['seed']=42
    elif mutation=='cpus':rows[0]['cpus']=[0,1]
    else:rows[0][mutation]='wrong'
    with pytest.raises(ValueError):m.validate_partition(plan,rows,'wibu/repo','run','plan','sources')
