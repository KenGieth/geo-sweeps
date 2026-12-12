"""Dataset gates. Frozen judge is imported read-only; no solver dependencies."""
import copy
from decimal import Decimal
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import random
import sys

import numpy as np
from shapely.geometry import LineString, Point, Polygon

CHECKER_SHA="532d81a27883ace0de6dfa7bacf23809ef32b1f6211a7ba75dbbecee38270f2b"
CHECKER_PATH=Path(__file__).resolve().parents[1]/"lib/m_check/checker.py"
if not CHECKER_PATH.exists():
    CHECKER_PATH=Path(__file__).resolve().parents[1]/"IT_Hackathon_2026_CHECKER_20261210/checker.py"

def checker_hash():
    return hashlib.sha256(CHECKER_PATH.read_bytes()).hexdigest()

def load_checker():
    if checker_hash()!=CHECKER_SHA:
        raise RuntimeError("Frozen checker hash mismatch")
    spec=importlib.util.spec_from_file_location("mvp_frozen_checker",CHECKER_PATH)
    module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module

checker=load_checker()

class Unsupported(ValueError):
    """Geometry cannot be converted within the declared bounds."""

def canonical_bytes(value):
    return (json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))+"\n").encode()

def sha(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()

def validate(data):
    if data.get("L")!=6000 or data.get("W")!=1500:
        raise ValueError("Only fixed contest sheet 6000x1500")
    for piece in data.get("pieces",[]):
        numbers=([piece["radius"]] if "radius" in piece else
                 [v for p in piece.get("vertices",[]) for v in p])
        for v in numbers:
            if type(v) not in (int,float) or not math.isfinite(v):
                raise ValueError("Nonfinite/non-numeric coordinate")
            if Decimal(str(v)).as_tuple().exponent < -6:
                raise ValueError("More than six decimal places")
    return checker.parse_instance(data)

def judge(data,output):
    return checker.check(data,output)

def _clean_vertices(vertices):
    v=np.asarray(vertices,dtype=float)
    while len(v)>3:
        remove=[]
        for i,p in enumerate(v):
            a=p-v[i-1]; b=v[(i+1)%len(v)]-p
            cross=a[0]*b[1]-a[1]*b[0]
            if abs(cross)<=2e-6*(np.linalg.norm(a)+np.linalg.norm(b)) and np.dot(a,b)>=0:
                remove.append(i)
        if not remove or len(v)-len(remove)<3:
            break
        v=np.delete(v,remove,axis=0)
    return v

def _shape_tokens(piece,scale):
    if "radius" in piece:
        return ("circle",round(piece["radius"]/scale,4))
    v=_clean_vertices(piece["vertices"])
    e=np.roll(v,-1,axis=0)-v
    lengths=np.linalg.norm(e,axis=1)
    seq=[]
    for i,a in enumerate(e):
        b=e[(i+1)%len(e)]
        # Signed turns distinguish chiral mirrors; cyclic start is removed.
        cross=a[0]*b[1]-a[1]*b[0]
        seq.append((round(lengths[i]/scale,4),round(math.atan2(cross,np.dot(a,b)),4)))
    cyclic=min(tuple(seq[i:]+seq[:i]) for i in range(len(seq)))
    return ("polygon",cyclic)

def family_signature(data):
    scales=[]
    for p in data["pieces"]:
        if "radius" in p: scales.append(p["radius"])
        else:
            v=_clean_vertices(p["vertices"])
            scales.append(float(np.linalg.norm(np.roll(v,-1,axis=0)-v,axis=1).max()))
    scale=max(scales)
    # Scale, quantity, local pose and labels do not create independent families.
    shapes=sorted(set(_shape_tokens(p,scale) for p in data["pieces"]),key=repr)
    return sha(shapes)

def check_lineage(rows):
    byid={r["id"]:r for r in rows}
    if len(byid)!=len(rows): raise ValueError("Duplicate id")
    family_splits={}
    for r in rows:
        fs=family_splits.setdefault(r["family"],(r["split"],r.get("fold")))
        if fs!=(r["split"],r.get("fold")): raise ValueError("Family crosses split/fold")
        if r.get("seen") and r["split"]=="test_locked": raise ValueError("Seen locked family")
        for parent in r.get("parent_ids",[])+r.get("donor_parent_ids",[]):
            if parent not in byid: raise ValueError("Unresolved parent/donor")
            q=byid[parent]
            if (q["split"],q.get("fold"))!=(r["split"],r.get("fold")):
                raise ValueError("Parent/donor crosses split/fold")
            if q.get("seen") and r["split"]=="test_locked": raise ValueError("Seen donor")
    return True

def rotate_input(data,seed,common_angle=None):
    rng=random.Random(seed)
    result=copy.deepcopy(data); angles={}
    for p in result["pieces"]:
        if "vertices" not in p: continue
        angle=common_angle if common_angle is not None else rng.uniform(0,360)
        c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
        points=np.asarray(p["vertices"],dtype=float)
        v=points@np.array([[c,s],[-s,c]])
        # Local translation only; world witness need not change.
        v-=v.min(axis=0)
        p["vertices"]=[[round(float(x),6),round(float(y),6)] for x,y in v]
        angles[p["id"]]=angle
    validate(result)
    return result,{"angles_deg":angles,"seed":seed,"rounding_decimals":6,
                   "performance_labels_reusable":False}

def min_gap(data,output):
    if output is None: return {"distance_mm":None,"reason":"missing_witness"}
    parts={p["id"]:p for p in data["pieces"]}
    objects=[]
    for r in output["placements"]:
        p=parts[r["piece_id"]]
        objects.append((Point(r["center"]) if "radius" in p else Polygon(r["vertices"]),
                        p.get("radius",0)))
    if len(objects)<2: return {"distance_mm":None,"reason":"fewer_than_two_placements"}
    best=math.inf; pair=None
    # Separate direct all-pairs flow on serialized geometry, not the judge's
    # SVD-fitted objects, STRtree, GAP comparison or circle approximation.
    for i,(a,ar) in enumerate(objects):
        for j in range(i+1,len(objects)):
            b,br=objects[j]
            distance=max(0.0,float(a.distance(b))-ar-br)
            if distance<best: best,pair=distance,[i,j]
    return {"distance_mm":best,"pair":pair,"reason":None,
            "method":"serialized-direct-all-pairs GEOS + analytic radii",
            "independence":"separate logic; shared GEOS, not an independent numeric oracle",
            "witness_sha256":sha(output)}

def features(data):
    instance=validate(data)
    polygons=[Polygon(p["vertices"]) for p in data["pieces"] if "vertices" in p]
    return {"types":len(data["pieces"]),"pieces_per_kit":sum(p["quantity"] for p in data["pieces"]),
            "kit_area_mm2":instance.kit_area,"area_upper_bound":math.floor(9000000/instance.kit_area),
            "vertices_max":max([len(p["vertices"]) for p in data["pieces"] if "vertices" in p]+[0]),
            "circle_type_fraction":sum("radius" in p for p in data["pieces"])/len(data["pieces"]),
            "convexity_min":min([p.area/p.convex_hull.area for p in polygons]+[1])}

def shelf_witness(data):
    """Deterministic one-kit bounding-box construction, not a performance solver."""
    records=[]
    for p in data["pieces"]:
        for _ in range(p["quantity"]):
            if "radius" in p:
                v=None; w=h=2*p["radius"]
            else:
                v=np.asarray(p["vertices"],dtype=float)
                v=v-v.min(axis=0); w,h=v.max(axis=0)
                if h>1500 and w<=1500:
                    v=np.column_stack([-v[:,1],v[:,0]]);v-=v.min(axis=0);w,h=v.max(axis=0)
            records.append((h,w,p,v))
    records.sort(key=lambda x:(-x[0],-x[1],x[2]["id"]))
    placements=[]; x=y=rowh=0.0
    for h,w,p,v in records:
        if w>6000 or h>1500: return None
        if x+w>6000: x=0.0; y+=rowh+1.01; rowh=0.0
        if y+h>1500: return None
        r={"set_id":0,"piece_id":p["id"]}
        if v is None: r["center"]=[round(x+p["radius"],6),round(y+p["radius"],6)]
        else: r["vertices"]=[[round(float(a+x),6),round(float(b+y),6)] for a,b in v]
        placements.append(r);x+=w+1.01;rowh=max(rowh,h)
    result={"placements":placements}
    return result if judge(data,result)["valid"] else None

def _bezier_flatten(ctrl,tol,depth=0):
    line=LineString([ctrl[0],ctrl[-1]])
    if max(Point(p).distance(line) for p in ctrl)<=tol:
        return [ctrl[0],ctrl[-1]]
    if depth>=20: raise Unsupported("Curve subdivision limit")
    levels=[np.asarray(ctrl,dtype=float)]
    while len(levels[-1])>1: levels.append((levels[-1][:-1]+levels[-1][1:])/2)
    left=[a[0] for a in levels];right=[a[-1] for a in reversed(levels)]
    return _bezier_flatten(left,tol,depth+1)[:-1]+_bezier_flatten(right,tol,depth+1)

def _edge_points(vertices,edge,tolerance):
    a,b=[np.asarray(vertices[i],dtype=float)*10 for i in edge["endpoints"]]
    curve=edge.get("curvature")
    if not curve: return [a,b]
    if isinstance(curve,list): kind,params="quadratic",[curve]
    else: kind,params=curve["type"],curve["params"]
    delta=b-a;perp=np.array([-delta[1],delta[0]])
    if kind in ("quadratic","cubic"):
        if kind=="quadratic" and len(params)==2 and isinstance(params[0],(float,int)):
            params=[params]
        if len(params)!=(1 if kind=="quadratic" else 2):
            raise Unsupported("Wrong Bezier control count")
        # Matches GarmentCode BasicPattern: flip relative control y before rel_to_abs_2d.
        controls=[a]+[a+p[0]*delta-p[1]*perp for p in params]+[b]
        return _bezier_flatten(controls,tolerance)
    if kind=="circle":
        radius,large,right=params;radius=float(radius)*10
        chord=float(np.linalg.norm(delta))
        if radius<chord/2-1e-7 or radius<=0: raise Unsupported("Invalid circular arc radius")
        # Raw local Cartesian convention from BasicPattern._edge_as_curve,
        # not the screen-y reflected PatternPathExtractor.
        sweep=not bool(right)
        normal=perp/chord
        offset=math.sqrt(max(0,radius*radius-chord*chord/4))
        center=(a+b)/2+(1 if bool(large)!=sweep else -1)*offset*normal
        start=math.atan2(*(a-center)[::-1]);end=math.atan2(*(b-center)[::-1])
        angle=(end-start)%(2*math.pi) if sweep else -((start-end)%(2*math.pi))
        step=2*math.acos(max(-1,min(1,1-tolerance/radius)))
        count=max(1,math.ceil(abs(angle)/step))
        return [a]+[center+radius*np.array([math.cos(start+angle*i/count),math.sin(start+angle*i/count)]) for i in range(1,count)]+[b]
    raise Unsupported("Unknown curvature "+str(kind))

def convert_pattern(raw,tolerance_mm=0.05):
    properties=raw.get("properties",{})
    if properties and properties.get("units_in_meter")!=100: raise Unsupported("Unverified source units")
    if properties.get("curvature_coords","relative")!="relative": raise Unsupported("Absolute curvature coordinates")
    panels=raw.get("pattern",raw).get("panels")
    if not isinstance(panels,dict) or not panels: raise Unsupported("No panels")
    pieces=[];mapping={};max_error=tolerance_mm+math.sqrt(2)*0.5e-6
    for name,panel in sorted(panels.items()):
        if panel.get("holes") or panel.get("components"): raise Unsupported("Holes/multiple components")
        edges=panel.get("edges",[])
        if not edges: raise Unsupported("Missing ordered edge loop")
        outline=[]
        for i,e in enumerate(edges):
            if e["endpoints"][1]!=edges[(i+1)%len(edges)]["endpoints"][0]:
                raise Unsupported("Noncontiguous edge loop")
            outline.extend(_edge_points(panel["vertices"],e,tolerance_mm)[:-1])
        v=[[round(float(x),6),round(float(y),6)] for x,y in outline]
        if len(v)>256: raise Unsupported("More than 256 vertices at locked tolerance")
        poly=Polygon(v)
        if not poly.is_valid or poly.area<=0: raise Unsupported("Invalid discretized panel")
        if not poly.exterior.is_ccw: v.reverse()
        pieces.append({"id":name,"quantity":1,"vertices":v});mapping[name]=name
    d={"L":6000,"W":1500,"pieces":pieces}
    try: validate(d)
    except ValueError as exc: raise Unsupported(str(exc)) from exc
    return d,{"units_factor":10,"source_units":"cm","target_units":"mm","source_panel_count":len(panels),
              "panel_mapping":mapping,"quantity_policy":"one record per source panel, no mirror merging",
              "seam_allowance_applied_mm":0,"seam_policy":"raw sewing contour only; no extra seam allowance",
              "curve_tolerance_mm":tolerance_mm,"curve_error_bound_mm":max_error,
              "translation_rotation_3d":"ignored: source local 2D panels",
              "curve_convention":"BasicPattern local Cartesian, controls flip relative y; SVG circle sweep=not right"}

def qualify(seed=20261213,property_cases=200):
    from qualification import run
    return run(seed,property_cases)


