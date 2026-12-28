from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.simerics.case import (
    contained_path,
    copy_mesh_case,
    inspect_spro,
    sole_sgrd_include,
    write_mesh_manifest,
)
from cfturbo_mcp.integrations.simerics.controls import apply_expression_updates
from cfturbo_mcp.integrations.simerics.results import analyze_history, assess_run
from cfturbo_mcp.integrations.simerics.runner import SimericsRunner
from cfturbo_mcp.modules.jobs.models import JobState
from cfturbo_mcp.shared.errors import JobCancelled, SimericsRunError
from cfturbo_mcp.worker import run_job

EVIDENCE = Path(__file__).resolve().parents[1] / "validation" / "evidence"


def _mesh_spro(tmp_path: Path, *, text: str | None = None) -> Path:
    (tmp_path / "input.sgrd").write_bytes(b"mesh")
    body = text or (
        "<simulation>\n<expressions>\n"
        "vflow_out = 0.15\npt_in = 200000\nOmega2 = 3580\n"
        '</expressions>\n<include file="input.sgrd"/>\n'
        '<module type="share" iteration="10" save_result_interval="10"/>\n'
        "</simulation>\n"
    )
    path = tmp_path / "input.spro"
    path.write_text(body, encoding="utf-8")
    info = inspect_spro(path)
    write_mesh_manifest(
        path,
        export_spro_sha256=info["sha256"],
        geometry_sha256=hashlib.sha256(b"mesh").hexdigest(),
        stl_count=1,
    )
    return path


def _runtime(tmp_path: Path):
    apps = tmp_path / "apps"
    apps.mkdir()
    for name in ("CFturbo.exe", "SimericsMP+.exe", "SimericsMP.exe"):
        (apps / name).write_bytes(b"MZ")
    return build_runtime(
        ServerConfig.from_values(
            state_dir=tmp_path / "state",
            cfturbo_exe=apps / "CFturbo.exe",
            simerics_plus_exe=apps / "SimericsMP+.exe",
            simerics_mp_exe=apps / "SimericsMP.exe",
        )
    )


def _integral_for_flow(path: Path, flow: float) -> None:
    lines = (EVIDENCE / "milestone4-simerics" / "run-input_integrals.txt").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    index = header.index("userdef.v")
    for number in range(1, len(lines)):
        row = lines[number].split("\t")
        row[index] = repr(flow)
        lines[number] = "\t".join(row)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_contained_path_rejects_traversal_absolute_and_ads(tmp_path):
    with pytest.raises(ValueError):
        contained_path(tmp_path, r"..\outside.sgrd")
    with pytest.raises(ValueError):
        contained_path(tmp_path, str(tmp_path.parent / "outside.sgrd"))
    with pytest.raises(ValueError):
        contained_path(tmp_path, r"C:\Windows\win.ini")
    with pytest.raises(ValueError):
        contained_path(tmp_path, "input.sgrd:secret")
    assert contained_path(tmp_path, r"nested\mesh.sgrd").is_relative_to(tmp_path.resolve())


def test_inspect_rejects_escaping_reference_and_copy_handles_all_includes(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.sgrd"
    outside.write_bytes(b"mesh")
    unsafe = project / "unsafe.spro"
    unsafe.write_text(
        '<simulation><expressions>vflow_out = 0.15</expressions><include file="../outside.sgrd"/></simulation>',
        encoding="utf-8",
    )
    info = inspect_spro(unsafe)
    assert info["mesh_ready"] is False
    assert "../outside.sgrd" in info["invalid_references"]
    with pytest.raises(ValueError):
        contained_path(project, "../outside.sgrd")

    (project / "nested").mkdir()
    (project / "extra.dat").write_text("extra", encoding="utf-8")
    (project / "nested" / "mesh.sgrd").write_bytes(b"mesh")
    safe = project / "safe.spro"
    safe.write_text(
        "<simulation><expressions>vflow_out = 0.15</expressions>"
        '<include file="extra.dat"/><include file="nested/mesh.sgrd"/></simulation>',
        encoding="utf-8",
    )
    safe_info = inspect_spro(safe)
    assert safe_info["mesh_ready"] is True
    assert sole_sgrd_include(safe_info)["name"] == "nested/mesh.sgrd"
    copied = copy_mesh_case(safe, safe_info, tmp_path / "copied")
    copied_info = inspect_spro(copied)
    assert copied_info["mesh_ready"] is True
    assert (tmp_path / "copied" / "extra.dat").is_file()
    assert (tmp_path / "copied" / "nested" / "mesh.sgrd").is_file()


def test_duplicate_expression_is_rejected_and_failed_derived_dir_is_cleaned(tmp_path):
    text = "vflow_out = 0.15\nvflow_out = 0.16\npt_in = 200000\n"
    with pytest.raises(ValueError, match="exactly once"):
        apply_expression_updates(text, {"vflow_out": 0.14})

    project = tmp_path / "project"
    project.mkdir()
    spro = _mesh_spro(
        project,
        text=(
            "<simulation>\n<expressions>\nvflow_out = 0.15\nvflow_out = 0.16\n"
            'pt_in = 200000\n</expressions>\n<include file="input.sgrd"/>\n</simulation>\n'
        ),
    )
    runtime = _runtime(tmp_path)
    with pytest.raises(SimericsRunError, match="exactly once"):
        runtime.simerics.set_operating_point(str(spro), flow_rate_m3s=0.14)
    derived_root = tmp_path / "state" / "derived"
    assert not list(derived_root.glob("*"))


def test_mesh_binding_rejects_changed_sgrd_or_spro_and_refreshes_derived_case(tmp_path):
    runtime = _runtime(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    source = _mesh_spro(project)
    info = inspect_spro(source)
    assert info["mesh_binding"]["bound"] is True

    derived = runtime.simerics.set_operating_point(str(source), flow_rate_m3s=0.16)
    derived_info = inspect_spro(Path(derived["case_spro"]))
    assert derived_info["mesh_binding"]["bound"] is True

    (project / "input.sgrd").write_bytes(b"tampered mesh")
    changed = inspect_spro(source)
    assert changed["mesh_ready"] is True
    assert changed["mesh_binding"]["bound"] is False
    with pytest.raises(SimericsRunError, match="mesh binding"):
        runtime.simerics.submit_run(str(source), iterations=10)
    (project / "input.sgrd").write_bytes(b"mesh")
    source.write_text(source.read_text(encoding="utf-8") + "\n<!-- changed -->\n", encoding="utf-8")
    with pytest.raises(SimericsRunError, match="mesh binding"):
        runtime.simerics.submit_run(str(source), iterations=10)


def test_sim_run_rejects_source_changed_after_submission(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    source = _mesh_spro(project)
    monkeypatch.setattr(
        runtime.simerics.launcher,
        "submit",
        lambda operation, resource, payload=None, *, parent_job_id=None: runtime.job_store.create_job(
            operation, resource, payload, parent_job_id=parent_job_id
        ),
    )
    job = runtime.simerics.submit_run(str(source), iterations=10)
    (project / "input.sgrd").write_bytes(b"replaced mesh")
    with pytest.raises(SimericsRunError, match="cannot create pinned run input"):
        runtime.simerics.execute_run(job.id)


def _npsh_source(tmp_path: Path) -> Path:
    project = tmp_path / "npsh-project"
    project.mkdir()
    body = (
        "<simulation>\n<expressions>\n"
        "vflow_out = 0.15\npt_in = 200000\nOmega2 = 3580\n"
        "rho = 1000\ng = 9.81\np_vap = 2300\n"
        "</expressions>\n"
        '<include file="input.sgrd"/>\n'
        '<module type="share" iteration="10" save_result_interval="10"/>\n'
        "</simulation>\n"
    )
    return _mesh_spro(project, text=body)


def test_npsh_reference_failure_keeps_solved_points_and_checkpoint_on_success(tmp_path, monkeypatch):
    import json

    runtime = _runtime(tmp_path)
    source = _npsh_source(tmp_path)
    monkeypatch.setattr(
        runtime.npsh.launcher,
        "submit",
        lambda operation, resource, payload=None, *, parent_job_id=None: runtime.job_store.create_job(
            operation, resource, payload, parent_job_id=parent_job_id
        ),
    )
    _FakeRunner.calls = []
    _FakeRunner.source_to_mutate = None
    _FakeRunner.fail_on_call = 0
    reference_pressure = 2300.0 + 10.0 * 1000.0 * 9.81

    def run_with_bad_reference(spro_path, **kwargs):
        result = _FakeRunner(None).run(spro_path, **kwargs)
        text = spro_path.read_text(encoding="utf-8")
        pressure = float(re.search(r"pt_in\s*=\s*([0-9.eE+-]+)", text).group(1))
        if math.isclose(pressure, reference_pressure, rel_tol=1e-10):
            integrals = spro_path.parent / "input_integrals.txt"
            lines = integrals.read_text(encoding="utf-8").splitlines()
            header = lines[0].split("\t")
            last = lines[-1].split("\t")
            last[header.index("userdef.H")] = "0"
            lines[-1] = "\t".join(last)
            integrals.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return result

    monkeypatch.setattr(runtime.npsh.platform, "run_solver", run_with_bad_reference)
    job = runtime.npsh.submit_npsh(
        str(source),
        [20.0, 10.0],
        iterations=10,
        recent_window=5,
        reference_npsha_m=10.0,
    )
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.result is not None
    assert len(failed.result["points"]) == 2
    assert failed.result["status"] == "incomplete_due_to_failure"
    assert "positive measured head" in failed.error_message

    _FakeRunner.calls = []
    monkeypatch.setattr(runtime.npsh.platform, "run_solver", _FakeRunner(None).run)
    good = runtime.npsh.submit_npsh(
        str(source),
        [20.0, 10.0],
        iterations=10,
        recent_window=5,
        reference_npsha_m=10.0,
    )
    assert run_job(runtime, good.id) == 0
    done = runtime.job_store.require_job(good.id)
    assert done.state == JobState.SUCCEEDED
    checkpoint = next(item for item in runtime.job_store.artifacts(good.id) if item.role == "npsh.completed.json")
    snapshot = json.loads(runtime.artifact_store.full_path(checkpoint).read_text(encoding="utf-8"))
    assert {point["npsha_m"] for point in snapshot["points"]} == {10.0, 20.0}
    assert all("head_drop_fraction" in point for point in snapshot["points"])


def test_analyze_rejects_iteration_contiguous_but_unlinked_history(tmp_path):
    runtime = _runtime(tmp_path)
    root = EVIDENCE / "milestone4-simerics"
    continuation = EVIDENCE / "milestone7-continuation"

    def stage_result(directory: Path, requested: int) -> dict[str, object]:
        return {
            "requested_iterations": requested,
            "last_iteration": requested,
            "outputs": {
                "out": str(directory / "run-input.out"),
                "integrals": str(directory / "run-input_integrals.txt"),
                "stderr": str(directory / "run-sim.stderr.log"),
            },
        }

    first = runtime.job_store.create_job("sim_run", "simerics", {})
    unrelated = runtime.job_store.create_job("sim_continue", "simerics", {}, parent_job_id=None)
    for job in (first, unrelated):
        assert runtime.job_store.claim(job.id, "test") is not None
    runtime.job_store.transition(first.id, JobState.SUCCEEDED, "verified", "ok", result=stage_result(root, 10))
    runtime.job_store.transition(
        unrelated.id, JobState.SUCCEEDED, "verified", "ok", result=stage_result(continuation, 20)
    )
    with pytest.raises(SimericsRunError, match="does not continue"):
        runtime.simerics.analyze_run(unrelated.id, recent_window=10, history_job_ids=[first.id, unrelated.id])


def test_mass_imbalance_and_eff_are_reported_as_raw_values_not_threshold_verdicts(tmp_path):
    base = EVIDENCE / "baseline"
    lines = (base / "baseline_integrals.txt").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    row = lines[-1].split("\t")
    row[header.index("userdef.mImbalance1")] = "0.5"
    lines[-1] = "\t".join(row)
    integrals = tmp_path / "integrals.txt"
    integrals.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = analyze_history(base / "baseline.out", integrals, base / "stderr.log", 500)
    assert report["mechanical_ok"] is True
    assert report["mass_imbalances"]["mass_imbalance_1"] == 0.5
    for forbidden in (
        "mass_balance_ok",
        "stability_ok",
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
    ):
        assert forbidden not in report

    lines = (base / "baseline_integrals.txt").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    eff_index = header.index("userdef.Eff_tt")
    for number in range(len(lines) - 20, len(lines)):
        row = lines[number].split("\t")
        row[eff_index] = str(float(row[eff_index]) * 1.5)
        lines[number] = "\t".join(row)
    integrals.write_text("\n".join(lines) + "\n", encoding="utf-8")
    invalid_eff = analyze_history(base / "baseline.out", integrals, base / "stderr.log", 500)
    assert invalid_eff["mechanical_ok"] is True
    assert invalid_eff["stability"]["eff_tt"]["max"] is not None
    assert "convergence_status" not in invalid_eff and "quality_flags" not in invalid_eff


def test_short_stage_reports_ten_iterations_without_smoke_label():
    base = EVIDENCE / "milestone4-simerics"
    assessment = assess_run(
        base / "run-input.out",
        base / "run-input_integrals.txt",
        base / "run-sim.stderr.log",
        requested_iterations=500,
    )
    analysis = analyze_history(
        base / "run-input.out",
        base / "run-input_integrals.txt",
        base / "run-sim.stderr.log",
        requested_iterations=500,
    )
    assert assessment["mechanical_ok"] is True
    assert assessment["iteration_count"] == 10 and assessment["last_iteration"] == 10
    assert analysis["mechanical_ok"] is True and analysis["iterations"] == 10
    assert "convergence_status" not in assessment and "convergence_status" not in analysis


class _FakeRunner:
    calls: list[tuple[str, str]] = []
    source_to_mutate: Path | None = None
    fail_on_call = 0

    def __init__(self, exe):
        self.exe = exe

    def run(
        self,
        spro_path,
        *,
        iterations,
        timeout_s,
        stdout_path,
        stderr_path,
        on_tick=None,
        should_cancel=None,
        on_start=None,
        save_result_interval=None,
        restart_from=None,
    ):
        type(self).calls.append(
            (
                next(
                    x.strip()
                    for x in spro_path.read_text(encoding="utf-8").splitlines()
                    if x.strip().startswith("vflow_out =")
                ),
                next(
                    x.strip()
                    for x in spro_path.read_text(encoding="utf-8").splitlines()
                    if x.strip().startswith("pt_in =")
                ),
            )
        )
        call_no = len(type(self).calls)
        flow = float(re.search(r"vflow_out\s*=\s*([0-9.eE+-]+)", spro_path.read_text(encoding="utf-8")).group(1))
        work = spro_path.parent
        shutil.copyfile(EVIDENCE / "milestone4-simerics" / "run-input.out", work / "input.out")
        _integral_for_flow(work / "input_integrals.txt", flow)
        stdout_path.write_text("", encoding="utf-8")
        if call_no == type(self).fail_on_call:
            stderr_path.write_text("partial diagnostic\n", encoding="utf-8")
            raise SimericsRunError("simulated point failure")
        stderr_path.write_text("", encoding="utf-8")
        if call_no == 1 and type(self).source_to_mutate is not None:
            source = type(self).source_to_mutate
            source.write_text(
                source.read_text(encoding="utf-8").replace("pt_in = 200000", "pt_in = 100000"),
                encoding="utf-8",
            )
        return {"duration_ms": 1}


def _curve_job(runtime, source: Path, flows: list[float]):
    spro_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    sgrd_sha = hashlib.sha256((source.parent / "input.sgrd").read_bytes()).hexdigest()
    return runtime.job_store.create_job(
        "pump_curve_run",
        "experiments",
        {
            "source_spro": str(source),
            "flows_m3s": flows,
            "iterations": 10,
            "per_point_timeout_s": 60,
            "recent_window": 10,
            "source_spro_sha256": spro_sha,
            "source_sgrd_sha256": sgrd_sha,
        },
    )


def test_curve_freezes_snapshot_and_survives_source_change_mid_run(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    source = _mesh_spro(project)
    original_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    job = _curve_job(runtime, source, [0.15, 0.16])
    _FakeRunner.calls = []
    _FakeRunner.source_to_mutate = source
    _FakeRunner.fail_on_call = 0
    monkeypatch.setattr(runtime.experiments.platform, "run_solver", _FakeRunner(None).run)

    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.state == JobState.SUCCEEDED
    assert _FakeRunner.calls == [
        ("vflow_out = 0.15", "pt_in = 200000"),
        ("vflow_out = 0.16", "pt_in = 200000"),
    ]
    assert done.result["source_spro_sha256"] == original_sha
    assert done.result["point_count"] == 2
    assert "pt_in = 100000" in source.read_text(encoding="utf-8")
    snapshot = Path(done.result["source_snapshot_spro"])
    assert "pt_in = 200000" in snapshot.read_text(encoding="utf-8")
    assert not list((tmp_path / "state" / "derived").glob("*"))


def test_curve_rejects_source_changed_after_submission(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    source = _mesh_spro(project)
    job = _curve_job(runtime, source, [0.15])
    source.write_text(source.read_text(encoding="utf-8").replace("200000", "100000"), encoding="utf-8")
    _FakeRunner.calls = []
    _FakeRunner.source_to_mutate = None
    _FakeRunner.fail_on_call = 0
    monkeypatch.setattr(runtime.experiments.platform, "run_solver", _FakeRunner(None).run)
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert "changed after this curve job was submitted" in failed.error_message
    assert _FakeRunner.calls == []


def test_curve_failure_keeps_partial_points_checkpoint_and_logs(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    source = _mesh_spro(project)
    job = _curve_job(runtime, source, [0.15, 0.16])
    _FakeRunner.calls = []
    _FakeRunner.source_to_mutate = None
    _FakeRunner.fail_on_call = 2
    monkeypatch.setattr(runtime.experiments.platform, "run_solver", _FakeRunner(None).run)
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.result is not None
    partial = failed.result
    assert "curve_status" not in partial and "engineering_performance_claim" not in partial
    assert partial["error"]
    assert len(partial["points"]) == 1
    assert partial["failed_flow_m3s"] == 0.16
    roles = {item.role for item in runtime.job_store.artifacts(job.id)}
    assert "curve.checkpoint.01.json" in roles
    assert "curve.point.01.integrals.txt" in roles
    assert "curve.point.02.stderr.log" in roles
    results = runtime.simerics.get_results(job.id)
    assert results["available"] is False
    assert results["state"] == "failed"
    assert len(results["points"]) == 1


def test_simerics_runner_cancellation_kills_process_before_raising(tmp_path, monkeypatch):
    import cfturbo_mcp.integrations.simerics.runner as runner_module

    spro = _mesh_spro(tmp_path)

    class FakeProcess:
        pid = 43210
        returncode = None

        def __init__(self):
            self.killed = False

        def poll(self):
            return -9 if self.killed else None

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            self.killed = True
            self.returncode = -9
            return -9

    fake = FakeProcess()
    monkeypatch.setattr(runner_module.subprocess, "Popen", lambda *a, **k: fake)
    monkeypatch.setattr(runner_module, "_kill_process_tree", lambda proc: proc.kill())
    with pytest.raises(JobCancelled, match="cancelled"):
        SimericsRunner(tmp_path / "fake.exe").run(
            spro,
            iterations=10,
            timeout_s=30,
            stdout_path=tmp_path / "stdout.log",
            stderr_path=tmp_path / "stderr.log",
            should_cancel=lambda: True,
        )
    assert fake.killed is True


def test_standalone_derived_cases_have_bounded_ttl(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_DERIVED_RETENTION_DAYS", "1")
    runtime = _runtime(tmp_path)
    root = tmp_path / "state" / "derived"
    old = root / "old_case"
    fresh = root / "fresh_case"
    old.mkdir(parents=True)
    fresh.mkdir()
    stamp = 1_700_000_000
    os.utime(old, (stamp, stamp))
    runtime.simerics.prune_expired_derived()
    assert not old.exists()
    assert fresh.exists()
