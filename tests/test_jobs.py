import hashlib
import os
import sqlite3
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.jobs.launcher import windowless_python
from cfturbo_mcp.integrations.storage.artifacts import ArtifactStore
from cfturbo_mcp.integrations.storage.jobs import SqliteJobStore
from cfturbo_mcp.integrations.windows.processes import process_is_alive, process_start_time
from cfturbo_mcp.modules.jobs.models import TERMINAL_STATES, JobState, utc_now
from cfturbo_mcp.modules.jobs.service import JobService
from cfturbo_mcp.shared.errors import (
    InvalidJobTransition,
    JobCancelled,
    JobNotFoundError,
)
from cfturbo_mcp.worker import run_job


def test_job_lifecycle_persists_and_hides_payload(tmp_path):
    store = SqliteJobStore(tmp_path)
    service = JobService(store)
    job = service.submit("sim_run", "simerics", {"secret_internal": "large payload"})
    assert job.state == JobState.QUEUED
    assert (tmp_path / "jobs" / job.id / "request.json").is_file()

    same = SqliteJobStore(tmp_path).get_job(job.id)
    assert same is not None and same.operation == "sim_run"
    view = service.get_view(job.id)
    assert "payload" not in view
    assert view["state"] == "queued"
    assert view["next_poll_ms"] == 1000

    running = store.transition(job.id, JobState.RUNNING, "launching", "started", worker_pid=1234)
    assert running.started_at is not None
    assert running.worker_pid == 1234
    done = store.transition(job.id, JobState.SUCCEEDED, "verified", "result verified", result={"H_m": 162.775})
    assert done.finished_at is not None and done.result == {"H_m": 162.775}
    assert service.get_view(job.id)["terminal"] is True
    with pytest.raises(InvalidJobTransition):
        store.transition(job.id, JobState.RUNNING, "again")


def test_windows_process_identity_is_populated_and_checked():
    started = process_start_time(os.getpid())
    assert isinstance(started, float)
    assert process_is_alive(os.getpid(), started) is True
    assert process_is_alive(os.getpid(), started + 1.0) is False


def test_windowless_python_prefers_the_pythonw_sibling_only_on_windows(tmp_path):
    console = tmp_path / "python.exe"
    windowless = tmp_path / "pythonw.exe"
    console.write_bytes(b"MZ")
    assert windowless_python(console, platform="nt") == str(console)

    windowless.write_bytes(b"MZ")
    assert windowless_python(console, platform="nt") == str(windowless)
    assert windowless_python(windowless, platform="nt") == str(windowless)
    assert windowless_python(console, platform="posix") == str(console)


def test_queued_job_cancel_and_running_cancel_request(tmp_path):
    store = SqliteJobStore(tmp_path)
    first = store.create_job("cft_export", "cfturbo")
    cancelled = store.cancel(first.id)
    assert cancelled.state == JobState.CANCELLED
    assert cancelled.finished_at is not None

    second = store.create_job("sim_run", "simerics")
    store.transition(second.id, JobState.RUNNING, "solve", worker_pid=99)
    requested = store.cancel(second.id)
    assert requested.state == JobState.RUNNING
    assert requested.cancel_requested is True
    assert "Cancellation requested" in [event.message for event in store.events(second.id)]


def test_terminal_states_are_exhaustive():
    assert {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.INTERRUPTED} == TERMINAL_STATES


def test_missing_job_errors(tmp_path):
    store = SqliteJobStore(tmp_path)
    with pytest.raises(JobNotFoundError):
        store.artifacts("job_0000000000000000")
    with pytest.raises(JobNotFoundError):
        store.transition("job_0000000000000000", JobState.RUNNING, "x")


def test_artifact_store_is_content_addressed_and_attachable(tmp_path):
    art = ArtifactStore(tmp_path)
    payload = b"residual\t1\n"
    ref = art.put_bytes(payload, "run.out", media_type="text/plain", original_name="run.out")
    assert ref.sha256 == hashlib.sha256(payload).hexdigest()
    assert ref.size_bytes == len(payload)
    assert ref.path.startswith("artifacts/sha256/")
    assert art.verify(ref)
    again = art.put_bytes(payload, "another-role")
    assert again.path == ref.path
    source = tmp_path / "source.txt"
    source.write_bytes(payload)
    copied = art.put_file(source, "copy.out")
    assert copied.sha256 == ref.sha256

    store = SqliteJobStore(tmp_path)
    job = store.create_job("baseline", "simerics")
    store.attach_artifact(job.id, ref)
    store.attach_artifact(job.id, ref)
    refs = store.artifacts(job.id)
    assert len(refs) == 1 and refs[0].role == "run.out"
    # A corrupt blob in the content-addressed store is repaired instead of
    # being trusted forever just because the destination path exists.
    blob = art.full_path(ref)
    blob.write_bytes(b"BADDATA\t1\n")
    assert art.verify(ref) is False
    repaired = art.put_bytes(payload, "run.out.repaired")
    assert art.verify(repaired) is True
    assert repaired.sha256 == ref.sha256
    assert blob.read_bytes() == payload


def test_atomic_claim_is_exclusive_and_lease_can_be_renewed(tmp_path):
    store = SqliteJobStore(tmp_path)
    job = store.create_job("sim_run", "simerics")
    first = store.claim(job.id, "owner-a", lease_seconds=30, worker_pid=111)
    assert first is not None and first.state == JobState.RUNNING
    assert first.lease_owner == "owner-a" and first.worker_pid == 111
    assert store.claim(job.id, "owner-b", lease_seconds=30, worker_pid=222) is None
    assert store.renew_lease(job.id, "owner-b") is False
    assert store.renew_lease(job.id, "owner-a") is True


def test_cancel_queued_blocks_claim_and_running_cancel_is_cooperative(tmp_path):
    store = SqliteJobStore(tmp_path)
    queued = store.create_job("sim_run", "simerics")
    cancelled = store.cancel(queued.id)
    assert cancelled.state == JobState.CANCELLED
    assert store.claim(queued.id, "late-worker") is None

    running = store.create_job("sim_run", "simerics")
    assert store.claim(running.id, "owner", lease_seconds=30) is not None
    requested = store.cancel(running.id)
    assert requested.state == JobState.RUNNING
    assert requested.cancel_requested is True
    service = JobService(store)
    assert service.cancellation_requested(running.id) is True
    assert "next control check" in service.cancel_view(running.id)["cancel_outcome"]


def test_expired_lease_and_unstarted_queue_recover_as_interrupted(tmp_path):
    store = SqliteJobStore(tmp_path)
    expired = store.create_job("sim_run", "simerics")
    assert store.claim(expired.id, "dead-worker", lease_seconds=-1) is not None
    recovered = store.recover_stale_jobs(job_id=expired.id)
    assert recovered == [expired.id]
    done = store.require_job(expired.id)
    assert done.state == JobState.INTERRUPTED
    assert done.error_code == "WORKER_LEASE_EXPIRED"
    assert JobService(store).cancellation_requested(expired.id) is False
    with pytest.raises(InvalidJobTransition):
        store.transition(expired.id, JobState.SUCCEEDED, "late", "must not overwrite")

    never_started = store.create_job("sim_run", "simerics")
    assert store.recover_stale_jobs(max_queued_age_seconds=-1) == [never_started.id]
    assert store.require_job(never_started.id).error_code == "WORKER_NOT_STARTED"


def test_expired_lease_does_not_interrupt_a_live_recorded_worker(tmp_path):
    store = SqliteJobStore(tmp_path)
    job = store.create_job("sim_run", "simerics")
    claimed = store.claim(
        job.id,
        "live-worker",
        lease_seconds=-1,
        worker_pid=os.getpid(),
        worker_process_start_time=process_start_time(os.getpid()),
    )
    assert claimed is not None
    assert store.recover_stale_jobs(job_id=job.id) == []
    assert store.require_job(job.id).state == JobState.RUNNING


def test_success_transition_cannot_overwrite_a_committed_cancel_request(tmp_path):
    store = SqliteJobStore(tmp_path)
    job = store.create_job("sim_run", "simerics")
    assert store.claim(job.id, "owner") is not None
    store.cancel(job.id)
    with pytest.raises(JobCancelled, match="cancellation was requested"):
        store.transition(job.id, JobState.SUCCEEDED, "verified", "late success")
    assert store.require_job(job.id).state == JobState.RUNNING


def test_cancel_requested_between_final_check_and_commit_settles_as_cancelled(tmp_path):
    apps = tmp_path / "apps"
    apps.mkdir()
    for name in ("SimericsMP+.exe", "CFturbo.exe", "x.exe"):
        (apps / name).write_bytes(b"MZ")
    runtime = build_runtime(
        ServerConfig.from_values(
            state_dir=tmp_path / "state",
            cfturbo_exe=apps / "CFturbo.exe",
            simerics_plus_exe=apps / "SimericsMP+.exe",
        )
    )
    job = runtime.job_store.create_job("sim_run", "simerics", {})
    runtime.simerics.execute_run = lambda _job_id: {"ok": True}
    original = runtime.jobs.cancellation_requested
    calls = [0]

    def race(job_id):
        calls[0] += 1
        decision = original(job_id)
        if calls[0] == 2:
            runtime.job_store.cancel(job_id)
        return decision

    runtime.jobs.cancellation_requested = race
    assert run_job(runtime, job.id) == 1
    final = runtime.job_store.require_job(job.id)
    assert final.state == JobState.CANCELLED
    assert final.cancel_requested is True


def test_run_job_turns_jobcancelled_into_cancelled_and_duplicate_worker_runs_once(tmp_path):
    apps = tmp_path / "apps"
    apps.mkdir()
    exe = apps / "CFturbo.exe"
    exe.write_bytes(b"MZ")
    runtime = build_runtime(
        ServerConfig.from_values(
            state_dir=tmp_path / "state",
            cfturbo_exe=exe,
            simerics_plus_exe=apps / "plus.exe",
            simerics_mp_exe=apps / "mp.exe",
        )
    )
    job = runtime.job_store.create_job("cft_apply_updates", "cfturbo", {"source_cft": "x"})

    def cancel_handler(_job_id):
        raise JobCancelled("cancelled during handler")

    runtime.cfturbo.execute_update = cancel_handler
    assert run_job(runtime, job.id) == 1
    assert runtime.job_store.require_job(job.id).state == JobState.CANCELLED

    job2 = runtime.job_store.create_job("cft_apply_updates", "cfturbo", {"source_cft": "x"})
    calls = []
    entered = threading.Event()
    release = threading.Event()

    def slow_handler(_job_id):
        calls.append("handler")
        entered.set()
        release.wait(timeout=5)
        return {"ok": True}

    runtime.cfturbo.execute_update = slow_handler
    results = []
    first = threading.Thread(target=lambda: results.append(run_job(runtime, job2.id)))
    first.start()
    assert entered.wait(timeout=5)
    second_result = run_job(runtime, job2.id)
    assert second_result == 0
    release.set()
    first.join(timeout=5)
    assert not first.is_alive()
    assert calls == ["handler"]
    assert results == [0]
    assert runtime.job_store.require_job(job2.id).state == JobState.SUCCEEDED


def test_launcher_start_failure_marks_job_interrupted(tmp_path, monkeypatch):
    apps = tmp_path / "apps"
    apps.mkdir()
    exe = apps / "CFturbo.exe"
    exe.write_bytes(b"MZ")
    runtime = build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state", cfturbo_exe=exe))
    import cfturbo_mcp.integrations.jobs.launcher as launcher_module

    def fail_popen(*args, **kwargs):
        raise OSError("cannot spawn")

    monkeypatch.setattr(launcher_module.subprocess, "Popen", fail_popen)
    with pytest.raises(OSError, match="cannot spawn"):
        runtime.launcher.submit("sim_run", "simerics", {"source_spro": "x"})
    jobs = runtime.job_store.list_jobs()
    assert len(jobs) == 1
    assert jobs[0].state == JobState.INTERRUPTED
    assert jobs[0].error_code == "WORKER_LAUNCH_FAILED"


def test_launcher_uses_the_windowless_interpreter_for_workers(tmp_path, monkeypatch):
    runtime = build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))
    import cfturbo_mcp.integrations.jobs.launcher as launcher_module

    captured = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        return object()

    monkeypatch.setattr(launcher_module, "windowless_python", lambda: "C:/venv/pythonw.exe")
    monkeypatch.setattr(launcher_module.subprocess, "Popen", fake_popen)
    runtime.launcher.submit("sim_run", "simerics", {"source_spro": "x"})
    assert captured["command"][0] == "C:/venv/pythonw.exe"


def test_worker_verifies_attached_artifacts_before_reporting_success(tmp_path):
    apps = tmp_path / "apps"
    apps.mkdir()
    for name in ("SimericsMP+.exe", "x.exe"):
        (apps / name).write_bytes(b"MZ")
    runtime = build_runtime(
        ServerConfig.from_values(
            state_dir=tmp_path / "state",
            simerics_plus_exe=apps / "SimericsMP+.exe",
        )
    )
    job = runtime.job_store.create_job("sim_run", "simerics", {"source_spro": "x"})

    def handler(_job_id):
        source = tmp_path / "out.txt"
        source.write_text("real result", encoding="utf-8")
        ref = runtime.artifact_store.put_file(source, "run.out")
        runtime.job_store.attach_artifact(job.id, ref)
        runtime.artifact_store.full_path(ref).write_text("tampered!!!", encoding="utf-8")
        return {"ok": True}

    runtime.simerics.execute_run = handler
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "ARTIFACT_ERROR"


def test_existing_database_is_migrated_with_lease_columns(tmp_path):
    from cfturbo_mcp.integrations.storage.jobs import _SCHEMA

    legacy = (
        _SCHEMA.replace("    lease_owner TEXT,\n", "")
        .replace("    lease_expires_at TEXT,\n", "")
        .replace("    heartbeat_at TEXT,\n", "")
    )
    db = tmp_path / "mcp.sqlite3"
    connection = sqlite3.connect(db)
    try:
        connection.executescript(legacy)
    finally:
        connection.close()
    store = SqliteJobStore(tmp_path)
    job = store.create_job("sim_run", "simerics")
    assert store.claim(job.id, "migrated-worker", lease_seconds=30) is not None
    assert store.require_job(job.id).lease_owner == "migrated-worker"


def test_retention_cleanup_removes_old_terminal_jobs_work_and_unreferenced_blobs(tmp_path):
    from cfturbo_mcp.composition import cleanup_expired_state

    apps = tmp_path / "apps"
    apps.mkdir()
    exe = apps / "SimericsMP+.exe"
    exe.write_bytes(b"MZ")
    runtime = build_runtime(
        ServerConfig.from_values(
            state_dir=tmp_path / "state",
            simerics_plus_exe=exe,
            retention_days=30,
        )
    )
    job = runtime.job_store.create_job("sim_run", "simerics", {"source_spro": "x"})

    def handler(_job_id):
        source = tmp_path / "result.out"
        source.write_text("old result", encoding="utf-8")
        ref = runtime.artifact_store.put_file(source, "run.out")
        runtime.job_store.attach_artifact(job.id, ref)
        return {"ok": True}

    runtime.simerics.execute_run = handler
    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    ref = runtime.job_store.artifacts(job.id)[0]
    blob = runtime.artifact_store.full_path(ref)
    old = 946684800  # 2000-01-01 UTC
    os.utime(blob, (old, old))
    connection = sqlite3.connect(runtime.config.db_path)
    try:
        connection.execute(
            "UPDATE jobs SET finished_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", done.id),
        )
        connection.commit()
    finally:
        connection.close()
    assert cleanup_expired_state(runtime) == 1
    assert runtime.job_store.get_job(job.id) is None
    assert not (runtime.config.jobs_dir / job.id).exists()
    assert not blob.exists()


def test_terminal_jobs_before_keeps_parents_referenced_by_another_job(tmp_path):
    runtime = build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))
    parent = runtime.job_store.create_job("sim_run", "simerics", {})
    child = runtime.job_store.create_job("sim_continue", "simerics", {}, parent_job_id=parent.id)
    for job in (parent, child):
        runtime.job_store.transition(job.id, JobState.RUNNING, "solving")
        runtime.job_store.transition(job.id, JobState.SUCCEEDED, "verified")
    expired = runtime.job_store.terminal_jobs_before(utc_now() + timedelta(days=1))
    assert {job.id for job in expired} == {child.id}


def test_create_job_removes_file_snapshot_and_never_leaves_a_queued_row_on_file_failure(tmp_path, monkeypatch):
    store = SqliteJobStore(tmp_path / "state")
    original = Path.write_text

    def fail_request(self, *args, **kwargs):
        if self.name == "request.json":
            raise OSError("disk full (simulated)")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_request)
    with pytest.raises(OSError, match="disk full"):
        store.create_job("sim_run", "simerics", {})
    assert store.list_jobs() == []
    assert not list((tmp_path / "state" / "jobs").glob("*"))


def test_legacy_sim_mesh_job_fails_without_running_gui_automation(tmp_path):
    runtime = build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))
    job = runtime.job_store.create_job("sim_mesh", "simerics", {})
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "WORKFLOW_VALIDATION_FAILED"
    assert "no longer executed automatically" in failed.error_message
