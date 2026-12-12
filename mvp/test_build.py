"""Small E2E fixtures exercise real splitting, serialization and gate rechecks."""
import copy
import json
from pathlib import Path
import pytest
import gates as g
import build_dataset as b

def pool():
    rows=[]
    for i in range(10):
        d={"L":6000,"W":1500,"pieces":[{"id":"p","quantity":1,"vertices":[[0,0],[40,0],[31+i,17+i],[0,23]]}]}
        rows.append({"id":f"fixture_{i}","source":"BTC","group":"fixture","family":g.family_signature(d),
                     "input":d,"source_sha256":g.sha(d)})
    return rows

def test_group_split_seen_and_reproducibility(tmp_path):
    p=pool();seen={p[0]["id"]}
    quotas={"dev":{"BTC":2},"val":{"BTC":1},"test_locked":{"BTC":3}}
    first=b.split_pool(p,seen,seed=20261213,quotas=quotas)
    second=b.split_pool(list(reversed(p)),seen,seed=20261213,quotas=quotas)
    assert first==second
    assert len(first)==6
    assert not any(r["id"] in seen and r["split"]=="test_locked" for r in first)
    g.check_lineage(first)

def test_source_exhaustion_not_duplicated():
    with pytest.raises(ValueError):
        b.split_pool(pool()[:1],set(),seed=42,quotas={"test_locked":{"BTC":2}})

def test_manifest_build_rejudge_and_hashes(tmp_path):
    p=pool();quotas={"dev":{"BTC":2},"val":{"BTC":1},"test_locked":{"BTC":3}}
    one=tmp_path/"one";two=tmp_path/"two"
    b.build_pool(p,one,set(),quotas=quotas,rotation_quotas={"dev":{"BTC":1}},seed=20261213)
    b.build_pool(p,two,set(),quotas=quotas,rotation_quotas={"dev":{"BTC":1}},seed=20261213)
    assert (one/"manifest.jsonl").read_bytes()==(two/"manifest.jsonl").read_bytes()
    rows=[json.loads(x) for x in (one/"manifest.jsonl").read_text().splitlines()]
    assert len(rows)==7 and sum(r["kind"]=="rotation" for r in rows)==1
    for row in rows:
        d=json.loads((one/row["input_path"]).read_text())
        g.validate(d)
        assert g.family_signature(d)==row["family"]
        if row["witness_path"]:
            out=json.loads((one/row["witness_path"]).read_text())
            assert g.judge(d,out)["valid"]
            assert row["feasibility_status"]=="FEASIBLE"
        else: assert row["feasibility_status"] in ("UNKNOWN","PROVEN_ZERO")
    assert b.verify_output(one)["status"]=="PASS"
    original=json.loads((one/rows[0]["input_path"]).read_text())
    original["L"]=3
    (one/rows[0]["input_path"]).write_text(json.dumps(original))
    with pytest.raises(ValueError): b.verify_output(one)

def test_archive_outputs_are_not_invalid_inputs():
    pool=[];inventory=[]
    b.add_source(pool,inventory,'Vinh','solution','solution',b'{"placements":[]}','pinned','solutions/a.json')
    assert inventory[0]['status']=='NOT_INPUT'
    assert pool==[]

