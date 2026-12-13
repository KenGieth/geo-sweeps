"""Three independently seeded, certified one-worker cold blocks per wave.

Native work runs only on Actions. The coordinator has no global environment
mutation: every job receives its executable and worker count explicitly.
"""
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import time
import stable_blocks as stable


def select_executable(plain,simd,cpu_flags=None):
    if cpu_flags is None:
        info=Path('/proc/cpuinfo')
        cpu_flags=info.read_text() if info.exists() else ''
    return simd if 'avx2' in cpu_flags.split() and Path(simd).is_file() else plain


def block_sizes(pieces_per_kit,area_upper_bound):
    if pieces_per_kit<1:raise ValueError('At least one piece per kit required')
    sizes=[k for k in range(1,min(40//pieces_per_kit,area_upper_bound)+1)
           if 24<=k*pieces_per_kit<=40]
    return sizes or [1]


def make_blocks(data,ks,seconds,seed,folder,executable):
    deadline=time.perf_counter()+seconds
    blocks=[];log=[]
    def job(k,index,slice_seconds):
        job_seed=seed+k-1+1000*ks[:index].count(k)
        attempts=[]
        try:
            block=stable.make_block(data,k,slice_seconds,job_seed,Path(folder)/f'block_{k}_{index}',
                attempts=attempts,workers=1,executable=executable)
            event=dict(k=k,seed=job_seed,workers=1,attempts=attempts,seconds_requested=slice_seconds,
                       executable=Path(executable).name,mm_per_kit=block['length']/k if block else None)
            return block,event
        except Exception as error:
            return None,dict(k=k,seed=job_seed,workers=1,error=str(error),attempts=attempts)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for start in range(0,len(ks),3):
            waves=math.ceil((len(ks)-start)/3)
            slice_seconds=(deadline-time.perf_counter())/waves-2
            if slice_seconds<4:break
            pending=[pool.submit(job,k,start+i,slice_seconds) for i,k in enumerate(ks[start:start+3])]
            for future in pending:
                block,event=future.result();log.append(event)
                if block is not None:blocks.append(block)
    return blocks,log
