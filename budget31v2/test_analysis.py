import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'budget31'))
from analyze import summarize, verify_manifest, sha


def test_revised_method_labels_and_all_native_failures():
    plan={'cases':[{'id':'a','source':'BTC'}],'seeds':[42,7,2026],
          'methods':['control90','prior525','fixed525']}
    rows=[]
    for seed in plan['seeds']:
        for method in plan['methods']:
            rows.append(dict(case_id='a',source='BTC',seed=seed,method=method,n=10,WA=100.,accepted=True,
                execution={'wall_seconds':100.},margin={'margin_ok':True},
                grow=[{'seconds':30.,'returncode':'timeout','hard_killed':True}],log={}))
    result=summarize(plan,rows,candidate='fixed525',references=['control90','prior525'])
    assert result['comparisons']['control90']['kit_delta']==0
    assert result['grow']['native_timeouts']==3 and result['grow']['hard_kills']==3
    assert result['grow']['all_cases_all_seeds_ge25']==1


def test_three_row_artifact_manifest(tmp_path):
    (tmp_path/'rows.jsonl').write_text('three rows')
    (tmp_path/'manifest.json').write_text(json.dumps({'rows.jsonl':sha(tmp_path/'rows.jsonl')}))
    (tmp_path/'DONE.json').write_text(json.dumps({'rows':3,'manifest_sha256':sha(tmp_path/'manifest.json')}))
    verify_manifest(tmp_path,expected_rows=3)
