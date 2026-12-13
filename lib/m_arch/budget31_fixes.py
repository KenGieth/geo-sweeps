"""Own deadline and active-composition fixes; shared reference adapters unchanged."""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time
import sblocks as b


def select_refinement(blocks, seq):
    counts=[sum(block is active for active in seq) for block in blocks]
    used=[i for i,n in enumerate(counts) if n]
    if not used:return None,dict(reason='no_active_block')
    index=max(used,key=lambda i:(counts[i]*blocks[i]['length'],counts[i],-i))
    block=blocks[index];copies=counts[index]
    return index,dict(k=block['k'],copies=copies,contribution_mm=copies*block['length'],
        kits_in_composition=copies*block['k'],expected_mm_for_one_percent=copies*block['length']*.01)


def patch_deadline(source):
    old='while n_iter_no_improvement < self.config.iter_no_imprv_limit {'
    if source.count(old)!=1:raise ValueError('Unexpected pinned upstream separator')
    return source.replace(old,'while n_iter_no_improvement < self.config.iter_no_imprv_limit && !term.kill() {')


def prepare_grow(data,seq,target,slide_deadline=0.):
    # Preserve the caller's placement policy; the widened audit certifies raw
    # geometry, not the native importer's conservative collision model.
    items=b.place_blocks(data,seq,slide_deadline,extra=b.GROW_EXTRA)
    doc=b.st.warm_doc(data,items,target)
    width=doc['solution']['strip_width']
    wide=dict(data,L=math.ceil(max(float(data['L']),width+1.)))
    out=b.to_output(wide,doc)
    verdict=b.judge(wide,out)
    margin=b.safety.margin_audit(wide,out) if verdict['valid'] else {'margin_ok':False}
    valid=verdict['valid'] and margin['margin_ok']
    return (doc if valid else None),dict(width=width,valid=valid,margin=margin,slide=slide_deadline>0.)


def run_cli(doc,folder,seconds,seed,target,workers,shrink_step):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
    (folder/'input.json').write_text(json.dumps(doc),encoding='utf8')
    env=dict(os.environ,SPARROW_TARGET_WIDTH=repr(float(target)),SPARROW_SHRINK_STEP=repr(float(shrink_step)))
    exe=os.environ.get('SPARROW_GROW_EXE',str(b.sw.EXE))
    command=[exe,'-i','input.json','-e',str(max(1,int(seconds)-4)),'-c','0','-s',str(seed),'--workers',str(workers)]
    t0=time.perf_counter();sent=False;killed=False
    with (folder/'process.log').open('w',encoding='utf8') as stream:
        process=subprocess.Popen(command,cwd=folder,env=env,stdout=stream,stderr=subprocess.STDOUT)
        try:process.wait(timeout=max(.1,seconds-2))
        except subprocess.TimeoutExpired:
            sent=True;process.send_signal(signal.SIGINT)
            try:process.wait(timeout=max(.1,min(2.,seconds-(time.perf_counter()-t0))))
            except subprocess.TimeoutExpired:
                killed=True;process.kill();process.wait(timeout=1)
    out=folder/'output/final_kit.json'
    result=json.loads(out.read_text()) if out.exists() and not killed else None
    return result,dict(cli_seconds=time.perf_counter()-t0,returncode='timeout' if killed else process.returncode,
        stop_signal_sent=sent,hard_killed=killed,output_exists=out.exists())
