"""Continuous block length reconstructed from native output, outside solver wall.

The rejudge reconstructs the same values from hashed raw evidence. Failed,
uncertified or discarded blocks remain explicit missing observations.
"""
import json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lib/m_arch'))
import sblocks as b


def observe_blocks(data,folder,meta,seed):
    log=meta.get('log') or {};attempts={}
    for event in log.get('block_attempts',[]):
        for attempt in event.get('attempts',[event]):
            if attempt.get('folder'):attempts[attempt['folder']]=attempt
    kept_ks={q['k'] for q in log.get('blocks',[]) if 'length' in q}
    rows=[]
    work=Path(folder)/'work'
    if (work/'solver/engine').is_dir():work=work/'solver/engine'
    elif (work/'engine').is_dir():work=work/'engine'
    for native in sorted(work.glob('block_*')):
        if not native.is_dir():continue
        contract=native/'block_contract.json'
        declared={}
        if contract.exists():
            declared=json.loads(contract.read_text());k=declared['k']
        elif (native/'input.json').exists():
            doc=json.loads((native/'input.json').read_text());k=doc['items'][0]['demand']//data['pieces'][0]['quantity']
        else:continue
        attempt=attempts.get(native.name,{})
        row=dict(k=k,seed=attempt.get('seed',declared.get('seed',seed+k-1)),retained=attempt.get('kept',k in kept_ks),
                 valid=False,margin_ok=False,length=None,mm_per_kit=None)
        result=native/'certified_raw.json' if contract.exists() else native/'output/final_kit.json'
        if result.exists():
            try:
                solution=b.st.unnest(json.loads(result.read_text()))
                items,width,height=b.st.tile_from_result(data,solution)
                wide=dict(data,L=math.ceil(max(float(data['L']),width+1)))
                output=b.to_output(wide,b.st.warm_doc(data,items,k));verdict=b.judge(wide,output)
                audit=b.safety.margin_audit(wide,output) if verdict['valid'] else {'margin_ok':False}
                row.update(valid=verdict['valid'] and verdict['n']==k and height<=data['W']+1e-6,
                    margin_ok=audit['margin_ok'],length=width,mm_per_kit=width/k)
            except Exception as error:row['error']=str(error)
        rows.append(row)
    return rows
