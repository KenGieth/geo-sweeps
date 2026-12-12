"""Hand-audited expectations: run remotely before implementing the gates."""
import copy
import math
import pytest
import gates as g

def data():
    return {"L":6000,"W":1500,"pieces":[{"id":"p","quantity":1,
        "vertices":[[0,0],[40,0],[31,17],[0,23]]}]}

def moved(v,angle=0,dx=0,dy=0):
    c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
    return [[round(c*x-s*y+dx,6),round(s*x+c*y+dy,6)] for x,y in v]

def witness(d):
    return {"placements":[{"set_id":1,"piece_id":"p","vertices":moved(d["pieces"][0]["vertices"],dx=10,dy=10)}]}

def test_frozen_checker():
    assert g.checker_hash()==g.CHECKER_SHA

def test_valid_spec():
    assert g.validate(data()).kit_area>0

@pytest.mark.parametrize("mutation",["size","quantity","precision","clockwise","duplicate","radius","ambiguous","nan","total","type_count"])
def test_invalid_spec(mutation):
    d=data(); p=d["pieces"][0]
    if mutation=="size": d["L"]=5999
    if mutation=="quantity": p["quantity"]=0
    if mutation=="precision": p["vertices"][1][0]=40.0000001
    if mutation=="clockwise": p["vertices"].reverse()
    if mutation=="duplicate": p["vertices"].insert(1,[0,0])
    if mutation=="radius": d["pieces"]=[{"id":"c","quantity":1,"radius":0}]
    if mutation=="ambiguous": p["radius"]=2
    if mutation=="nan": p["vertices"][0][0]=float("nan")
    if mutation=="total": p["quantity"]=41
    if mutation=="type_count": d["pieces"]=[dict(p,id=str(i)) for i in range(31)]
    with pytest.raises(ValueError): g.validate(d)

def test_signature_rotation_start_and_collinear():
    d=data(); sig=g.family_signature(d)
    t=copy.deepcopy(d); v=t["pieces"][0]["vertices"]
    v.insert(1,[20,0]); t["pieces"][0]["vertices"]=moved(v,37,100,10)
    t["pieces"][0]["vertices"]=t["pieces"][0]["vertices"][2:]+t["pieces"][0]["vertices"][:2]
    assert g.family_signature(t)==sig

def test_signature_quantity_order_ids_and_uniform_scale():
    d=data(); t=copy.deepcopy(d)
    t["pieces"][0]["vertices"]=[[3*x+17,3*y-8] for x,y in t["pieces"][0]["vertices"]]
    t["pieces"][0]["id"]="renamed"
    assert g.family_signature(t)==g.family_signature(d)
    t["pieces"][0]["quantity"]=2
    assert g.family_signature(t)==g.family_signature(d), "demand variants remain same family"

def test_chiral_mirror_not_duplicate():
    d=data(); t=copy.deepcopy(d)
    t["pieces"][0]["vertices"]=[[-x,y] for x,y in reversed(t["pieces"][0]["vertices"])]
    assert g.family_signature(t)!=g.family_signature(d)

def test_different_shape_not_duplicate():
    d=data(); t=copy.deepcopy(d); t["pieces"][0]["vertices"][2][0]+=2
    assert g.family_signature(t)!=g.family_signature(d)

def test_split_and_donor_leakage():
    g.check_lineage([{"id":"a","family":"f","split":"dev","parent_ids":[]},
                     {"id":"b","family":"f","split":"dev","parent_ids":["a"]}])
    with pytest.raises(ValueError): g.check_lineage([
        {"id":"a","family":"f","split":"dev","parent_ids":[]},
        {"id":"b","family":"x","split":"test_locked","parent_ids":[],"donor_parent_ids":["a"]}])
    with pytest.raises(ValueError): g.check_lineage([
        {"id":"a","family":"f","split":"dev","parent_ids":[]},
        {"id":"b","family":"f","split":"test_locked","parent_ids":[]}])
    with pytest.raises(ValueError): g.check_lineage([
        {"id":"b","family":"f","split":"test_locked","parent_ids":[],"seen":True}])
    with pytest.raises(ValueError): g.check_lineage([
        {"id":"b","family":"f","split":"dev","parent_ids":["absent"]}])

@pytest.mark.parametrize("gap,valid",[(1,True),(.9999999,True),(.99999,False),(1.00101,True)])
def test_gap_contract_and_independent_measure(gap,valid):
    # Input precision is compliant. Distance is intentionally diagnostic in output.
    d={"L":6000,"W":1500,"pieces":[{"id":"c","quantity":2,"radius":2}]}
    o={"placements":[{"set_id":0,"piece_id":"c","center":[2,2]},
                      {"set_id":0,"piece_id":"c","center":[6+gap,2]}]}
    assert g.judge(d,o)["valid"] is valid
    assert g.min_gap(d,o)["distance_mm"]==pytest.approx(gap,abs=1e-12)

def test_polygon_circle_gap_and_missing_audit():
    d=data(); o=witness(d)
    assert g.min_gap(d,o)["distance_mm"] is None
    assert g.min_gap(d,None)["reason"]=="missing_witness"
    d={"L":6000,"W":1500,"pieces":[{"id":"p","quantity":1,"vertices":[[0,0],[4,0],[4,4],[0,4]]},{"id":"c","quantity":1,"radius":1}]}
    o={"placements":[{"set_id":0,"piece_id":"p","vertices":d["pieces"][0]["vertices"]},
                     {"set_id":0,"piece_id":"c","center":[5.2,5.6]}]}
    assert g.min_gap(d,o)["distance_mm"]==pytest.approx(1)

def test_input_rotation_preserves_global_witness():
    d=data(); o=witness(d)
    rotated,meta=g.rotate_input(d,seed=42,common_angle=45)
    assert g.judge(rotated,o)["valid"]
    assert meta["angles_deg"]["p"]==45
    assert g.family_signature(rotated)==g.family_signature(d)

def test_witness_missing_piece_mirror_boundary():
    d=data(); o=witness(d); assert g.judge(d,o)["valid"]
    q=copy.deepcopy(o); q["placements"][0]["vertices"]=[[-x,y] for x,y in q["placements"][0]["vertices"]]
    assert not g.judge(d,q)["valid"]
    q=copy.deepcopy(o); q["placements"][0]["vertices"]=moved(d["pieces"][0]["vertices"],dx=5990)
    assert not g.judge(d,q)["valid"]

def test_rigid_symmetry_and_containment():
    d=data(); o=witness(d)
    q=copy.deepcopy(o)
    q["placements"][0]["vertices"]=[[6000-x,1500-y] for x,y in q["placements"][0]["vertices"]]
    assert g.judge(d,q)["valid"]
    q["placements"][0]["vertices"]=moved(q["placements"][0]["vertices"],45)
    assert not g.judge(d,q)["valid"]

def test_mutation_campaign_and_properties():
    result=g.qualify(seed=20261213,property_cases=200)
    import json
    from pathlib import Path
    report=Path('../reports/qualification.json'); report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text(json.dumps(result,indent=2))
    assert result["status"]=="PASS", {"mutation":result["mutation"]["survived"],"properties":result["properties"]["failures"]}
    assert result["mutation"]["eligible"]>=20
    assert result["mutation"]["survived"]==[]
    assert result["mutation"]["killed"]==result["mutation"]["eligible"]
    assert result["checker_sha256"]==g.CHECKER_SHA

def test_fitted_units_seam_quantity_and_curve():
    pattern={"panels":{"front":{"vertices":[[0,0],[4,0],[4,3],[0,3]],
             "edges":[{"endpoints":[0,1]},{"endpoints":[1,2]},{"endpoints":[2,3]},{"endpoints":[3,0]}]}}}
    converted,meta=g.convert_pattern(pattern)
    vertices=converted["pieces"][0]["vertices"]
    assert max(p[0] for p in vertices)-min(p[0] for p in vertices)==40
    assert max(p[1] for p in vertices)-min(p[1] for p in vertices)==30
    assert meta["units_factor"]==10
    assert meta["seam_allowance_applied_mm"]==0
    assert sum(p["quantity"] for p in converted["pieces"])==1
    bad=copy.deepcopy(pattern);bad["panels"]["front"]["edges"][0]["curvature"]={"type":"unknown","params":[1]}
    with pytest.raises(g.Unsupported): g.convert_pattern(bad)
    curved=copy.deepcopy(pattern);curved["panels"]["front"]["edges"][0]["curvature"]={"type":"quadratic","params":[[0.5,-0.1]]}
    result,meta=g.convert_pattern(curved)
    assert len(result["pieces"][0]["vertices"])>4
    assert meta["curve_tolerance_mm"]<=0.05

def test_holes_not_silently_filled():
    p={"panels":{"p":{"vertices":[[0,0],[4,0],[4,4],[0,4]],"holes":[[[1,1],[2,1],[1,2]]],"edges":[]}}}
    with pytest.raises(g.Unsupported):g.convert_pattern(p)


def test_fitted_curve_matches_upstream_cartesian_convention():
    # PatternPathExtractor overrides _flip_y with identity and flips arc sweep;
    # its public outline then negates global y for every panel.
    points=g._edge_points([[0,0],[4,0]],{"endpoints":[0,1],"curvature":{"type":"quadratic","params":[[.5,.25]]}},.001)
    from shapely.geometry import LineString,Point
    assert Point(20,-5).distance(LineString(points))<.002
    points=g._edge_points([[1,1],[5,4]],{"endpoints":[0,1],"curvature":{"type":"quadratic","params":[[.5,.25]]}},.001)
    assert list(points[0])==[10,-10]
    assert list(points[-1])==[50,-40]
    assert Point(26.25,-30).distance(LineString(points))<.002

def test_fitted_circle_upstream_sweep_and_global_reflection():
    points=g._edge_points([[0,0],[4,0]],{"endpoints":[0,1],"curvature":{"type":"circle","params":[3,0,1]}},.001)
    assert max(p[1] for p in points)>7
    assert min(p[1] for p in points)>=-1e-9


