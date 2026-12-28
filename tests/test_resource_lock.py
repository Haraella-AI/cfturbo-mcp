from __future__ import annotations

import os
import subprocess
import sys

import pytest

from cfturbo_mcp.integrations.storage.artifacts import ArtifactStore
from cfturbo_mcp.integrations.windows.processes import KillOnCloseJob
from cfturbo_mcp.integrations.windows.resource_lock import ExclusiveFileLock, LockTimeoutError
from cfturbo_mcp.integrations.windows.terminal_broker import TerminalBroker
from cfturbo_mcp.shared.errors import JobCancelled


def test_exclusive_file_lock_blocks_waiter_until_owner_releases(tmp_path):
    path = tmp_path / "runtime" / "locks" / "simerics.lock"
    first = ExclusiveFileLock(path, poll_interval_s=0.02)
    second = ExclusiveFileLock(path, poll_interval_s=0.02)
    first.acquire()
    try:
        with pytest.raises(LockTimeoutError):
            second.acquire(wait_timeout_s=0.12)
    finally:
        first.release()
    second.acquire(wait_timeout_s=1.0)
    second.release()


def test_resource_waiter_can_be_cancelled(tmp_path):
    path = tmp_path / "resource.lock"
    owner = ExclusiveFileLock(path, poll_interval_s=0.02)
    owner.acquire()
    try:
        with pytest.raises(JobCancelled):
            ExclusiveFileLock(path, poll_interval_s=0.02).acquire(
                should_cancel=lambda: True,
            )
    finally:
        owner.release()


def test_terminal_cancel_before_worker_removes_request_and_raises_job_cancelled(tmp_path):
    broker = TerminalBroker(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(JobCancelled):
        broker.execute(
            "cfturbo.batch_update",
            {"working_dir": str(work)},
            timeout_s=10,
            should_cancel=lambda: True,
        )
    assert list(broker.requests_dir.glob("req_*.json")) == []


def test_artifact_store_repairs_corrupt_existing_blob(tmp_path):
    art = ArtifactStore(tmp_path)
    first = art.put_bytes(b"expected bytes", "one")
    path = art.full_path(first)
    path.write_bytes(b"tampered data!")
    assert art.verify(first) is False
    other = tmp_path / "other.txt"
    other.write_bytes(b"different")
    second = art.put_file(other, "two")
    assert second.sha256 != first.sha256
    assert art.verify(second) is True
    replaced = art.put_bytes(b"expected bytes", "three")
    assert art.verify(replaced) is True
    assert path.read_bytes() == b"expected bytes"


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object semantics")
def test_kill_on_close_job_terminates_child_when_worker_handle_closes():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    job = KillOnCloseJob()
    try:
        assert job.assign(child) is True
    finally:
        job.close()
    try:
        assert child.wait(timeout=5) is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
