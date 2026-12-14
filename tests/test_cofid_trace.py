"""CoFID "Tr" is a trace amount, stored as zero; "N" (not measured) stays unknown."""
from scripts.build_eu_global_dataset import _to_float


def test_trace_is_zero_and_unmeasured_stays_unknown():
    assert _to_float('Tr') == 0.0
    assert _to_float(' tr ') == 0.0
    assert _to_float('N') is None
    assert _to_float('') is None
