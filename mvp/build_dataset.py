"""Build the MVP remotely after qualification, from pinned authorized snapshots."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
import tarfile
import urllib.request
import zipfile

import gates as g

SEED=20261213
BTC_REV="74dc598ba24ae50e4b483cc6d452a932927db66c"
VINH_REV="56d4b38b3b6b01691a7e9ba48fe17ef51bc9c331"
FITTED_REV="985b4e10198064539f79c832c7b5f0db266e6ae4"
QUOTAS={"dev":{"BTC":60,"Vinh":40},"val":{"BTC":30,"Vinh":20},"test_locked":{"BTC":210,"Vinh":90}}
ROTATIONS={"dev":{"BTC":12,"Vinh":12},"val":{"BTC":6,"Vinh":6},"test_locked":{"BTC":12,"Vinh":12}}

def write_json(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(g.canonical_bytes(obj))

def read_json(path):
    return g.checker.load_json_text(Path(path).read_text(encoding="utf-8-sig"))

def split_pool(pool,seen,seed=SEED,quotas=None,frozen_selection=None):
    quotas=QUOTAS if quotas is None else quotas
    # One canonical per family; a seen source member marks the whole family.
    seen_families={r["family"] for r in pool if r["id"] in seen}
    if frozen_selection is not None:
        byid={r['id']:r for r in pool}
        selected=[]
        for locked in frozen_selection:
            row=byid.get(locked['id'])
            if row is None or any(row[k]!=locked[k] for k in ('source','family')):
                raise ValueError('Frozen selection source/family drift')
            is_seen=row['family'] in seen_families
            if locked['split']=='test_locked' and is_seen:
                raise ValueError('Frozen locked family is now seen; create a new dataset version')
            selected.append({**row,'seen':is_seen,'split':locked['split'],'parent_ids':[]})
        counts=Counter((r['split'],r['source']) for r in selected)
        expected=Counter({(split,source):count for split,items in quotas.items() for source,count in items.items()})
        if counts!=expected or len({r['family'] for r in selected})!=len(selected):
            raise ValueError('Frozen quota/family mismatch')
        g.check_lineage(selected)
        return sorted(selected,key=lambda r:r['id'])
    families=defaultdict(list)
    for row in pool: families[row["family"]].append(row)
    chosen=[]
    for family,rows in sorted(families.items()):
        representative=sorted(rows,key=lambda r:r["id"])[0]
        chosen.append({**representative,"seen":family in seen_families,"parent_ids":[]})
    used=set();selected=[]
    for split in ("test_locked","val","dev"):
        for source,count in quotas.get(split,{}).items():
            eligible=[r for r in chosen if r["source"]==source and r["family"] not in used
                      and (split!="test_locked" or not r["seen"])]
            # Group-balanced deterministic ordering; no outcome-based selection.
            groups=defaultdict(list)
            for row in eligible: groups[row["group"]].append(row)
            rng=random.Random(seed+sum(map(ord,split+source)))
            for group in sorted(groups):
                groups[group].sort(key=lambda r:r["id"]);rng.shuffle(groups[group])
            ordered=[]
            while any(groups.values()):
                for group in sorted(groups):
                    if groups[group]: ordered.append(groups[group].pop())
            if len(ordered)<count:
                raise ValueError(f"Insufficient independent families: {split}/{source}: {len(ordered)} < {count}")
            for row in ordered[:count]:
                selected.append({**row,"split":split});used.add(row["family"])
    return sorted(selected,key=lambda r:r["id"])

def build_pool(pool,out,seen,quotas=None,rotation_quotas=None,seed=SEED,frozen_selection=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    selection=split_pool(pool,seen,seed,quotas,frozen_selection)
    manifest=[];byid={}
    def emit(row,kind="canonical",transform=None):
        d=row["input"];g.validate(d)
        path=(f"data/{row['split']}/{row['id']}.json" if kind=="canonical" else f"robustness/rotation/{row['split']}/{row['id']}.json")
        write_json(out/path,d)
        witness=g.shelf_witness(d)
        witness_path=None;verdict=None
        if witness is not None:
            verdict=g.judge(d,witness)
            if not verdict["valid"]: raise ValueError("Witness failed frozen judge")
            witness_path=f"witness/{row['id']}.json";write_json(out/witness_path,witness)
        audit=g.min_gap(d,witness);audit_path=f"audit/{row['id']}.json";write_json(out/audit_path,audit)
        feat=g.features(d)
        status="FEASIBLE" if witness is not None else "UNKNOWN";proof=None
        if feat["kit_area_mm2"]>9000000:
            status="PROVEN_ZERO";proof={"type":"area","kit_area_mm2":feat["kit_area_mm2"],"sheet_area_mm2":9000000}
        record={k:v for k,v in row.items() if k!="input"}
        record.update(kind=kind,input_path=path,input_sha256=hashlib.sha256((out/path).read_bytes()).hexdigest(),
                      features=feat,feasibility_status=status,proof=proof,witness_path=witness_path,
                      witness_sha256=g.sha(witness) if witness is not None else None,
                      witness_n=verdict["n"] if verdict else None,
                      witness_min_pair_gap_mm=audit["distance_mm"],gap_audit_path=audit_path,
                      seed=seed,transform=transform,checker_sha256=g.CHECKER_SHA)
        manifest.append(record);byid[row["id"]]=row
    for row in selection: emit(row)
    for split,source_counts in (rotation_quotas or {}).items():
        for source,count in source_counts.items():
            candidates=[r for r in selection if r["split"]==split and r["source"]==source
                        and any("vertices" in p for p in r["input"]["pieces"])]
            candidates.sort(key=lambda r:g.sha([seed,"rotation-parent",r["id"]]))
            if len(candidates)<count: raise ValueError("Insufficient polygon rotation parents")
            for i,parent in enumerate(candidates[:count]):
                rotation_seed=seed+int(g.sha(parent["id"])[:8],16)
                rotated,transform=g.rotate_input(parent["input"],rotation_seed,45 if i<count//2 else None)
                row={**parent,"id":parent["id"]+"__rot","input":rotated,"parent_ids":[parent["id"]],
                     "canonical_parent_id":parent["id"]}
                emit(row,"rotation",transform)
    g.check_lineage(manifest)
    (out/"manifest.jsonl").write_bytes(b"".join(g.canonical_bytes(r) for r in sorted(manifest,key=lambda r:r["id"])))
    checks=verify_output(out)
    write_json(out/"verification.json",checks)
    return manifest

def verify_output(out):
    out=Path(out)
    rows=[json.loads(line) for line in (out/"manifest.jsonl").read_text().splitlines()]
    g.check_lineage(rows)
    for r in rows:
        d=read_json(out/r["input_path"]);g.validate(d)
        if hashlib.sha256((out/r["input_path"]).read_bytes()).hexdigest()!=r["input_sha256"]:
            raise ValueError("Input hash drift")
        if r["witness_path"]:
            w=read_json(out/r["witness_path"])
            if not g.judge(d,w)["valid"] or g.sha(w)!=r["witness_sha256"]: raise ValueError("Witness rejudge/hash failed")
            audit=g.min_gap(d,w)
            if audit!=read_json(out/r["gap_audit_path"]): raise ValueError("Gap re-audit mismatch")
        elif r["feasibility_status"]=="FEASIBLE": raise ValueError("No witness")
    if g.checker_hash()!=g.CHECKER_SHA: raise ValueError("Checker drift")
    return {"status":"PASS","rows":len(rows),"canonical":sum(r["kind"]=="canonical" for r in rows),
            "rotations":sum(r["kind"]=="rotation" for r in rows),
            "families":len({r["family"] for r in rows}),"checker_sha256":g.CHECKER_SHA}

def fetch(url):
    request=urllib.request.Request(url,headers={"User-Agent":"ITHack-MVP/1.0"})
    last=None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request,timeout=120) as response: return response.read()
        except Exception as exc: last=exc
    raise RuntimeError(f"Download failed after 3 attempts: {type(last).__name__}") from last

def sources():
    pool=[];inventory=[];snapshots=[]
    btc=fetch(f"https://codeload.github.com/miqua2308/ITHackathon/tar.gz/{BTC_REV}")
    snapshots.append({"source":"BTC","revision":BTC_REV,"archive_sha256":hashlib.sha256(btc).hexdigest()})
    with tarfile.open(fileobj=io.BytesIO(btc),mode="r:gz") as archive:
        for member in archive.getmembers():
            if "/train/" not in member.name or not member.name.endswith(".json") or not member.isfile(): continue
            payload=archive.extractfile(member).read()
            add_source(pool,inventory,"BTC",Path(member.name).stem,"BTC",payload,BTC_REV,member.name)
    archive_path=os.environ.get("MVP_VINH_ARCHIVE_PATH")
    blob=Path(archive_path).read_bytes() if archive_path else fetch(os.environ["MVP_VINH_ARCHIVE_URL"])
    # Git object hash authenticates the signed download independently of URL.
    blob_git_sha=hashlib.sha1(b'blob '+str(len(blob)).encode()+b'\0'+blob).hexdigest()
    if blob_git_sha!='1850a743ec558880173fcbda1ebdaf501477dfd8':
        raise ValueError('Vinh source blob changed')
    snapshots.append({"source":"Vinh","revision":VINH_REV,"archive_sha256":hashlib.sha256(blob).hexdigest()})
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for name in sorted(archive.namelist()):
            if name.endswith(".json"):
                identifier=Path(name).stem
                add_source(pool,inventory,"Vinh",identifier,identifier.rsplit("_",1)[0],archive.read(name),VINH_REV,name)
    return pool,inventory,snapshots

def add_source(pool,inventory,source,identifier,group,payload,revision,path):
    try:
        d=g.checker.load_json_text(payload.decode("utf-8-sig"))
        if not isinstance(d,dict) or not {"L","W","pieces"}.issubset(d):
            inventory.append({"id":identifier,"source":source,"source_path":path,"status":"NOT_INPUT","reason":"Archive metadata or solution, not an input"})
            return
        g.validate(d)
        family=g.family_signature(d)
        row={"id":identifier,"source":source,"group":group,"family":family,"input":d,
             "source_revision":revision,"source_path":path,"source_sha256":hashlib.sha256(payload).hexdigest(),
             "license_reference":"SOURCES.md; reference-only upstream, no license inferred"}
        pool.append(row);inventory.append({k:v for k,v in row.items() if k!="input"})
    except Exception as exc:
        inventory.append({"id":identifier,"source":source,"source_path":path,"status":"REJECTED","reason":str(exc)})

def fitted_canary(out):
    out=Path(out);base=f"https://raw.githubusercontent.com/fittedgenes/GarmentCode-Nesting/{FITTED_REV}/"
    listing=fetch(base+"nesting-assets/patterns_paper98.txt")
    paths=[x.strip() for x in listing.decode().splitlines() if x.strip() and not x.lstrip().startswith("#")]
    if len(paths)!=98 or len(set(paths))!=98: raise ValueError("Canary list not exactly 98 unique cases")
    def convert(path):
        raw_bytes=fetch(base+path);raw=g.checker.load_json_text(raw_bytes.decode())
        row={"id":Path(path).parent.name,"source_path":path,"source_revision":FITTED_REV,
             "source_sha256":hashlib.sha256(raw_bytes).hexdigest(),"source_units_in_meter":raw.get("properties",{}).get("units_in_meter"),
             "split":"canary_only","benchmark":False,"family_seen":True}
        try:
            if raw.get("properties",{}).get("units_in_meter")!=100: raise g.Unsupported("Missing cm unit declaration")
            d,meta=g.convert_pattern(raw)
            target=f"canary/converted/{row['id']}.json";write_json(out/target,d)
            row.update(status="PASS",input_path=target,metadata=meta,features=g.features(d),
                       reason="Raw 2D panel conversion passed; no paper seam allowance added")
        except g.Unsupported as exc: row.update(status="UNSUPPORTED",reason=str(exc))
        except (ValueError,KeyError,TypeError) as exc: row.update(status="NEEDS_REVIEW",reason=str(exc))
        return row
    with ThreadPoolExecutor(max_workers=8) as executor: rows=list(executor.map(convert,paths))
    write_json(out/"canary/report.json",{"revision":FITTED_REV,"list_sha256":hashlib.sha256(listing).hexdigest(),
               "total":len(rows),"counts":dict(Counter(r["status"] for r in rows)),"rows":rows,
               "seam_scope":"Raw sewing contours only, applied allowance 0 mm; upstream nesting config defaults 1 cm. Not equivalent to paper's allowance-added benchmark.",
               "license_scope":"Code MIT; inherited dataset rights require attribution/provenance review before redistribution."})
    return rows

def report(out,rows,inventory,snapshots,canary,qualification,seen):
    out=Path(out);canonical=[r for r in rows if r["kind"]=="canonical"]
    hist={}
    for source in ("BTC","Vinh"):
        for feature in ("types","pieces_per_kit","vertices_max","kit_area_mm2","area_upper_bound","circle_type_fraction"):
            values=[r["features"][feature] for r in canonical if r["source"]==source]
            import numpy as np
            counts,edges=np.histogram(values,bins=10)
            hist[source+"/"+feature]={"counts":counts.tolist(),"edges":edges.tolist()}
    write_json(out/"histograms.json",hist)
    write_json(out/"source_inventory.json",{"snapshots":snapshots,"rows":inventory})
    write_json(out/"qualification.json",qualification)
    write_json(out/"seen_ledger.json",seen)
    summary={"verification":verify_output(out),"splits":dict(Counter(r["split"] for r in canonical)),
             "source_counts":dict(Counter(r["source"] for r in canonical)),
             "statuses":dict(Counter(r["feasibility_status"] for r in rows)),
             "canary":dict(Counter(r["status"] for r in canary)),
             "seen_ids":len(seen["rows"]),"seed":SEED,
             "limits":["family signatures conservatively quantized; no formal near-duplicate completeness",
                       "one-kit shelf witnesses certify feasibility only, not optimum",
                       "Vinh stress families reconstructed from input geometry; unavailable generator ancestry not asserted",
                       "GEOS gap audit independent flow, shared geometry library",
                       "FittedGenes canary not in benchmark; raw seam contour scope, not paper reproduction"]}
    write_json(out/"summary.json",summary)
    text="# MVP dataset — build report\n\n"+json.dumps(summary,indent=2,ensure_ascii=False)
    text+="\n\nBenchmark: PENDING; no performance claims. Protocol 120s, 3 logical CPU, root seeds 42/314159.\n"
    text+="\nSources are pinned in source_inventory.json. Histograms in histograms.json. Qualification scope is the executed campaign.\n"
    (out/"DATASET_REPORT.md").write_text(text)
    (out/"SOURCES.md").write_text(
        "# Sources and rights\n\nBTC miqua2308/ITHackathon @ "+BTC_REV+
        "\nVinhTg/xep-rap-song-song @ "+VINH_REV+
        "\nFittedGenes GarmentCode-Nesting @ "+FITTED_REV+
        "\n\nCode of FittedGenes is MIT; inherited GarmentCodeData is attributed to the authors/ETH, CC BY 4.0 record cited by DATASET_PLAN.md. Exact subset chain not independently cleared: do not commit raw or converted upstream datasets into public source repositories. BTC uses a pinned public snapshot; Vinh uses an authorized private snapshot restored from the encrypted bundle. Absence of a source license is not treated as permission to redistribute. Artifacts are evaluation working copies, not a dataset release.\n"
        "\nNo code/JSON copied from minhkoytech or dpvinh stress repos.\n")
    return summary

def main():
    p=argparse.ArgumentParser();p.add_argument("--out",required=True);p.add_argument("--verify-only",action="store_true");a=p.parse_args()
    out=Path(a.out)
    if a.verify_only:
        print(json.dumps(verify_output(out)));return
    qualification=g.qualify(SEED,2000)
    if qualification["status"]!="PASS": raise ValueError("Qualification failed")
    pool,inventory,snapshots=sources()
    seen=read_json(Path(__file__).with_name("seen_ids.json"))
    seen_ids={r["id"] for r in seen["rows"]}
    selection_path=Path(__file__).with_name('frozen_selection.json')
    selection=read_json(selection_path) if selection_path.exists() else None
    rows=build_pool(pool,out,seen_ids,rotation_quotas=ROTATIONS,frozen_selection=selection)
    if selection is not None:
        actual=hashlib.sha256((out/'manifest.jsonl').read_bytes()).hexdigest()
        if actual!='4225f5acdb20e8f8f2a6e6c7ffbac4823d0d2ef6eb57414d91f9c8685d339664':
            raise ValueError('Frozen MVP manifest drift; do not silently replace evaluated inputs')
    canary=fitted_canary(out)
    summary=report(out,rows,inventory,snapshots,canary,qualification,seen)
    # Freeze input/manifest hashes separately from runtime logs.
    hashes={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(out.rglob("*")) if p.is_file() and p.name!="SHA256SUMS.json"}
    write_json(out/"SHA256SUMS.json",hashes)
    print(json.dumps(summary,indent=2),flush=True)

if __name__=="__main__": main()

