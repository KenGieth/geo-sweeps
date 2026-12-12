"""Add independently checked one-kit certificates from pinned upstream previews."""
import argparse
from collections import Counter
import copy
import hashlib
import json
import math
from pathlib import Path
import zipfile
import numpy as np
import gates as g
from build_dataset import read_json,write_json,VINH_REV

def _first_kit(preview):
    try:
        placements=preview["solution"]["placements"]
        if not isinstance(placements,list) or not placements:return None
        sid=placements[0]["set_id"]
        selected=copy.deepcopy([r for r in placements if r["set_id"]==sid])
        for r in selected:
            for field in ("vertices","center"):
                if field not in r:continue
                if field=="center":r[field]=[round(float(x),6) for x in r[field]]
                else:r[field]=[[round(float(x),6) for x in point] for point in r[field]]
        return {"placements":selected}
    except (KeyError,TypeError,ValueError,OverflowError):return None

def _proper_pose_from_hint(data,candidate,bound_mm=0.001):
    """Construct SO(2) poses from long corresponding chords, independently of judge SVD."""
    result=copy.deepcopy(candidate);pieces={p['id']:p for p in data['pieces']}
    for record in result['placements']:
        piece=pieces.get(record['piece_id'])
        if piece is None:return None
        if 'vertices' not in piece:continue
        x=np.asarray(piece['vertices'],dtype=float);y=np.asarray(record.get('vertices',[]),dtype=float)
        if x.shape!=y.shape:return None
        cx=x.mean(axis=0);cy=y.mean(axis=0)
        i=int(np.argmax(np.linalg.norm(x-cx,axis=1)))
        j=int(np.argmax(np.linalg.norm(x-x[i],axis=1)))
        a,b=x[j]-x[i],y[j]-y[i]
        if np.linalg.norm(a)==0 or np.linalg.norm(b)==0:return None
        angle=math.atan2(b[1],b[0])-math.atan2(a[1],a[0])
        c,s=math.cos(angle),math.sin(angle)
        transformed=(x-cx)@np.array([[c,s],[-s,c]])+cy
        serialized=np.round(transformed,6)
        distance=float(np.linalg.norm(serialized-y,axis=1).max())
        if not math.isfinite(distance) or distance>bound_mm:return None
        record['vertices']=serialized.tolist()
    return result

def pick_one_kit(data,preview):
    candidate=_first_kit(preview)
    if candidate is None:return None
    verdict=g.judge(data,candidate)
    if verdict['valid'] and verdict['n']==1:return candidate
    codes={e['code'] for e in verdict['errors']}
    if not codes or not codes.issubset({'RIGID'}):return None
    normalized=_proper_pose_from_hint(data,candidate)
    if normalized is None:return None
    checked=g.judge(data,normalized)
    return normalized if checked['valid'] and checked['n']==1 else None

def apply(dataset,archive_path):
    root=Path(dataset);manifest=root/"manifest.jsonl";frozen=manifest.read_bytes()
    base=[json.loads(line) for line in frozen.decode().splitlines()]
    rows=copy.deepcopy(base);attempts=[]
    with zipfile.ZipFile(archive_path) as archive:
        lookup={Path(name).stem:name for name in archive.namelist() if "/previews/" in name and name.endswith(".json")}
        for row in rows:
            if row["source"]!="Vinh" or row["feasibility_status"]!="UNKNOWN":continue
            parent=row.get("canonical_parent_id",row["id"])
            if parent not in lookup:
                attempts.append({"id":row["id"],"status":"NO_PREVIEW"});continue
            payload=archive.read(lookup[parent]);preview=g.checker.load_json_text(payload.decode("utf-8-sig"))
            input_path=root/row["input_path"];data=read_json(input_path);g.validate(data)
            if hashlib.sha256(input_path.read_bytes()).hexdigest()!=row["input_sha256"]:
                raise ValueError("Input drift before witness addendum")
            candidate=pick_one_kit(data,preview)
            if candidate is None:
                raw=_first_kit(preview)
                verdict=g.judge(data,raw) if raw else None
                attempts.append({"id":row["id"],"status":"FIRST_KIT_REJECTED",
                                 "errors":verdict["errors"][:3] if verdict else ["missing/schema"]})
                continue
            witness_path=f"witness_addendum/{row['id']}.json";write_json(root/witness_path,candidate)
            serialized=read_json(root/witness_path)
            verdict=g.judge(data,serialized)
            if not verdict["valid"] or verdict["n"]!=1:raise ValueError("Serialized addendum witness rejected")
            audit=g.min_gap(data,serialized);audit_path=f"audit_addendum/{row['id']}.json";write_json(root/audit_path,audit)
            row.update(feasibility_status="FEASIBLE",witness_path=witness_path,witness_sha256=g.sha(serialized),
                       witness_n=1,witness_min_pair_gap_mm=audit["distance_mm"],gap_audit_path=audit_path,
                       witness_source={"kind":"first complete set from upstream preview, not an optimization label",
                                       "revision":VINH_REV,"path":lookup[parent],
                                       "preview_sha256":hashlib.sha256(payload).hexdigest(),
                                       "serialization_decimals":6})
            original=_first_kit(preview)
            direct=g.judge(data,original)
            row['witness_source']['pose_mode']='serialized_upstream_subset' if direct['valid'] else 'bounded_proper_pose_from_serialized_hint'
            if not direct['valid']:
                displacements=[float(np.linalg.norm(np.asarray(new['vertices'])-np.asarray(old['vertices']),axis=1).max())
                               for old,new in zip(original['placements'],serialized['placements']) if 'vertices' in new]
                row['witness_source']['normalization_bound_mm']=0.001
                row['witness_source']['max_normalization_displacement_mm']=max(displacements,default=0)
            attempts.append({"id":row["id"],"status":"PROMOTED"})
    if manifest.read_bytes()!=frozen:raise ValueError("Frozen manifest was modified")
    g.check_lineage(rows)
    for old,new in zip(base,rows):
        if any(old[k]!=new[k] for k in ("id","family","split","input_path","input_sha256")):
            raise ValueError("Addendum changed frozen case identity")
    certified=root/"manifest_certified.jsonl"
    certified.write_bytes(b"".join(g.canonical_bytes(r) for r in rows))
    report={"status":"PASS","frozen_manifest_sha256":hashlib.sha256(frozen).hexdigest(),
            "certified_manifest_sha256":hashlib.sha256(certified.read_bytes()).hexdigest(),
            "input_changes":0,"split_changes":0,"frozen_manifest_changes":0,
            "promoted":sum(r["status"]=="PROMOTED" for r in attempts),
            "base_counts":dict(Counter(r["feasibility_status"] for r in base)),
            "certified_counts":dict(Counter(r["feasibility_status"] for r in rows)),
            "remaining_unknown":[r["id"] for r in rows if r["feasibility_status"]=="UNKNOWN"],
            "attempts":attempts,"checker_sha256":g.CHECKER_SHA,
            "scope":"feasibility certificates only; no solver scores, input edits or benchmark reruns"}
    write_json(root/"WITNESS_ADDENDUM.json",report)
    if (root/"summary.json").exists():
        summary=read_json(root/"summary.json")
        summary["base_statuses"]=report["base_counts"];summary["statuses"]=report["certified_counts"]
        summary["certification_manifest"]="manifest_certified.jsonl"
        summary["frozen_benchmark_manifest"]="manifest.jsonl"
        summary["witness_addendum_promoted"]=report["promoted"]
        write_json(root/"summary.json",summary)
        (root/"DATASET_REPORT.md").write_text("# Certified MVP dataset\n\n"+json.dumps(summary,indent=2,ensure_ascii=False)+
            "\n\nWitness addendum preserves every input and the frozen benchmark manifest. See WITNESS_ADDENDUM.json.\n")
    hashes={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and p.name!="SHA256SUMS.json"}
    write_json(root/"SHA256SUMS.json",hashes)
    return report

def main():
    p=argparse.ArgumentParser();p.add_argument("--data",required=True);p.add_argument("--archive",required=True);a=p.parse_args()
    report=apply(a.data,a.archive)
    print(json.dumps({k:report[k] for k in ("status","promoted","certified_counts","input_changes","frozen_manifest_changes")}))
if __name__=="__main__":main()

