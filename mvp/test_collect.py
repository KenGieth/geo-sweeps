"""Structural and statistical checks before trusting a benchmark report."""
import copy
import pytest
import audit_bench as a

def fixture():
    plan={"tasks":[{"task_id":"i::current_mrr180::42","case_id":"i","root_seed":42,"solver":"current_mrr180","block":0}],
          "cases":{"i":{"input_sha256":"abc"}},"manifest_sha256":"m","budget_seconds":120,"logical_cpus":3}
    row={**plan["tasks"][0],"input_sha256":"abc","source_manifest_sha256":"m","budget_seconds":120,"logical_cpus":3,
         "checker_sha256":"532d81a27883ace0de6dfa7bacf23809ef32b1f6211a7ba75dbbecee38270f2b",
         "execution":{"budget_seconds":120,"effective_affinity":[0,1,2],"status":"OK","wall_seconds":119}}
    return plan,row

def test_complete_unique_frozen_task_table():
    plan,row=fixture()
    assert a.validate_table(plan,[row]) is True
    with pytest.raises(ValueError):a.validate_table(plan,[])
    with pytest.raises(ValueError):a.validate_table(plan,[row,row])

@pytest.mark.parametrize("field,bad",[("budget_seconds",60),("logical_cpus",2),("input_sha256","drift"),("source_manifest_sha256","other"),("root_seed",43)])
def test_reject_mixed_protocol(field,bad):
    plan,row=fixture();row[field]=bad
    with pytest.raises(ValueError):a.validate_table(plan,[row])

def test_constant_paired_bootstrap_and_zero():
    result=a.paired_bootstrap([[2,2],[2,2]],seed=20261213)
    assert result["mean"]==2 and result["ci95"]==[2,2]
    result=a.paired_bootstrap([[0,0],[0,0]],seed=20261213)
    assert result["mean"]==0 and result["ci95"]==[0,0]

