import copy
import json
from pathlib import Path
import pytest
from analyze import validate_rows, summarize, verify_manifest, sha


def fixture_rows():
    plan = {'cases': [{'id': 'a', 'source': 'BTC'}, {'id': 'b', 'source': 'Vinh'}],
            'seeds': [42, 314159], 'methods': ['default', 'control90', 'budget525']}
    rows = []
    for case in plan['cases']:
        for seed in plan['seeds']:
            for method in plan['methods']:
                n = 11 if method == 'budget525' else 10
                rows.append(dict(case_id=case['id'], source=case['source'], seed=seed, method=method,
                    n=n, WA=100-n, accepted=True, execution={'wall_seconds': 104, 'status': 'OK'},
                    margin={'margin_ok': True}, grow=[{'seconds': 30, 'seconds_requested': 32}], log={}))
    return plan, rows


def test_paired_summary_and_failures_not_dropped():
    plan, rows = fixture_rows()
    validate_rows(plan, rows)
    summary = summarize(plan, rows)
    assert summary['methods']['budget525']['kits'] == 44
    assert summary['comparisons']['control90']['kit_delta'] == 4
    assert summary['comparisons']['control90']['wa_delta_ci95'] == [-1., -1.]
    assert summary['grow']['all_cases_both_seeds_ge25'] == 2
    bad = copy.deepcopy(rows)
    row = next(r for r in bad if r['method'] == 'budget525')
    row.update(n=0, WA=100, accepted=False)
    row['margin'] = {'margin_ok': False}
    result = summarize(plan, bad)
    assert result['methods']['budget525']['kits'] == 33
    assert result['comparisons']['control90']['worst_kit_delta'] == -10
    assert result['gates']['valid_and_margin'] is False


@pytest.mark.parametrize('change', ['missing', 'duplicate', 'foreign'])
def test_complete_cohort_required(change):
    plan, rows = fixture_rows()
    if change == 'missing': rows.pop()
    elif change == 'duplicate': rows.append(rows[0])
    else: rows[0]['case_id'] = 'locked'
    with pytest.raises(ValueError): validate_rows(plan, rows)


def test_manifest_requires_exact_files(tmp_path):
    (tmp_path/'rows.jsonl').write_text('hello')
    (tmp_path/'manifest.json').write_text(json.dumps({'rows.jsonl': sha(tmp_path/'rows.jsonl')}))
    (tmp_path/'DONE.json').write_text(json.dumps({'rows': 6, 'manifest_sha256': sha(tmp_path/'manifest.json')}))
    verify_manifest(tmp_path)
    (tmp_path/'extra').write_text('unrecorded')
    with pytest.raises(ValueError): verify_manifest(tmp_path)
    (tmp_path/'extra').unlink()
    (tmp_path/'rows.jsonl').write_text('tampered')
    with pytest.raises(ValueError): verify_manifest(tmp_path)
