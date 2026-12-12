"""Frozen paired pilot. Reuses the existing hard-120s harness without edits."""
import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import sys

import psutil
import gates as g
from build_dataset import read_json,write_json

ROOT=Path(__file__).resolve().parents[1]
SOLVERS=("current_mrr180","vinh")
SEEDS=(42,314159)

def make_plan(rows):
    canon={r["id"]:r for r in rows if r["kind"]=="canonical" and r["split"]=="dev"}
    rotations=[r for r in rows if r["kind"]=="rotation" and r["split"]=="dev"]
    chosen=[];rot=[]
    for source in ("BTC","Vinh"):
        candidates=sorted([r for r in rotations if r["source"]==source],
                          key=lambda r:g.sha(["pilot-rot",r["id"]]))
        if len(candidates)<6:raise ValueError("Need six paired rotations per source")
        selected=candidates[:6];rot.extend(r["id"] for r in selected)
        parents={r["canonical_parent_id"] for r in selected}
        others=[r for r in canon.values() if r["source"]==source and r["id"] not in parents]
        groups=defaultdict(list)
        for r in others:groups[r["group"]].append(r)
        for group in groups:
            groups[group].sort(key=lambda r:g.sha(["pilot-canonical",r["id"]]))
        ordered=[]
        while any(groups.values()):
            for group in sorted(groups):
                if groups[group]:ordered.append(groups[group].pop())
        if len(ordered)<20-len(parents):raise ValueError("Need twenty canonical per source")
        chosen.extend(sorted(parents)+[r["id"] for r in ordered[:20-len(parents)]])
    chosen.sort();rot.sort();byid={r["id"]:r for r in rows}
    tasks=[];blocks=[]
    for index,cid in enumerate(chosen):
        cases=[cid]+[rid for rid in rot if byid[rid]["canonical_parent_id"]==cid]
        block_tasks=[]
        for case in cases:
            for seed in SEEDS:
                for solver in SOLVERS:
                    block_tasks.append({"task_id":f"{case}::{solver}::{seed}","case_id":case,
                                        "solver":solver,"root_seed":seed,"block":index})
        random.Random(20261213+index).shuffle(block_tasks)
        tasks.extend(block_tasks);blocks.append({"block":index,"case_ids":cases,"task_ids":[r["task_id"] for r in block_tasks]})
    return {"version":"MVP_PILOT_V1","budget_seconds":120,"logical_cpus":3,
            "root_seeds":list(SEEDS),"solvers":list(SOLVERS),"canonical_ids":chosen,
            "rotation_ids":rot,"blocks":blocks,"tasks":tasks,
            "seed_scope":"Vinh CLI does not accept seed; root seeds label repeated executions, not controlled Vinh RNG",
            "selection":"40 dev canonical, 20/source; 12 paired rotations, 6/source; fixed before outcomes",
            "failure_scoring":"Frozen harness: timeout/nonzero/invalid/missing output => n=0; no late salvage"}

def file_sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def freeze(data,output):
    data=Path(data)
    rows=[json.loads(x) for x in (data/"manifest.jsonl").read_text().splitlines()]
    plan=make_plan(rows)
    plan["manifest_sha256"]=file_sha(data/"manifest.jsonl")
    names=["lib/m_check/checker.py","lib/m_check/benchmark_fair.py"]
    names.extend(str(p.relative_to(ROOT)).replace('\\','/') for p in sorted((ROOT/'_private').rglob('*.py')) if '__pycache__' not in p.parts)
    names.extend(['mvp/mvp_bench.py','mvp/gates.py'])
    for group in ("m_run","m_rot","m_native","m_geom","m_arch","m_warm"):
        names.extend(str(p.relative_to(ROOT)).replace("\\","/") for p in sorted((ROOT/"lib"/group).rglob("*"))
                     if p.is_file() and p.suffix in (".py","") and "__pycache__" not in p.parts)
    plan["source_sha256"]={name:file_sha(ROOT/name) for name in sorted(set(names))}
    plan["cases"]={r["id"]:r for r in rows if r["id"] in plan["canonical_ids"]+plan["rotation_ids"]}
    write_json(output,plan)
    hashes={str(p.relative_to(data)):file_sha(p) for p in sorted(data.rglob('*')) if p.is_file() and p.name!='SHA256SUMS.json'}
    write_json(data/'SHA256SUMS.json',hashes)
    return plan

def run_block(data,plan_path,index,out):
    data=Path(data).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
    plan=read_json(plan_path)
    if file_sha(data/"manifest.jsonl")!=plan["manifest_sha256"]:raise ValueError("Manifest drift")
    if g.checker_hash()!=g.CHECKER_SHA:raise ValueError("Checker drift")
    for name,expected in plan["source_sha256"].items():
        if file_sha(ROOT/name)!=expected:raise ValueError("Source drift "+name)
    cpus=sorted(psutil.Process().cpu_affinity())
    if len(cpus)<3:raise RuntimeError("Runner has fewer than three logical CPUs; do not lower quota")
    cpus=cpus[:3]
    sys.path.insert(0,str(ROOT/"lib/m_check"))
    from benchmark_fair import run_process,scored_verdict
    os.environ["PS_NATIVE_EXE"]=str(ROOT/"lib/m_warm/bin/rebuilt_irregular")
    block=[t for t in plan["tasks"] if t["block"]==index]
    if not block:raise ValueError("Unknown block")
    for task in block:
        case=plan["cases"][task["case_id"]];inp=data/case["input_path"]
        if file_sha(inp)!=case["input_sha256"]:raise ValueError("Input hash drift")
        folder=out/task["task_id"].replace("::","_");folder.mkdir()
        output=folder/"output.json"
        if task["solver"]=="vinh":
            cmd=[sys.executable,str(ROOT/"_private/solve_layout.py"),"--timed",str(inp),str(output)]
        else:
            cmd=[sys.executable,str(ROOT/"lib/m_run/final_tuned.py"),"--input",str(inp),"--output",str(output),
                 "--budget","120","--seed",str(task["root_seed"]),"--rot-mode","mrr180"]
        execution=run_process(cmd,120,cpus,folder/"process.log")
        verdict=g.checker.check_files(inp,output)
        instance=g.validate(read_json(inp))
        row={**task,**scored_verdict(instance,verdict,execution),"execution":execution,
             "checker_valid":verdict["valid"],"checker_n":verdict["n"],"errors":verdict["errors"][:3],
             "input_sha256":case["input_sha256"],"output_sha256":file_sha(output) if output.exists() else None,
             "output_path":str(output.relative_to(out)) if output.exists() else None,
             "checker_sha256":g.CHECKER_SHA,"budget_seconds":120,"logical_cpus":3,"affinity":cpus,
             "runner":os.environ.get("RUNNER_NAME"),"repository":os.environ.get("GITHUB_REPOSITORY"),
             "run_id":os.environ.get("GITHUB_RUN_ID"),"platform":platform.platform(),
             "source_manifest_sha256":plan["manifest_sha256"],"effective_seed":task["root_seed"] if task["solver"]!="vinh" else None,
             "seed_supported":task["solver"]!="vinh","compactness":"N/A: optional diagnostic not collected"}
        write_json(folder/"row.json",row)
        with (out/"rows.jsonl").open("ab") as f:f.write(g.canonical_bytes(row))
        print(json.dumps({k:row[k] for k in ("task_id","n","accepted")}),flush=True)
    write_json(out/"block.json",{"block":index,"tasks":len(block),"plan_sha256":file_sha(plan_path)})

def main():
    p=argparse.ArgumentParser();p.add_argument("--data",default="output");p.add_argument("--plan",default="mvp/BENCH_PLAN.json")
    p.add_argument("--freeze",action="store_true");p.add_argument("--block",type=int);p.add_argument("--out",default="bench")
    a=p.parse_args()
    if a.freeze:
        plan=freeze(a.data,a.plan);print(json.dumps({"tasks":len(plan["tasks"]),"manifest_sha256":plan["manifest_sha256"]}))
    else:run_block(a.data,a.plan,a.block,a.out)
if __name__=="__main__":main()

