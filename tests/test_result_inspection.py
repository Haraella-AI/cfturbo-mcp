from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.simerics.results import analyze_history
from cfturbo_mcp.shared.errors import SimericsRunError

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "validation" / "evidence" / "milestone4-simerics"


def _runtime(tmp_path: Path):
    return build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))


def test_inspect_existing_results_by_path_matches_job_analysis_without_job(tmp_path):
    runtime = _runtime(tmp_path)
    out = EVIDENCE / "run-input.out"
    integrals = EVIDENCE / "run-input_integrals.txt"
    stderr = EVIDENCE / "run-sim.stderr.log"
    report = runtime.simerics.inspect_results(
        str(out),
        integrals_path=str(integrals),
        stderr_path=str(stderr),
        requested_iterations=10,
        recent_window=10,
    )
    expected = analyze_history(out, integrals, stderr, 10, recent_window=10)
    assert report["mechanical_ok"] is True
    assert report["issues"] == []
    assert report["completed_marker"] is True
    assert report["iteration_count"] == 10
    assert report["first_iteration"] == 1 and report["last_iteration"] == 10
    assert report["iterations_contiguous"] is True
    assert report["integrals_rows"] == 10
    assert report["requested_iterations"] == 10
    assert report["stopped_before_limit"] is False
    assert report["metrics_last"] == expected["metrics_last"]
    assert report["mass_imbalances"] == expected["mass_imbalances"]
    assert report["stability"] == expected["stability"]
    assert report["residuals_first"] == expected["residuals_first"]
    assert report["residuals_last"] == expected["residuals_last"]
    assert report["solver"] == "Simerics MP+ 6.1.2"
    assert report["inputs"]["out"]["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert report["inputs"]["integrals"]["sha256"] == hashlib.sha256(integrals.read_bytes()).hexdigest()
    assert report["inputs"]["stderr"]["exists"] is True
    assert report["stderr"] == {
        "checked": True,
        "bytes": 0,
        "nonempty": False,
        "line_count": 0,
        "lines": [],
        "truncated": False,
    }
    assert runtime.job_store.count_jobs() == 0
    for forbidden in (
        "stability_ok",
        "mass_balance_ok",
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
        "threshold_percent",
    ):
        assert forbidden not in report


def test_inspect_results_discovers_integrals_and_reports_optional_inputs_unknown(tmp_path):
    runtime = _runtime(tmp_path)
    # Baseline evidence uses continuation.out + continuation_integrals.txt;
    # the sibling stderr has a non-default name and must not be guessed.
    out = ROOT / "validation" / "evidence" / "baseline" / "continuation.out"
    report = runtime.simerics.inspect_results(str(out))
    assert report["inputs"]["integrals"]["exists"] is True
    assert report["inputs"]["stderr"] is None
    assert report["stderr"]["checked"] is False
    assert report["stderr"]["bytes"] is None
    assert report["requested_iterations"] is None
    assert report["stopped_before_limit"] is None
    assert report["iteration_count"] > 0
    assert report["integrals_rows"] == report["iteration_count"]
    assert report["completed_marker"] is True
    assert report["mechanical_ok"] is True


def test_missing_or_malformed_companions_return_structured_diagnostics(tmp_path):
    runtime = _runtime(tmp_path)
    out = tmp_path / "orphan.out"
    shutil.copyfile(EVIDENCE / "run-input.out", out)
    (tmp_path / "orphan.sres").write_bytes(b"metadata fixture")
    report = runtime.simerics.inspect_results(str(out))
    assert report["mechanical_ok"] is False
    assert "integrals table not found" in report["issues"]
    assert report["iteration_count"] == 10
    assert report["completed_marker"] is True
    assert report["metrics_last"] is None
    assert report["mass_imbalances"] is None
    assert report["stability"] is None
    assert report["integrals_rows"] is None
    assert report["residuals_last"]  # still available from the .out alone
    assert report["companion_files"]["sres"] == {
        "path": str(tmp_path / "orphan.sres"),
        "exists": True,
        "bytes": len(b"metadata fixture"),
    }

    (tmp_path / "orphan_integrals.txt").write_text("only_a\tonly_b\nbroken\n", encoding="utf-8")
    broken = runtime.simerics.inspect_results(str(out))
    assert broken["mechanical_ok"] is False
    assert any("integrals table could not be parsed" in item for item in broken["issues"])
    assert broken["metrics_last"] is None
    assert broken["stability"] is None


def test_incomplete_output_and_explicit_bad_paths_are_handled(tmp_path):
    runtime = _runtime(tmp_path)
    out = tmp_path / "inprogress.out"
    out.write_text("Solver starting; no iteration record yet\n", encoding="utf-8")
    report = runtime.simerics.inspect_results(str(out))
    assert report["mechanical_ok"] is False
    assert report["iteration_count"] == 0
    assert report["first_iteration"] is None and report["last_iteration"] is None
    assert report["iterations_contiguous"] is False
    assert report["metrics_last"] is None
    assert "no iterations recorded" in report["issues"]
    assert "normal steady completion marker missing" in report["issues"]

    with pytest.raises(SimericsRunError, match="does not exist"):
        runtime.simerics.inspect_results(str(tmp_path / "missing.out"))
    with pytest.raises(SimericsRunError, match="absolute path"):
        runtime.simerics.inspect_results("relative.out")
    with pytest.raises(SimericsRunError, match=r"\.out"):
        runtime.simerics.inspect_results(str(EVIDENCE / "run-input_integrals.txt"))
    with pytest.raises(SimericsRunError, match="integrals_path does not exist"):
        runtime.simerics.inspect_results(
            str(EVIDENCE / "run-input.out"),
            integrals_path=str(tmp_path / "missing_integrals.txt"),
        )
    with pytest.raises(SimericsRunError, match="stderr_path does not exist"):
        runtime.simerics.inspect_results(
            str(EVIDENCE / "run-input.out"), stderr_path=str(tmp_path / "missing.stderr.log")
        )

    malformed = tmp_path / "malformed.out"
    malformed.write_text("=== Iteration #" + "9" * 5000 + "\n", encoding="utf-8")
    with pytest.raises(SimericsRunError, match="cannot inspect Simerics result files"):
        runtime.simerics.inspect_results(str(malformed))


def test_stderr_content_is_bounded_and_counted(tmp_path):
    runtime = _runtime(tmp_path)
    out = tmp_path / "input.out"
    shutil.copyfile(EVIDENCE / "run-input.out", out)
    shutil.copyfile(EVIDENCE / "run-input_integrals.txt", tmp_path / "input_integrals.txt")
    stderr = tmp_path / "sim.stderr.log"
    stderr.write_text("\n".join(f"warning line {index}" for index in range(105)), encoding="utf-8")
    report = runtime.simerics.inspect_results(str(out))
    assert report["inputs"]["stderr"]["exists"] is True
    assert report["stderr"]["checked"] is True
    assert report["stderr"]["nonempty"] is True
    assert report["stderr"]["line_count"] == 105
    assert len(report["stderr"]["lines"]) == 100
    assert report["stderr"]["truncated"] is True
    assert "solver stderr is not empty" in report["issues"]
