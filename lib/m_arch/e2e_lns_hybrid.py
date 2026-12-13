"""Last DEV revision: bounded target screen, then guillotine repair if needed."""
from collections import Counter
import time
from pathlib import Path
import sblocks as b
import budget31_fixes as fixes
import e2e_window_lns as lns
from e2e_proxy_block import certify
GLOBAL_RUN=fixes.run_cli


def repair(data,doc,seconds,seed,folder,target_width):
    start=time.perf_counter();deadline=start+seconds;folder=Path(folder)
    placed=doc['solution']['layout']['placed_items'];counts=Counter(p['item_id'] for p in placed)
    n=min(counts[i]//p['quantity'] for i,p in enumerate(data['pieces']))
    best=certify(data,doc,n)
    if not best:raise ValueError('Uncertified initial strip')
    events=[];stage='initial_target'
    windows=lns.select_windows(data,placed)
    if best['length']>target_width:
        allocation=min(4.,seconds) if windows else seconds
        raw,info=GLOBAL_RUN(doc,folder/'global',allocation,seed,target_width,3,.002)
        events.append(dict(stage='global',allocated=allocation,info=info))
        candidate=certify(data,b.st.unnest(raw),n) if raw else None
        if candidate and candidate['length']<best['length']:best=candidate
        stage='global_no_windows' if not windows else 'target_reached'
        remaining=deadline-time.perf_counter()-1
        if windows and best['length']>target_width and remaining>=4:
            warm=best['_doc'] if lns.select_windows(data,best['items']) else doc
            raw,info=lns.repair(data,warm,remaining,seed,folder/'windows')
            events.append(dict(stage='windows',allocated=remaining,info=info))
            candidate=certify(data,raw,n) if raw else None
            if candidate and candidate['length']<best['length']:best=candidate
            stage='windows'
    return best['_doc'],dict(cli_seconds=time.perf_counter()-start,returncode=0,stage=stage,events=events,
        width_before=doc['solution']['strip_width'],width_after=best['length'],target_width=target_width)
