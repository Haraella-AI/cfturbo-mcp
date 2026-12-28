from cfturbo_mcp.mcp_server.presentation import strip_legacy_model_verdicts


def test_legacy_tool_verdicts_are_stripped_recursively_but_measurements_survive():
    legacy = {
        "mechanical_ok": True,
        "metrics": {"H_m": 158.702},
        "convergence_status": "stable_early_stop_candidate",
        "engineering_performance_claim": "requires_engineering_review",
        "quality_flags": [],
        "stability_ok": True,
        "mass_balance_ok": True,
        "npsh_screening": {"status": "not_authorized_smoke_or_unstable_points"},
        "points": [{"npsha_m": 20.0, "npsh_point_status": "not_assessed", "stability": {"mean": 1.0}}],
    }
    clean = strip_legacy_model_verdicts(legacy)
    assert clean == {
        "mechanical_ok": True,
        "metrics": {"H_m": 158.702},
        "points": [{"npsha_m": 20.0, "stability": {"mean": 1.0}}],
    }
    for key in (
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
        "stability_ok",
        "mass_balance_ok",
    ):
        assert key not in clean
