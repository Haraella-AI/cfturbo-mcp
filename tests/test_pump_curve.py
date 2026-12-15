from __future__ import annotations

import pytest

from cfturbo_mcp.application.experiments import (
    build_curve_summary, normalize_flows, should_continue_curve_point,
)
from cfturbo_mcp.domain.errors import SimericsRunError


def test_curve_flow_normalization_sorted_unique_positive():
    assert normalize_flows([0.16, 0.14, 0.15]) == [0.14, 0.15, 0.16]
    with pytest.raises(SimericsRunError, match="empty"):
        normalize_flows([])
    with pytest.raises(SimericsRunError, match="duplicate"):
        normalize_flows([0.15, 0.15])
    with pytest.raises(SimericsRunError, match="greater than zero"):
        normalize_flows([0.15, 0.0])


def _point(flow, *, iterations=10, status="smoke_only_not_converged", claim="not_authorized"):
    return {"flow_rate_m3s": flow, "flow_rate_m3h": flow * 3600, "iterations": iterations,
            "mechanical_ok": True, "convergence_status": status,
            "engineering_performance_claim": claim, "metrics": {"H_m": 50.0, "eff_tt": 0.2, "power_W": 300000.0}}


def test_curve_smoke_is_never_authorized_as_performance_curve():
    report = build_curve_summary([_point(0.14), _point(0.15)])
    assert report["all_mechanically_valid"] is True
    assert report["curve_status"] == "smoke_only_not_for_engineering"
    assert report["engineering_performance_claim"] == "not_authorized"
    assert [row["flow_rate_m3s"] for row in report["summary_table"]] == [0.14, 0.15]


def test_curve_all_stable_points_still_requires_review():
    points = [
        _point(0.14, iterations=672, status="stable_early_stop_candidate", claim="requires_engineering_review"),
        _point(0.15, iterations=500, status="stable_at_iteration_limit", claim="requires_engineering_review"),
    ]
    report = build_curve_summary(points)
    assert report["curve_status"] == "stable_review_candidates_not_certified"
    assert report["engineering_performance_claim"] == "requires_engineering_review"
    mixed = build_curve_summary([points[0], _point(0.16, iterations=500, status="unstable_tail")])
    assert mixed["curve_status"] == "contains_unstable_or_unresolved_points"
    assert mixed["engineering_performance_claim"] == "not_authorized"


def test_auto_continuation_only_for_mechanically_valid_non_candidates():
    assert should_continue_curve_point({"mechanical_ok": True, "convergence_status": "smoke_only_not_converged"}) is True
    assert should_continue_curve_point({"mechanical_ok": True, "convergence_status": "unstable_tail"}) is True
    assert should_continue_curve_point({"mechanical_ok": True, "convergence_status": "stable_core_mass_balance_unresolved"}) is True
    assert should_continue_curve_point({"mechanical_ok": True, "convergence_status": "stable_early_stop_candidate"}) is False
    assert should_continue_curve_point({"mechanical_ok": True, "convergence_status": "stable_at_iteration_limit"}) is False
    assert should_continue_curve_point({"mechanical_ok": False, "convergence_status": "unstable_tail"}) is False
