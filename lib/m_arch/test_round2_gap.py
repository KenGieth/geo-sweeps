import pytest
import round2_gap as g


def instance(circle=False):
    piece=dict(id='p',quantity=1,radius=2) if circle else dict(id='p',quantity=1,vertices=[[0,0],[2,0],[2,2],[0,2]])
    return dict(L=100,W=100,pieces=[piece])


@pytest.mark.parametrize('circle,gap,expected',[(False,1.006,1.006),(True,1.006,1.01),(False,None,None)])
def test_scoped_gap_and_default_unchanged(monkeypatch,tmp_path,circle,gap,expected):
    before=(g.b.SEP,g.b.sw.SEP,g.b.core.GAP,g.b.core.SAFE_GAP)
    original_profile=dict(g.base.default.PROFILES['gap102'])
    monkeypatch.setattr(g.b,'solve',lambda *a,**k: ((g.b.SEP,g.b.sw.SEP),{}))
    def fake(*args,**kwargs):
        values,_=g.b.solve()
        assert values==(expected,expected) if expected else values==before[:2]
        assert (g.b.SEP,g.b.sw.SEP,g.b.core.GAP,g.b.core.SAFE_GAP)==before
        assert g.base.default.PROFILES['gap102']==original_profile
        return dict(placements=[]),{}
    monkeypatch.setattr(g.base,'solve',fake)
    output,meta=g.solve(instance(circle),workdir=tmp_path,gap=gap)
    assert meta['construction_gap_effective']==expected
    assert (g.b.SEP,g.b.sw.SEP,g.b.core.GAP,g.b.core.SAFE_GAP)==before


def test_true_min_gap_exact_for_two_squares():
    data=instance();data['pieces'][0]['quantity']=2
    output=dict(placements=[dict(set_id=0,piece_id='p',vertices=[[x,0],[x+2,0],[x+2,2],[x,2]]) for x in [0,3.021]])
    assert g.true_minimum_gap(data,output)==pytest.approx(1.021)


def test_failed_engine_restores_hooks(monkeypatch,tmp_path):
    old=g.b.SEP
    def fail(*a,**kw):raise RuntimeError('mock')
    monkeypatch.setattr(g.base,'solve',fail)
    hooks=(g.b.solve,g.base.checked,g.base.default.solve,g.b.safety.micro_jitter)
    with pytest.raises(RuntimeError):g.solve(instance(),workdir=tmp_path,gap=1.006)
    assert hooks==(g.b.solve,g.base.checked,g.base.default.solve,g.b.safety.micro_jitter)
    assert g.b.SEP==old
