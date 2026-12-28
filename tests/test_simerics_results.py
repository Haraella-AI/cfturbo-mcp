from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from cfturbo_mcp.integrations.simerics.case import inspect_spro
from cfturbo_mcp.integrations.simerics.controls import apply_expression_updates, normalize_operating_point
from cfturbo_mcp.integrations.simerics.results import (
    _tail_statistics,
    analyze_history,
    analyze_history_chain,
    assess_run,
    parse_integrals,
    parse_out,
)
from cfturbo_mcp.integrations.simerics.runner import configure_iterations

EVIDENCE = Path(__file__).resolve().parents[1] / "validation" / "evidence"


def test_fresh_export_needs_gui_first_mesh():
    info = inspect_spro(EVIDENCE / "cfturbo" / "cp31-export.spro")
    assert info["mesh_state"] == "needs_gui_first_mesh"
    assert info["needs_gui_first_mesh"] is True and info["mesh_ready"] is False
    assert info["general_mesh_builds"] == 3
    assert info["stl_count"] == 19
    assert info["design_expressions"]["Omega2"] == 3580
    assert info["has_mgi"] is True


def test_mesh_ready_and_control_rewrite_with_fixture(tmp_path):
    spro = tmp_path / "input.spro"
    spro.write_text(
        """<simulation program="Simerics MP+" version="6.1.2">
<expressions>vflow_out = 0.15
pt_in = 200000
Omega2 = 3580
</expressions>
<include file="input.sgrd"/>
<module type="share" display_mode="advanced_mode" iteration="500" save_result_interval="500"/>
</simulation>""",
        encoding="utf-8",
    )
    (tmp_path / "input.sgrd").write_bytes(b"0" * 32)
    info = inspect_spro(spro)
    assert info["mesh_ready"] and info["mesh_state"] == "mesh_ready_gui_saved"
    assert info["iteration"] == 500 and info["save_result_interval"] == 500
    controls = configure_iterations(spro, 10)
    assert controls == {"requested_iterations": 10, "save_result_interval": 500}
    info = inspect_spro(spro)
    assert info["iteration"] == 10 and info["save_result_interval"] == 500
    controls = configure_iterations(spro, 12, save_result_interval=7)
    assert controls == {"requested_iterations": 12, "save_result_interval": 7}
    info = inspect_spro(spro)
    assert info["iteration"] == 12 and info["save_result_interval"] == 7
    assert info["mesh_ready"] is True


def test_single_iteration_tail_statistics_do_not_require_a_second_sample():
    row = {
        "userdef.H": "10",
        "userdef.Eff_tt": "0.8",
        "userdef.Torque2": "2",
        "userdef.PC2": "2000",
    }
    window, stats = _tail_statistics([row], 20)
    assert window == 1
    assert stats["H_m"]["mean"] == 10.0
    assert stats["H_m"]["std"] is None
    assert stats["H_m"]["relative_std_percent"] is None


def test_baseline_out_and_integrals_parse_and_mechanical_checks():
    path = EVIDENCE / "baseline"
    out = parse_out(path / "baseline.out")
    assert out["solver_banner"] == "Simerics MP+ 6.1.2"
    assert out["cells"] == 746555 and out["iteration_count"] == 500
    assert out["last_iteration"] == 500 and out["completed_marker"] is True
    assert out["last_residuals"]["res_flow_v"] == 58.0918 or out["last_residuals"]["res_flow_v"] > 0
    integrals = parse_integrals(path / "baseline_integrals.txt")
    assert integrals["columns"] == 89 and integrals["data_rows"] == 500
    result = assess_run(path / "baseline.out", path / "baseline_integrals.txt", path / "stderr.log", 500)
    assert result["mechanical_ok"] is True and result["issues"] == []
    assert result["metrics_last"]["H_m"] == 162.648
    assert result["metrics_last"]["eff_tt"] == 0.868219
    assert result["metrics_last"]["power_W"] == 265995.0
    assert result["requested_iterations"] == 500


def test_continuation_final_672_matches_golden_baseline():
    path = EVIDENCE / "baseline"
    result = assess_run(
        path / "continuation.out", path / "continuation_integrals.txt", path / "continuation-stderr.log", 1000
    )
    assert result["mechanical_ok"] is True
    assert result["first_iteration"] == 501 and result["last_iteration"] == 672
    assert result["stopped_before_limit"] is True
    assert result["metrics_last"]["H_m"] == 162.775
    assert result["metrics_last"]["eff_tt"] == 0.870594
    assert result["metrics_last"]["torque_Nm"] == 708.133
    assert result["metrics_last"]["power_W"] == 265477.0
    assert result["metrics_last"]["q_m3s"] == 0.145
    for forbidden in (
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
        "stability_ok",
        "mass_balance_ok",
    ):
        assert forbidden not in result


def test_nonempty_stderr_mgi_is_rejected_even_with_result_files(tmp_path):
    bad_stderr = tmp_path / "bad.stderr"
    shutil.copyfile(EVIDENCE / "simerics-mpplus" / "cp31-10iter-stderr.log", bad_stderr)
    # A run with only ten rows cannot be paired with the 500-row baseline table.
    result = assess_run(
        EVIDENCE / "simerics-mpplus" / "cp31-10iter.out",
        EVIDENCE / "simerics-mpplus" / "cp31-10iter_integrals.txt",
        bad_stderr,
        10,
    )
    assert result["mechanical_ok"] is False
    assert "solver stderr is not empty" in result["issues"]
    assert any("MGI" in line for line in bad_stderr.read_text(encoding="utf-8", errors="replace").splitlines())


def test_operating_point_alias_conversion_validation_and_whitelist_edit():
    expressions, echo = normalize_operating_point(
        {"flow_rate_m3h": 504.0, "rotational_speed_rpm": 3580.0, "inlet_total_pressure_pa": 200000.0}
    )
    assert echo == {"flow_rate_m3h": 504.0, "rotational_speed_rpm": 3580.0, "inlet_total_pressure_pa": 200000.0}
    assert expressions["vflow_out"] == 0.14 and expressions["Omega2"] == 3580.0 and expressions["pt_in"] == 200000.0
    import pytest

    with pytest.raises(ValueError, match="conflicts"):
        normalize_operating_point({"flow_rate_m3s": 0.14, "flow_rate_m3h": 504.0})
    with pytest.raises(ValueError, match="greater than zero"):
        normalize_operating_point({"rotational_speed_rpm": -1})
    text = "vflow_out = 0.15\n# plot.vflow_out = 7\npt_in = 200000\nOmega2 = 3580\n"
    updated, count = apply_expression_updates(text, expressions)
    assert count == 3
    assert "vflow_out = 0.14\n" in updated and "# plot.vflow_out = 7" in updated
    assert "Omega2 = 3580" in updated and "pt_in = 200000" in updated


def test_baseline_tail_stability_is_review_candidate_not_auto_certified():
    path = EVIDENCE / "baseline"
    report = analyze_history(
        path / "continuation.out",
        path / "continuation_integrals.txt",
        path / "continuation-stderr.log",
        1000,
        recent_window=20,
    )
    assert report["mechanical_ok"] is True and report["recent_window"] == 20
    assert report["iterations"] == 672 and report["last_iteration"] == 672
    assert report["stopped_before_limit"] is True
    assert report["mass_imbalances"]["mass_imbalance_2"] == pytest.approx(0.00236601)
    h = report["stability"]["H_m"]
    assert abs(h["mean"] - 162.75795) < 1e-9
    assert abs(h["std"] - 0.013382923132817012) < 1e-12
    assert abs(h["relative_std_percent"] - 0.0082226) < 0.0001
    assert "threshold_percent" not in h
    for forbidden in (
        "stability_ok",
        "mass_balance_ok",
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
    ):
        assert forbidden not in report


def test_ten_iteration_real_product_run_is_still_unauthorized_smoke():
    path = EVIDENCE / "milestone4-simerics"
    report = analyze_history(
        path / "run-input.out", path / "run-input_integrals.txt", path / "run-sim.stderr.log", 10, recent_window=10
    )
    assert report["mechanical_ok"] is True
    assert report["iterations"] == 10 and report["mechanical_ok"] is True
    assert report["stability"]["H_m"]["relative_std_percent"] is not None
    for forbidden in (
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
        "stability_ok",
        "mass_balance_ok",
    ):
        assert forbidden not in report


def _stage(result_dir: Path, prefix: str, *, job_id: str, operation: str, requested: int) -> dict:
    return {
        "job_id": job_id,
        "operation": operation,
        "requested_iterations": requested,
        "outputs": {
            "out": str(result_dir / f"{prefix}-input.out"),
            "integrals": str(result_dir / f"{prefix}-input_integrals.txt"),
            "stderr": str(result_dir / f"{prefix}-sim.stderr.log"),
        },
    }


def test_real_root_plus_continuation_are_merged_by_iteration_number():
    root = EVIDENCE / "milestone4-simerics"
    cont = EVIDENCE / "milestone7-continuation"
    stages = [
        _stage(root, "run", job_id="job_root", operation="sim_run", requested=10),
        _stage(cont, "run", job_id="job_cont", operation="sim_continue", requested=20),
    ]
    report = analyze_history_chain(stages, recent_window=10)
    assert report["mechanical_ok"] is True and report["issues"] == []
    assert report["stage_count"] == 2 and report["stage_rows_merged"] == 20
    assert report["first_iteration"] == 1 and report["last_iteration"] == 20
    assert [(s["first_iteration"], s["last_iteration"]) for s in report["stages"]] == [(1, 10), (11, 20)]
    assert report["requested_iterations"] == 20 and report["stopped_before_limit"] is False
    assert report["mass_imbalances"]["mass_imbalance_2"] == pytest.approx(0.0733251)
    assert report["stability"]["H_m"]["relative_std_percent"] is not None
    for forbidden in (
        "stability_ok",
        "mass_balance_ok",
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
    ):
        assert forbidden not in report


def test_golden_baseline_root_plus_continuation_merges_to_same_672_step_assessment():
    root = EVIDENCE / "baseline"
    stages = [
        {
            "job_id": "root",
            "operation": "sim_run",
            "requested_iterations": 500,
            "outputs": {
                "out": str(root / "baseline.out"),
                "integrals": str(root / "baseline_integrals.txt"),
                "stderr": str(root / "stderr.log"),
            },
        },
        {
            "job_id": "cont",
            "operation": "sim_continue",
            "requested_iterations": 1000,
            "outputs": {
                "out": str(root / "continuation.out"),
                "integrals": str(root / "continuation_integrals.txt"),
                "stderr": str(root / "continuation-stderr.log"),
            },
        },
    ]
    report = analyze_history_chain(stages, recent_window=20)
    assert report["mechanical_ok"] is True and report["issues"] == []
    assert report["stage_rows_merged"] == 672
    assert report["first_iteration"] == 1 and report["last_iteration"] == 672
    assert report["mass_imbalances"]["mass_imbalance_2"] == pytest.approx(0.00236601)
    assert abs(report["stability"]["H_m"]["mean"] - 162.75795) < 1e-9
    assert abs(report["stability"]["H_m"]["std"] - 0.013382923132817012) < 1e-12
    assert report["last_metrics"]["H_m"] == 162.775
    assert report["last_metrics"]["eff_tt"] == 0.870594
    for forbidden in (
        "stability_ok",
        "mass_balance_ok",
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
    ):
        assert forbidden not in report


def test_merged_history_rejects_gap_between_parent_and_continuation(tmp_path):
    root = EVIDENCE / "milestone4-simerics"
    cont = EVIDENCE / "milestone7-continuation"
    bad_cont = _stage(cont, "run", job_id="job_cont", operation="sim_continue", requested=20)
    # Pretend the continuation claimed requested=20 but starts only at 12 by removing first data row via temp files.
    d = tmp_path
    out_lines = Path(bad_cont["outputs"]["out"]).read_text(encoding="utf-8").splitlines()
    # Drop the iteration #11 block (marker + 5 residual lines).
    start = next(i for i, line in enumerate(out_lines) if "=== Iteration #11" in line)
    end = next(i for i, line in enumerate(out_lines) if "=== Iteration #12" in line)
    (d / "x.out").write_text("\n".join(out_lines[:start] + out_lines[end:]), encoding="utf-8")
    integral_lines = Path(bad_cont["outputs"]["integrals"]).read_text(encoding="utf-8").splitlines()
    (d / "x_integrals.txt").write_text("\n".join([integral_lines[0]] + integral_lines[2:]), encoding="utf-8")
    (d / "x.stderr").write_text("", encoding="utf-8")
    bad_cont["outputs"] = {
        "out": str(d / "x.out"),
        "integrals": str(d / "x_integrals.txt"),
        "stderr": str(d / "x.stderr"),
    }
    report = analyze_history_chain(
        [
            _stage(root, "run", job_id="job_root", operation="sim_run", requested=10),
            bad_cont,
        ],
        recent_window=5,
    )
    assert report["mechanical_ok"] is False
    assert any("expected first iteration 11, got 12" in issue for issue in report["issues"])
    assert report["mechanical_ok"] is False
    assert "convergence_status" not in report
