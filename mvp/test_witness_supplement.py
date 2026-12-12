"""Upstream previews are candidate witnesses, never trusted labels or benchmark scores."""
import hashlib
import json
from pathlib import Path
import zipfile
import gates as g
import supplement_witnesses as s

def sample():
    d={"L":6000,"W":1500,"pieces":[{"id":"c","quantity":2,"radius":2}]}
    o={"placements":[{"set_id":1,"piece_id":"c","center":[2.00000001,2]},
                     {"set_id":1,"piece_id":"c","center":[7.00000001,2]},
                     {"set_id":2,"piece_id":"c","center":[12,2]},
                     {"set_id":2,"piece_id":"c","center":[17,2]}]}
    return d,{"solution":o,"report":{"valid":True,"n":2}}

def test_extract_and_rejudge_complete_kit():
    d,p=sample();out=s.pick_one_kit(d,p)
    assert out is not None and len(out["placements"])==2
    assert g.judge(d,out)["valid"] and g.judge(d,out)["n"]==1
    assert out["placements"][0]["center"]==[2,2]

def test_preview_flag_cannot_certify_bad_layout():
    d,p=sample();p["solution"]["placements"][1]["center"]=[6,2]
    assert s.pick_one_kit(d,p) is None
    assert s.pick_one_kit(d,{"report":{"valid":True}}) is None
    assert s.pick_one_kit(d,{"solution":{"placements":[]}}) is None

def test_addendum_keeps_frozen_manifest_and_input(tmp_path):
    d,p=sample()
    path=tmp_path/"data/dev/v.json";path.parent.mkdir(parents=True)
    path.write_bytes(g.canonical_bytes(d))
    row={"id":"v","source":"Vinh","kind":"canonical","family":g.family_signature(d),"split":"dev","parent_ids":[],
         "input_path":"data/dev/v.json","input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
         "feasibility_status":"UNKNOWN","witness_path":None,"witness_sha256":None,"witness_min_pair_gap_mm":None}
    frozen=g.canonical_bytes(row);(tmp_path/"manifest.jsonl").write_bytes(frozen)
    archive=tmp_path/"previews.zip"
    with zipfile.ZipFile(archive,"w") as z:z.writestr("luyen-tap/previews/v.json",json.dumps(p))
    report=s.apply(tmp_path,archive)
    assert report["promoted"]==1
    assert (tmp_path/"manifest.jsonl").read_bytes()==frozen
    assert hashlib.sha256(path.read_bytes()).hexdigest()==row["input_sha256"]
    certified=json.loads((tmp_path/"manifest_certified.jsonl").read_text())
    assert certified["feasibility_status"]=="FEASIBLE"
    out=json.loads((tmp_path/certified["witness_path"]).read_text())
    assert g.judge(d,out)["valid"]

