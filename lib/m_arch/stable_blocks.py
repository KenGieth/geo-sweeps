"""Preserve feasible cold block results within their original time slices.

Uses our existing one-condition deadline binary; no heuristic/seed/k retuning.
Reference sblocks.py and its binary are deliberately left unchanged.
"""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time
import sblocks as b


def run_minimise(doc,folder,seconds,seed,workers=3,executable=None,cli_options=()):
    if not math.isfinite(seconds) or seconds<4:raise ValueError('Block slice must be at least four seconds')
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
    (folder/'input.json').write_text(json.dumps(doc),encoding='utf8')
    # Same -e/-c split and seeds as the original block runner.
    explore=max(1,int(seconds*.8)-1)
    compress=max(1,int(seconds)-explore-1)
    exe=str(executable or os.environ.get('SPARROW_BLOCK_EXE',str(b.sw.EXE)))
    env={k:v for k,v in os.environ.items() if not k.startswith('SPARROW_')}
    cmd=[exe,'-i','input.json','-e',str(explore),'-c',str(compress),'-s',str(seed),'--workers',str(workers)]
    cmd+=list(map(str,cli_options))
    started=time.perf_counter();sent=False;killed=False
    with (folder/'process.log').open('w',encoding='utf8') as stream:
        process=subprocess.Popen(cmd,cwd=folder,env=env,stdout=stream,stderr=subprocess.STDOUT)
        try:process.wait(timeout=seconds-1.)
        except subprocess.TimeoutExpired:
            sent=True;process.send_signal(signal.SIGINT)
            try:process.wait(timeout=max(.01,min(1.,seconds-(time.perf_counter()-started))))
            except subprocess.TimeoutExpired:
                killed=True;process.kill();process.wait(timeout=1)
    out=folder/'output/final_kit.json';result=None;error=None
    if out.exists() and not killed:
        try:result=json.loads(out.read_text())
        except (OSError,ValueError) as exc:error=str(exc)
    return result,dict(cli_seconds=time.perf_counter()-started,seconds_requested=seconds,
        explore_seconds=explore,compress_seconds=compress,returncode='timeout' if killed else process.returncode,
        stop_signal_sent=sent,hard_killed=killed,output_exists=out.exists(),error=error)


def make_block(data,k,seconds,seed,folder,attempts=None,workers=3,executable=None,cli_options=()):
    started=time.perf_counter()
    result,info=run_minimise(b.sw.instance_doc(data,k),folder,seconds,seed,workers=workers,executable=executable,cli_options=cli_options)
    event=dict(k=k,seed=seed,folder=Path(folder).name,**info,kept=False)
    if attempts is not None:attempts.append(event)
    result=b.st.unnest(result)
    if result is None:
        event['reason']='no_completed_output';return None
    items,width,height=b.st.tile_from_result(data,result)
    event.update(length=width,height=height)
    if height>data['W']+1e-6:
        event['reason']='height';return None
    wide=dict(data,L=math.ceil(max(float(data['L']),width+1.)))
    doc=b.st.warm_doc(data,items,k);out=b.to_output(wide,doc)
    verdict=b.judge(wide,out)
    margin=b.safety.margin_audit(wide,out) if verdict['valid'] else {'margin_ok':False}
    event.update(valid=verdict['valid'],n=verdict['n'],margin=margin,elapsed=time.perf_counter()-started)
    if not verdict['valid'] or verdict['n']!=k or not margin['margin_ok']:
        event['reason']='certification';return None
    event['kept']=True
    return dict(k=k,items=items,length=width)
