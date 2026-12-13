"""Frozen native probe contract, shared by runner and independent rejudge."""
def specification(plan,index,variant,method):
    case=plan['cases'][index];block=plan['blocks'][index]
    assert block['case_id']==case['id'] and method in ['baseline','trial'] and variant in plan['variants']
    k=block['k']
    if plan['mode']=='search':
        seed=plan['seed']+k-1
        binary='e2e26/tuned-native/sparrow_tuned_plain'
        settings=block['configs'][0 if method=='baseline' else variant]
    else:
        seed=plan['confirmation_seeds'][variant]+k-1
        binary='budget31v2/native/sparrow_deadline' if method=='baseline' else 'e2e26/tuned-native/sparrow_tuned_plain'
        settings=None if method=='baseline' else plan['selected_settings']
    return dict(k=k,seed=seed,binary=binary,settings=settings)
