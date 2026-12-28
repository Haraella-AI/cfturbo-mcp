from __future__ import annotations

import pytest

from cfturbo_mcp.modules.simerics.experiments import build_curve_summary, normalize_flows
from cfturbo_mcp.shared.errors import SimericsRunError


def test_curve_flow_normalization_sorted_unique_positive():
    assert normalize_flows([0.16, 0.14, 0.15]) == [0.14, 0.15, 0.16]
    with pytest.raises(SimericsRunError, match="empty"):
        normalize_flows([])
    with pytest.raises(SimericsRunError, match="duplicate"):
        normalize_flows([0.15, 0.15])
    with pytest.raises(SimericsRunError, match="greater than zero"):
        normalize_flows([0.15, 0.0])


def _point(flow, iterations=10, mechanical=True):
    return {
        "flow_rate_m3s": flow,
        "flow_rate_m3h": round(flow * 3600, 10),
        "iterations": iterations,
        "mechanical_ok": mechanical,
        "metrics": {"H_m": 50.0, "eff_tt": 0.2, "power_W": 300000.0},
    }


def test_curve_summary_is_raw_values_only_and_preserves_all_points():
    report = build_curve_summary([_point(0.14), _point(0.15, iterations=500)])
    assert report["all_mechanically_valid"] is True
    assert [row["flow_rate_m3s"] for row in report["summary_table"]] == [0.14, 0.15]
    assert report["summary_table"][0] == {
        "flow_rate_m3s": 0.14,
        "flow_rate_m3h": 504.0,
        "H_m": 50.0,
        "eff_tt": 0.2,
        "power_W": 300000.0,
        "iterations": 10,
        "mechanical_ok": True,
    }
    for forbidden in ("curve_status", "engineering_performance_claim", "quality_flags"):
        assert forbidden not in report
    assert "status" not in report["summary_table"][0]


def test_curve_summary_reports_mechanical_validity_as_fact_not_verdict():
    report = build_curve_summary([_point(0.14, mechanical=False)])
    assert report["all_mechanically_valid"] is False
    assert report["points"][0]["mechanical_ok"] is False
    assert not any(key in report for key in ("curve_status", "engineering_performance_claim"))


def test_automatic_continuation_policy_is_no_longer_part_of_curve_api():
    import cfturbo_mcp.modules.simerics.experiments as experiments

    assert not hasattr(experiments, "should_continue_curve_point")
    assert "max_continuations" not in experiments.PumpCurveService.submit_curve.__annotations__
