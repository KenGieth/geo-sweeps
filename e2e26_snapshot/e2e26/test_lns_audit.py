from lns_audit import repro_equal


def test_float_provenance_tolerance_never_changes_checker_decisions():
    assert repro_equal(dict(margin_ok=True,gap=1.021),dict(margin_ok=True,gap=1.021+1e-13))
    assert not repro_equal(dict(margin_ok=True,gap=1.0001),dict(margin_ok=False,gap=1.0001-1e-13))
    assert not repro_equal(dict(n=10),dict(n=11))
    assert not repro_equal(1.,1.0001)
    assert not repro_equal(float('nan'),float('nan'))
    assert repro_equal([None,1.],[None,1.+1e-13])
