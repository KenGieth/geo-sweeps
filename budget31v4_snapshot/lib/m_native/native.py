"""Native PackingSolver adapter, using the unchanged contest geometry/decoder primitives.

Engine: fontanf/packingsolver, MIT, commit and binary pinned in sources/.
This adapter is based on our geometry-fixed pipeline; no engine code is reimplemented.
"""
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).parent.resolve()
FIT=ROOT.parent/'m_geom'
JUDGE=ROOT.parent/'m_check'
ASSET=ROOT.parent/'m_e2e'
sys.path.insert(0,str(FIT));import pipeline as core
sys.path.insert(0,str(JUDGE));from checker import check as judge
EXE=ASSET/'external/packingsolver/packingsolver-windows-x64/packingsolver_irregular.exe'
FINE=['--initial-maximum-approximation-ratio','0.01','--minimum-maximum-approximation-ratio','0.0005','--maximum-approximation-ratio-factor','0.5']
PROFILES={
    'auto_open':dict(objective='open-dimension-x',flags=[]),
    'auto_feasible':dict(objective='feasibility',flags=[]),
    'tree_open':dict(objective='open-dimension-x',flags=['--use-tree-search','1']),
    'tree_open_fine':dict(objective='open-dimension-x',flags=['--use-tree-search','1']+FINE),
    'tree_feasible_fine':dict(objective='feasibility',flags=['--use-tree-search','1']+FINE),
    'tree_open_exact':dict(objective='open-dimension-x',flags=['--use-tree-search','1','--initial-maximum-approximation-ratio','0','--minimum-maximum-approximation-ratio','0']),
    'local_feasible':dict(objective='feasibility',flags=['--use-local-search-direct-trigonometry','1']),
    'periodic_feasible':dict(objective='feasibility',flags=['--use-tree-search-periodic-packing','1']),
    'spaces_feasible':dict(objective='feasibility',flags=['--use-tree-search-maximal-spaces','1']),
}


def build_instance(data,n,objective):
    if not isinstance(n,int) or n<=0:raise ValueError('target must be a positive integer')
    if objective not in ('feasibility','open-dimension-x'):raise ValueError('unsupported objective')
    instance={'objective':objective,'parameters':{'item_item_minimum_spacing':core.GAP,'item_bin_minimum_spacing':0},
        'bin_types':[{'type':'rectangle','width':data['L'],'height':data['W'],'copies':1}],'item_types':[]}
    for p in data['pieces']:
        item={'copies':n*p['quantity'],'allowed_rotations':[{'start':0,'end':360,'mirror':False}]}
        if 'radius' in p:item.update(type='circle',radius=p['radius'])
        else:item.update(type='polygon',vertices=[{'x':x,'y':y} for x,y in p['vertices']])
        instance['item_types'].append(item)
    return instance


def decode(data,certificate):
    if certificate is None:return {'placements':[]}
    if not isinstance(certificate,dict) or not isinstance(certificate.get('bins'),list) or len(certificate['bins'])>1:
        raise ValueError('invalid one-sheet native certificate')
    placed=[]
    for bin_ in certificate['bins']:
        for pi in bin_.get('items',[]):
            if pi.get('mirror',False):raise ValueError('mirrored item prohibited')
            idx=pi['id']
            if type(idx) is not int or not 0<=idx<len(data['pieces']):raise ValueError('invalid item id')
            p=data['pieces'][idx];q={'piece_id':p['id']}
            if 'radius' in p:q['center']=[pi['x'],pi['y']]
            else:q['vertices']=core.transform(p['vertices'],pi['angle'],[pi['x'],pi['y']]).tolist()
            placed.append(q)
    return core.crop_layout(data,placed)


def run_native(data,n,seconds,seed,folder,profile,verbosity=0):
    config=PROFILES[profile];folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
    instance=folder/'instance.json';certificate=folder/'certificate.json'
    instance.write_text(json.dumps(build_instance(data,n,config['objective'])),encoding='utf8')
    command=[str(EXE),'--input',str(instance),'--certificate',str(certificate),'--time-limit',str(seconds),
             '--seed',str(seed),'--verbosity-level',str(verbosity)]+config['flags']
    (folder/'command.json').write_text(json.dumps(command,indent=2),encoding='utf8')
    start=time.perf_counter();timed_out=False
    try:
        process=subprocess.run(command,capture_output=True,text=True,timeout=seconds+2)
        log=process.stdout+process.stderr
        (folder/'solver.log').write_text(log,encoding='utf8')
        if process.returncode!=0:raise RuntimeError(f'PackingSolver exit {process.returncode}: {log[-500:]}')
    except subprocess.TimeoutExpired as exc:
        timed_out=True
        stdout=exc.stdout or b'';stderr=exc.stderr or b''
        log=(stdout.decode(errors='replace') if isinstance(stdout,bytes) else stdout)+(stderr.decode(errors='replace') if isinstance(stderr,bytes) else stderr)
    (folder/'solver.log').write_text(log,encoding='utf8')
    cert=json.loads(certificate.read_text()) if certificate.exists() else None
    output=decode(data,cert)
    return dict(output=output,profile=profile,target_n=n,seed=seed,seconds_requested=seconds,
                worker_seconds=time.perf_counter()-start,native_timeout=timed_out,
                status='certificate' if cert else 'no_feasible_certificate')
