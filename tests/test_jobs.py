import hashlib

import pytest

from cfturbo_mcp.adapters.storage.artifacts import ArtifactStore
from cfturbo_mcp.adapters.storage.jobs import SqliteJobStore
from cfturbo_mcp.domain.errors import InvalidJobTransition, JobNotFoundError
from cfturbo_mcp.domain.jobs import TERMINAL_STATES, JobState
from cfturbo_mcp.jobs.service import JobService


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
    done = store.transition(job.id, JobState.SUCCEEDED, "verified", "result verified",
                            result={"H_m": 162.775})
    assert done.finished_at is not None and done.result == {"H_m": 162.775}
    assert service.get_view(job.id)["terminal"] is True
    with pytest.raises(InvalidJobTransition):
        store.transition(job.id, JobState.RUNNING, "again")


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
