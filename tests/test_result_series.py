from __future__ import annotations

import hashlib
from pathlib import Path

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.simerics.results import (
    build_bounded_history,
    parse_integrals,
    parse_out,
)
from cfturbo_mcp.modules.jobs.models import JobState

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "validation" / "evidence" / "baseline"
SMOKE = ROOT / "validation" / "evidence" / "milestone4-simerics"


def _runtime(tmp_path: Path):
    return build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))


def _stage(source_id: str, out: Path, integrals: Path, *, stderr: Path | None = None) -> dict:
    return {
        "source_id": source_id,
        "outputs": {
            "out": str(out),
            "integrals": str(integrals),
            "stderr": str(stderr) if stderr is not None else None,
        },
    }


def test_bounded_series_preserves_raw_metrics_residuals_iteration_and_source():
    out_path = BASELINE / "baseline.out"
    integrals_path = BASELINE / "baseline_integrals.txt"
    report = build_bounded_history(
        [_stage("root", out_path, integrals_path)],
        first_n=2,
        last_n=2,
        max_rows=10,
    )
    assert report["available"]["row_count"] == 500
    assert report["available"]["first_iteration"] == 1
    assert report["available"]["last_iteration"] == 500
    assert report["available"]["duplicate_iterations"] is False
    assert report["selected_count"] == 4 and report["returned_count"] == 4
    assert report["truncated_by_max_rows"] is False
    assert [row["iteration"] for row in report["rows"]] == [1, 2, 499, 500]
    out = parse_out(out_path)
    integrals = parse_integrals(integrals_path)
    parsed_rows = {index + 1: row for index, row in enumerate(integrals["rows"])}
    for row in report["rows"]:
        assert row["source_id"] == "root"
        raw = parsed_rows[row["iteration"]]
        assert row["metrics"]["H_m"] == float(raw["userdef.H"])
        assert row["metrics"]["eff_tt"] == float(raw["userdef.Eff_tt"])
        assert row["metrics"]["mass_imbalance_2"] == float(raw["userdef.mImbalance2"])
        assert row["residuals"] == out["residuals_by_iteration"][row["iteration"]]
    assert report["columns"]["metrics"]["H_m"] == "userdef.H"
    assert report["columns"]["residuals"]["Flow:V"] == "res_flow_v"
    source = report["sources"][0]
    assert source["source_id"] == "root"
    assert source["out"]["sha256"] == hashlib.sha256(out_path.read_bytes()).hexdigest()
    assert source["integrals"]["sha256"] == hashlib.sha256(integrals_path.read_bytes()).hexdigest()
    assert source["warning_count"] == 0 and source["solver_error_count"] == 0
    assert source["stderr"] is None


def test_series_selectors_are_union_ordered_by_iteration_and_bounded():
    out_path = SMOKE / "run-input.out"
    integrals_path = SMOKE / "run-input_integrals.txt"
    stage = _stage("smoke", out_path, integrals_path)
    stage_list = [stage]
    ranged = build_bounded_history(stage_list, iteration_start=9, iteration_end=10)
    assert [row["iteration"] for row in ranged["rows"]] == [9, 10]
    union = build_bounded_history(stage_list, first_n=2, last_n=2, iteration_start=9, iteration_end=10)
    assert [row["iteration"] for row in union["rows"]] == [1, 2, 9, 10]
    assert union["selected_count"] == 4  # duplicate range/last rows are emitted once
    capped = build_bounded_history(stage_list, first_n=2, last_n=2, max_rows=3)
    assert [row["iteration"] for row in capped["rows"]] == [1, 2, 9]
    assert capped["selected_count"] == 4 and capped["returned_count"] == 3
    assert capped["truncated_by_max_rows"] is True
    none = build_bounded_history(stage_list)
    assert none["rows"] == []
    assert none["available"]["row_count"] == 10
    assert none["selection"]["requested"] is False


def test_series_merges_explicit_chain_and_attributes_rows_to_stage():
    report = build_bounded_history(
        [
            _stage("job_root", BASELINE / "baseline.out", BASELINE / "baseline_integrals.txt"),
            _stage(
                "job_continue",
                BASELINE / "continuation.out",
                BASELINE / "continuation_integrals.txt",
            ),
        ],
        last_n=2,
        max_rows=10,
    )
    assert report["available"]["row_count"] == 672
    assert report["available"]["first_iteration"] == 1
    assert report["available"]["last_iteration"] == 672
    assert [row["iteration"] for row in report["rows"]] == [671, 672]
    assert all(row["source_id"] == "job_continue" for row in report["rows"])
    assert [source["source_id"] for source in report["sources"]] == ["job_root", "job_continue"]
    first = build_bounded_history(
        [
            _stage("job_root", BASELINE / "baseline.out", BASELINE / "baseline_integrals.txt"),
            _stage(
                "job_continue",
                BASELINE / "continuation.out",
                BASELINE / "continuation_integrals.txt",
            ),
        ],
        iteration_start=500,
        iteration_end=501,
    )
    assert [(row["iteration"], row["source_id"]) for row in first["rows"]] == [
        (500, "job_root"),
        (501, "job_continue"),
    ]


def test_get_results_and_analyze_accept_bounded_slices(tmp_path):
    runtime = _runtime(tmp_path)
    out_path = BASELINE / "baseline.out"
    integrals_path = BASELINE / "baseline_integrals.txt"
    job = runtime.job_store.create_job(
        "sim_run",
        "simerics",
        {"iterations": 500},
    )
    runtime.job_store.transition(job.id, JobState.RUNNING, "solving", "fixture")
    runtime.job_store.transition(
        job.id,
        JobState.SUCCEEDED,
        "verified",
        "fixture",
        result={
            "outputs": {
                "out": str(out_path),
                "integrals": str(integrals_path),
                "stderr": None,
            },
            "requested_iterations": 500,
            "last_iteration": 500,
        },
    )
    base = runtime.simerics.get_results(job.id)
    assert "series" not in base
    data = runtime.simerics.get_results(job.id, last_n=2)
    assert data["series"]["returned_count"] == 2
    assert [row["iteration"] for row in data["series"]["rows"]] == [499, 500]
    assert data["series"]["sources"][0]["job_id"] == job.id
    assert data["series"]["rows"][-1]["metrics"]["H_m"] == 162.648

    report = runtime.simerics.analyze_run(job.id, last_n=1, history_job_ids=[job.id])
    assert report["series"]["available"]["row_count"] == 500
    assert report["series"]["rows"][0]["iteration"] == 500
    assert report["series"]["rows"][0]["source_id"] == job.id
    assert report["series"]["rows"][0]["metrics"] == report["last_metrics"]


def test_path_inspector_returns_bounded_series_matching_last_metrics(tmp_path):
    runtime = _runtime(tmp_path)
    out = SMOKE / "run-input.out"
    report = runtime.simerics.inspect_results(
        str(out),
        stderr_path=str(SMOKE / "run-sim.stderr.log"),
        first_n=1,
        last_n=1,
        max_rows=2,
    )
    series = report["series"]
    assert series["returned_count"] == 2
    assert [row["iteration"] for row in series["rows"]] == [1, 10]
    assert series["rows"][-1]["metrics"] == report["metrics_last"]
    assert series["rows"][-1]["residuals"] == report["residuals_last"]
    assert series["sources"][0]["source_id"] == "path"
    assert series["sources"][0]["out"]["path"] == str(out.resolve())
    assert series["sources"][0]["stderr_line_count"] == 0
    assert series["sources"][0]["stderr"]["bytes"] == 0

    import shutil

    shutil.copyfile(out, tmp_path / "orphan.out")
    orphan = runtime.simerics.inspect_results(str(tmp_path / "orphan.out"), first_n=1)
    assert orphan["series"]["available"] is False
    assert "integrals" in orphan["series"]["reason"]
