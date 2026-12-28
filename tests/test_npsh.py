from __future__ import annotations

import pytest

from cfturbo_mcp.modules.simerics.npsh import calculate_head_drop_fraction, normalize_npsha
from cfturbo_mcp.shared.errors import SimericsRunError


def test_npsh_normalization_high_to_low_and_validation():
    assert normalize_npsha([5.0, 20.0, 10.0]) == [20.0, 10.0, 5.0]
    with pytest.raises(SimericsRunError, match="between|1 to 16"):
        normalize_npsha([])
    with pytest.raises(SimericsRunError, match="greater than zero"):
        normalize_npsha([10.0, 0.0])
    with pytest.raises(SimericsRunError, match="duplicate"):
        normalize_npsha([10.0, 10.0])


def test_head_drop_is_only_arithmetic_against_explicit_reference():
    assert calculate_head_drop_fraction(100.0, 99.0) == pytest.approx(0.01)
    assert calculate_head_drop_fraction(100.0, 96.0) == pytest.approx(0.04)
    with pytest.raises(ValueError, match="positive reference"):
        calculate_head_drop_fraction(0.0, 96.0)


def test_npsh_module_does_not_export_policy_classifier():
    import cfturbo_mcp.modules.simerics.npsh as npsh

    assert not hasattr(npsh, "npsh_screening")
