"""Rejudge every sealed raw output and validate the predeclared paired pilot."""
import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
import numpy as np
import gates as g
from build_dataset import read_json,write_json

def validate_table(plan,rows):
    expected={t["task_id"]:t for t in plan["tasks"]}
    if len(expected)!=len(plan["tasks"]):raise ValueError("Duplicate plan task")
    counts=Counter(r["task_id"] for r in rows)
    if set(counts)!=set(expected) or any(n!=1 for n in counts.values()):
        raise ValueError("Incomplete, extra or duplicate task table")
    for row in rows:
        task=expected[row["task_id"]];case=plan["cases"][task["case_id"]]
        if any(row[k]!=task[k] for k in ("case_id","root_seed","solver","block")):
            raise ValueError("Task schedule mismatch")
        if row["budget_seconds"]!=120 or row["logical_cpus"]!=3:
            raise ValueError("Mixed budget/CPU")
        if row["input_sha256"]!=case["input_sha256"] or row["source_manifest_sha256"]!=plan["manifest_sha256"]:
            raise ValueError("Mixed input/manifest")
        if row["checker_sha256"]!=g.CHECKER_SHA:raise ValueError("Mixed checker")
        execution=row["execution"]
        if execution["budget_seconds"]!=120 or len(set(execution["effective_affinity"]))!=3:
            raise ValueError("Execution quota mismatch")
        if execution["status"]=="OK" and execution["wall_seconds"]>120:
            raise ValueError("Late execution mislabeled OK")
    return True

def paired_bootstrap(deltas,seed=20261213,replicates=10000):
    # Rows are independent families, columns are shared root-seed indices.
    values=np.asarray(deltas,dtype=float)
    if values.ndim!=2 or not values.size or not np.isfinite(values).all():
        raise ValueError("Need complete paired family x seed panel")
    rng=np.random.default_rng(seed);n,s=values.shape
    families=rng.integers(0,n,size=(replicates,n))
    seeds=rng.integers(0,s,size=(replicates,n,s))
    samples=values[families[:,:,None],seeds].mean(axis=(1,2))
    return {"mean":float(values.mean()),"ci95":np.quantile(samples,[.025,.975]).tolist(),
            "replicates":replicates,"bootstrap_seed":seed,"families":n,"root_seeds_per_family":s,
            "method":"paired family -> shared seed-index hierarchical bootstrap",
            "scope":"pilot inference only; two seeds do not establish per-case superiority"}

def safe_path(base,relative):
    base=Path(base).resolve();path=(base/relative).resolve()
    if not path.is_relative_to(base):raise ValueError("Artifact path escapes block")
    return path

def rejudge(data,plan,raw):
    data=Path(data);raw=Path(raw);rows=[]
    for rowfile in sorted(raw.rglob("row.json")):
        row=read_json(rowfile);base=rowfile.parent.parent
        case=plan["cases"].get(row["case_id"])
        if case is None:raise ValueError("Unexpected case")
        inp=safe_path(data,case["input_path"])
        if __import__('hashlib').sha256(inp.read_bytes()).hexdigest()!=case["input_sha256"]:
            raise ValueError("Input hash mismatch")
        if row["output_path"] is not None:
            output=safe_path(base,row["output_path"])
            if not output.exists() or __import__('hashlib').sha256(output.read_bytes()).hexdigest()!=row["output_sha256"]:
                raise ValueError("Output hash mismatch")
            verdict=g.checker.check_files(inp,output)
        else:
            verdict={"valid":False,"n":0,"WA":9000000,"utilization":0}
        accepted=row["execution"]["status"]=="OK" and verdict["valid"]
        expected_n=verdict["n"] if accepted else 0
        if accepted!=row["accepted"] or row["n"]!=expected_n:
            raise ValueError("Rejudge/scoring mismatch")
        if row["checker_valid"]!=verdict["valid"] or row["checker_n"]!=verdict["n"]:
            raise ValueError("Stored checker verdict mismatch")
        wa=verdict["WA"] if accepted else 9000000
        utilization=verdict["utilization"] if accepted else 0
        if abs(wa-row["WA"])>1e-6 or abs(utilization-row["utilization"])>1e-12:
            raise ValueError("Stored WA/utilization mismatch")
        rows.append(row)
    validate_table(plan,rows)
    return sorted(rows,key=lambda r:r["task_id"])

def summarize(plan,rows):
    bykey={(r["case_id"],r["solver"],r["root_seed"]):r for r in rows}
    seeds=plan["root_seeds"];solvers=plan["solvers"];cases=plan["cases"]
    totals={};comparisons={}
    for source in ("BTC","Vinh"):
        ids=[i for i in plan["canonical_ids"] if cases[i]["source"]==source]
        for solver in solvers:
            selected=[bykey[i,solver,s] for i in ids for s in seeds]
            totals[source+"/"+solver]={"canonical_cases":len(ids),"runs":len(selected),
                "kits_sum":sum(r["n"] for r in selected),"waste_sum_mm2":sum(r["WA"] for r in selected),
                "mean_utilization":float(np.mean([r["utilization"] for r in selected])),
                "zero_runs":sum(r["n"]==0 for r in selected),"invalid_runs":sum(not r["checker_valid"] for r in selected),
                "execution_status":dict(Counter(r["execution"]["status"] for r in selected))}
        comparisons[source]=paired_bootstrap([[bykey[i,solvers[0],s]["n"]-bykey[i,solvers[1],s]["n"] for s in seeds] for i in ids])
        comparisons[source]["delta_definition"]=solvers[0]+" minus "+solvers[1]
    rotation={}
    for solver in solvers:
        deltas=[]
        for rid in plan["rotation_ids"]:
            cid=cases[rid]["canonical_parent_id"]
            deltas.append([bykey[rid,solver,s]["n"]-bykey[cid,solver,s]["n"] for s in seeds])
        rotation[solver]=paired_bootstrap(deltas)
        rotation[solver]["delta_definition"]="rotated minus canonical, complete paired family/root seed"
        rotation[solver]["zero_rotated_runs"]=sum(bykey[r,solver,s]["n"]==0 for r in plan["rotation_ids"] for s in seeds)
    return {"status":"PASS","runs":len(rows),"rejudged":len(rows),"canonical_runs":len(plan["canonical_ids"])*4,
            "rotation_runs":len(plan["rotation_ids"])*4,"logical_cpus":3,"budget_seconds":120,
            "execution_status":dict(Counter(r["execution"]["status"] for r in rows)),
            "accepted_runs":sum(r["accepted"] for r in rows),"totals":totals,
            "paired_delta_n":comparisons,"rotation_paired_delta_n":rotation,
            "limits":["dev pilot, not locked evaluation or test-distribution estimate",
                      "Vinh root seed labels repetitions; CLI does not expose RNG seed",
                      "two root seeds, third-seed noise diagnostic not run",
                      "different repository hosts; within-family solvers/seeds/rotation share one runner",
                      "WA/utilization are transforms of n on fixed input, not independent evidence"]}

def main():
    p=argparse.ArgumentParser();p.add_argument("--data",required=True);p.add_argument("--plan",required=True);p.add_argument("--raw",required=True);p.add_argument("--out",required=True);a=p.parse_args()
    plan=read_json(a.plan)
    plan_hash=__import__('hashlib').sha256(Path(a.plan).read_bytes()).hexdigest()
    block_rows=[read_json(p) for p in sorted(Path(a.raw).rglob('block.json'))]
    if Counter(r['block'] for r in block_rows)!=Counter(r['block'] for r in plan['blocks']):
        raise ValueError('Missing/duplicate sealed block')
    for block in block_rows:
        expected_count=sum(t['block']==block['block'] for t in plan['tasks'])
        if block['plan_sha256']!=plan_hash or block['tasks']!=expected_count:
            raise ValueError('Sealed block plan/count drift')
    rows=rejudge(a.data,plan,a.raw);summary=summarize(plan,rows)
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    write_json(out/"pilot_summary.json",summary)
    (out/"pilot_rows.jsonl").write_bytes(b"".join(g.canonical_bytes(r) for r in rows))
    (out/"PILOT_REPORT.md").write_text("# Validated MVP pilot\n\n"+json.dumps(summary,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(summary,indent=2),flush=True)
if __name__=="__main__":main()

