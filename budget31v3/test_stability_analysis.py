"""Two-method stability analysis contracts."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'budget31'))
from analyze import summarize,verify_manifest,sha


def test_two_method_six_seed_analysis_preserves_single_seed_loss():
    plan={'cases':[{'id':'case','source':'BTC'}],'seeds':[42,314159,7,2026,20261213,271828],
          'methods':['control90','stable525']}
    rows=[]
    for seed in plan['seeds']:
        for method in plan['methods']:
            n=5 if seed==7 and method=='stable525' else 10
            rows.append(dict(case_id='case',source='BTC',seed=seed,method=method,n=n,WA=100-n,
                accepted=True,margin={'margin_ok':True},execution={'wall_seconds':100.},grow=[]))
    result=summarize(plan,rows,candidate='stable525',references=['control90'])
    assert result['comparisons']['control90']['worst_kit_delta']==-5
    assert not result['gates']['no_loss_over_one']
    assert result['rows']==12


def test_two_row_artifact_receipt(tmp_path):
    (tmp_path/'rows.jsonl').write_text('two rows')
    (tmp_path/'manifest.json').write_text(json.dumps({'rows.jsonl':sha(tmp_path/'rows.jsonl')}))
    (tmp_path/'DONE.json').write_text(json.dumps({'rows':2,'manifest_sha256':sha(tmp_path/'manifest.json')}))
    verify_manifest(tmp_path,expected_rows=2)
