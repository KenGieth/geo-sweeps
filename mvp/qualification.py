"""Reproducible qualification on temporary mutants, hand-derived corpus, properties."""
import copy
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import random
import sys
import tempfile
import numpy as np
import gates as g
from frozen_corpus import corpus

def oracle_rows():
    rows=corpus()
    # Dedicated precision-compliant gap and fixed-sheet fixtures supplement corpus.
    return [r for r in rows if "raw_output" not in r]

def failures(module,rows):
    bad=[]
    for row in rows:
        try:
            verdict=module.check(row["input"],row["output"])
            expected=row["expected"]
            correct=verdict["valid"]==expected["valid"] and verdict["n"]==expected["n"]
            if expected.get("required_error"):
                correct &= expected["required_error"] in {e["code"] for e in verdict["errors"]}
            fixed_instance=g.checker.parse_instance(row["input"])
            correct &= abs(verdict["WA"]-(fixed_instance.length*fixed_instance.width-expected["n"]*fixed_instance.kit_area))<1e-6
        except Exception as exc:
            bad.append({"id":row["id"],"exception":type(exc).__name__});continue
        if not correct: bad.append({"id":row["id"],"actual_valid":verdict["valid"],"actual_n":verdict["n"]})
    return bad

def run(seed,property_cases):
    source=g.CHECKER_PATH.read_text()
    rows=oracle_rows()
    original_failures=failures(g.checker,rows)
    if original_failures: raise AssertionError(original_failures)
    changes=[
      ("gap_zero","GAP = 1.0","GAP = 0.0"),
      ("gap_two","GAP = 1.0","GAP = 2.0"),
      ("epsilon_zero","EPSILON = 1e-6","EPSILON = 0.0"),
      ("epsilon_large","EPSILON = 1e-6","EPSILON = .01"),
      ("silence_errors","if len(errors) < 100:","if len(errors) < 0:"),
      ("all_bad_set_ids","if not _integer(sid) or","if True or"),
      ("double_counts","counts[sid][pid] += 1","counts[sid][pid] += 2"),
      ("ignore_incomplete","if count != expected:","if False:"),
      ("ignore_separation","if not math.isfinite(distance) or distance < GAP-EPSILON:","if False:"),
      ("ignore_boundary","if bounds[0] < -EPSILON or bounds[1] < -EPSILON or bounds[2] > instance.length+EPSILON or bounds[3] > instance.width+EPSILON:","if False:"),
      ("force_improper","if np.linalg.det(u@vt) < 0:","if True:"),
      ("ignore_rigidity","residual > EPSILON:","residual > 1e10:"),
      ("circle_radius_zero","geom, radius = Point(center), piece.radius","geom, radius = Point(center), 0.0"),
      ("all_circles_schema_fail",'if "vertices" in record:','if True:'),
      ("all_polygons_schema_fail",'if "center" in record:','if True:'),
      ("wrong_placements_schema",'not isinstance(output.get("placements"), list)','not isinstance(output.get("placements"), dict)'),
      ("wrong_WA","area-n*instance.kit_area","area+n*instance.kit_area"),
      ("count_placements_as_kits","n = len(counts) if valid else 0","n = len(placements) if valid else 0"),
      ("always_valid","valid = not errors","valid = True"),
      ("interior_left_margin","bounds[0] < -EPSILON","bounds[0] < 1"),
      ("never_count_kits","n = len(counts) if valid else 0","n = 0"),
      ("wrong_expected_quantity","p.identifier: p.quantity for p in instance.pieces.values()","p.identifier: p.quantity+1 for p in instance.pieces.values()"),
    ]
    mutants=[]
    with tempfile.TemporaryDirectory(prefix="mvp-checker-mutants-") as temp:
        for name,old,new in changes:
            if source.count(old)!=1: raise AssertionError((name,source.count(old)))
            text=source.replace(old,new)
            path=Path(temp)/(name+".py");path.write_text(text)
            spec=importlib.util.spec_from_file_location("mut_"+name,path)
            module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
            try:
                spec.loader.exec_module(module)
                mismatch=failures(module,rows)
                mutants.append({"id":name,"classification":"non_equivalent_reachable" if mismatch else "unclassified",
                                "status":"killed" if mismatch else "survived","counterexample":mismatch[:1]})
            except SyntaxError as exc:
                mutants.append({"id":name,"classification":"uncompilable","status":"excluded","reason":str(exc)})
            finally: sys.modules.pop(spec.name,None)
    rng=random.Random(seed)
    property_failures=[]
    for i in range(property_cases):
        d={"L":6000,"W":1500,"pieces":[{"id":"p","quantity":1,"vertices":[[0,0],[40,0],[31,17],[0,23]]}]}
        angle=rng.uniform(0,360);c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
        v=np.asarray(d["pieces"][0]["vertices"])@np.array([[c,s],[-s,c]])+[100,100]
        o={"placements":[{"set_id":i,"piece_id":"p","vertices":v.tolist()}]}
        q=copy.deepcopy(o);q["placements"][0]["vertices"]=[[float(6000-x),float(1500-y)] for x,y in v]
        if not g.judge(d,o)["valid"] or not g.judge(d,q)["valid"]:
            property_failures.append(i)
        r,_=g.rotate_input(d,seed+i)
        if not g.judge(r,o)["valid"]: property_failures.append(i)
    survivors=[m["id"] for m in mutants if m["status"]=="survived"]
    eligible=sum(m["status"]!="excluded" for m in mutants)
    killed=sum(m["status"]=="killed" for m in mutants)
    if g.checker_hash()!=g.CHECKER_SHA: raise AssertionError("Checker changed")
    return {"status":"PASS" if not survivors and not property_failures else "FAIL",
            "checker_sha256":g.checker_hash(),"seed":seed,"oracle_cases":len(rows),
            "properties":{"trials":property_cases,"relations_per_trial":3,"failures":property_failures,
                          "scope":"tested campaign only; not a global correctness proof"},
            "mutation":{"eligible":eligible,"killed":killed,"survived":survivors,
                        "score":killed/eligible,"equivalent":[],"unreachable":[],"details":mutants}}

