from __future__ import annotations

import pytest

from cfturbo_mcp.application.npsh import normalize_npsha, npsh_screening
from cfturbo_mcp.domain.errors import SimericsRunError


def test_npsh_normalization_high_to_low_and_validation():
    assert normalize_npsha([5.0, 20.0, 10.0]) == [20.0, 10.0, 5.0]
    with pytest.raises(SimericsRunError, match="between|1 to 16"):
        normalize_npsha([])
    with pytest.raises(SimericsRunError, match="greater than zero"):
        normalize_npsha([10.0, 0.0])
    with pytest.raises(SimericsRunError, match="duplicate"):
        normalize_npsha([10.0, 10.0])


def _point(npsha, head, *, stable=True):
    return {
        "npsha_m": npsha, "mechanical_ok": True, "iterations": 500 if stable else 10,
        "stability_ok": stable, "mass_balance_ok": stable,
        "convergence_status": "stable_at_iteration_limit" if stable else "smoke_only_not_converged",
        "metrics": {"H_m": head},
    }


def test_npsh_smoke_cannot_report_certified_npsh3():
    points = [_point(20.0, 60.0, stable=False), _point(10.0, 50.0, stable=False)]
    result = npsh_screening(points, 60.0)
    assert result["status"] == "not_authorized_smoke_or_unstable_points"
    assert result["engineering_performance_claim"] == "not_authorized"
    assert all(p["npsh_point_status"] == "not_assessed_not_engineering_stable" for p in points)


def test_npsh_stable_points_locate_review_bracket():
    points = [_point(20, 100.0), _point(15, 99.0), _point(10, 96.0), _point(8, 94.0)]
    result = npsh_screening(points, 100.0)
    assert result["status"] == "npsh3_bracket_requires_engineering_review"
    assert result["engineering_performance_claim"] == "requires_engineering_review"
    assert result["bracket"] == {"lower_fail_npsha_m": 10.0, "upper_pass_npsha_m": 15.0}
    assert [round(p["head_drop_fraction"], 4) for p in points] == [0.0, 0.01, 0.04, 0.06]


def test_npsh_high_pressure_all_pass_does_not_fabricate_transition():
    points = [_point(20, 100.0), _point(10, 99.0)]
    result = npsh_screening(points, 100.0)
    assert result["status"] == "no_3pct_drop_in_range"
    assert result["bracket"] is None
