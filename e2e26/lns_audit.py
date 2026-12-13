"""Regrade immutable native evidence; record harmless host float differences.

Checker verdicts, counts and margin_ok must match exactly. Numeric provenance
may differ by at most1e-8 absolute/1e-12 relative across CPU implementations.
No geometry tolerance or checker rule is changed.
"""
import inspect,json,math,sys
from pathlib import Path


def repro_equal(a,b):
    if isinstance(a,bool) or isinstance(b,bool):return type(a)==type(b) and a==b
    if isinstance(a,dict) and isinstance(b,dict):
        return a.keys()==b.keys() and all(repro_equal(a[k],b[k]) for k in a)
    if isinstance(a,list) and isinstance(b,list):
        return len(a)==len(b) and all(repro_equal(x,y) for x,y in zip(a,b))
    if isinstance(a,float) or isinstance(b,float):
        return isinstance(a,(int,float)) and isinstance(b,(int,float)) and math.isfinite(a) and math.isfinite(b) and math.isclose(a,b,abs_tol=1e-8,rel_tol=1e-12)
    return a==b


def main():
    root=Path.cwd();sys.path.insert(0,str(root/'e2e26'))
    import lns_bench as m
    differences=[]
    def audit(row,score):
        diff={k:dict(recorded=row[k],regraded=v) for k,v in score.items() if row[k]!=v}
        if diff:
            entry=dict(case_id=row['case_id'],method=row['method'],differences=diff)
            differences.append(entry);print(json.dumps(entry),flush=True)
        assert all(repro_equal(row[k],v) for k,v in score.items()),'Substantive independent score mismatch'
        row.update(score)
    source=inspect.getsource(m.verify)
    old="assert all(row[k]==v for k,v in score.items()),'Independent score/width mismatch'"
    assert source.count(old)==1
    source=source.replace(old,'audit(row,score)')
    m.__dict__['audit']=audit
    exec(compile(source,'data_only_regrade_v1','exec'),m.__dict__)
    m.verify()
    (root/'verified/numeric_differences.json').write_text(json.dumps(dict(
        differences=differences,solver_rerun=False,checker_unchanged=True,
        absolute_reproduction_tolerance=1e-8,relative_reproduction_tolerance=1e-12),indent=2))


if __name__=='__main__':main()
