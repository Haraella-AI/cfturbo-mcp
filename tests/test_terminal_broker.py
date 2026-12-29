from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from cfturbo_mcp.integrations.windows.terminal_broker import (
    TerminalBroker,
    read_json,
    utc_iso,
    write_json_atomic,
)
from cfturbo_mcp.shared.errors import JobCancelled, TerminalRequestError, TerminalUnavailableError


def _wait_for_response(path: Path, timeout_s: float = 5.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        response = read_json(path)
        if isinstance(response, dict):
            return response
        time.sleep(0.02)
    raise AssertionError(f"worker did not write response: {path}")


def _queue_worker_request(
    state_dir: Path,
    request_id: str,
    work: Path,
    *,
    drain_grace_s: float,
) -> None:
    write_json_atomic(
        state_dir / "runtime" / "terminal" / "requests" / f"{request_id}.json",
        {
            "schema_version": 1,
            "request_id": request_id,
            "kind": "cfturbo.batch_update",
            "created_at": utc_iso(),
            "payload": {
                "working_dir": str(work),
                "batch_file": "update.cft-batch",
                "log_file": "cf-turbo.log",
                "timeout_s": 5.0,
                "cancel_file": f"{request_id}.cancel",
                "drain_grace_s": drain_grace_s,
            },
        },
    )


def test_missing_and_stale_worker_are_not_ready(tmp_path):
    broker = TerminalBroker(tmp_path, terminal_script=tmp_path / "missing.ps1")
    assert broker.health().status == "missing"
    write_json_atomic(broker.worker_file, {"state": "idle", "pid": 1, "worker_id": "old", "updated_at": utc_iso()})
    assert broker.health().status == "ready"
    time.sleep(0.01)
    write_json_atomic(
        broker.worker_file, {"state": "idle", "pid": 1, "worker_id": "old", "updated_at": "2000-01-01T00:00:00+00:00"}
    )
    assert broker.health().status == "stale"
    with pytest.raises(TerminalUnavailableError):
        broker.execute("cfturbo.batch_update", {}, timeout_s=1)


def test_spool_request_receives_typed_receipt(tmp_path):
    broker = TerminalBroker(tmp_path)
    write_json_atomic(broker.worker_file, {"state": "idle", "pid": 42, "worker_id": "fake", "updated_at": utc_iso()})
    seen = []
    stop = threading.Event()

    def fake_worker():
        while not stop.is_set():
            requests = sorted(broker.requests_dir.glob("req_*.json"))
            if requests:
                req = read_json(requests[0])
                seen.append(req)
                write_json_atomic(
                    broker.responses_dir / f"{req['request_id']}.json",
                    {
                        "schema_version": 1,
                        "request_id": req["request_id"],
                        "kind": req["kind"],
                        "status": "process_returned",
                        "returncode": -1073741510,
                        "duration_ms": 2500,
                    },
                )
                requests[0].unlink()
                return
            time.sleep(0.01)

    thread = threading.Thread(target=fake_worker, daemon=True)
    thread.start()
    try:
        receipt = broker.execute("cfturbo.batch_update", {"working_dir": "x"}, timeout_s=5)
    finally:
        stop.set()
        thread.join(timeout=2)
    assert receipt["status"] == "process_returned"
    assert receipt["returncode"] == -1073741510
    assert len(seen) == 1 and seen[0]["payload"]["timeout_s"] == 5.0
    with pytest.raises(TerminalRequestError):
        broker.execute("not.allowed", {}, timeout_s=1)


def test_on_demand_mode_exposes_manual_one_shot_command_without_worker(tmp_path):
    exe = tmp_path / "CFturbo.exe"
    exe.write_text("MZ", encoding="ascii")
    script = tmp_path / "terminal_worker.ps1"
    script.write_text("# fixture", encoding="utf-8")
    broker = TerminalBroker(tmp_path, terminal_script=script, cfturbo_exe=exe)
    health = broker.health()
    assert health.status == "on_demand"
    assert broker.worker_file.exists() is False
    command = health.manual_command
    assert command is not None
    assert command.startswith("pwsh -NoProfile -File ")
    assert str(script) in command and str(exe) in command and str(tmp_path) in command
    assert "-Once" in command and "-ExitHost" in command
    persistent = health.persistent_command
    assert persistent is not None
    assert persistent.startswith("pwsh -NoProfile -File ")
    assert str(script) in persistent and str(exe) in persistent and str(tmp_path) in persistent
    assert "-Once" not in persistent and "-ExitHost" not in persistent
    worker_source = (Path(__file__).resolve().parents[1] / "scripts" / "terminal_worker.ps1").read_text(
        encoding="utf-8"
    )
    assert "#requires -Version 7.2" in worker_source


@pytest.mark.skipif(sys.platform != "win32" or shutil.which("pwsh") is None, reason="requires Windows PowerShell 7")
def test_one_shot_worker_drains_into_queued_candidate_request(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "terminal_worker.ps1"
    state_dir = tmp_path / "state"
    work = state_dir / "jobs" / "job_1" / "work"
    work.mkdir(parents=True)
    (work / "update.cft-batch").write_text("<CFturboFile/>", encoding="utf-8")
    responses = state_dir / "runtime" / "terminal" / "responses"
    first_id = "req_1_aa"
    second_id = "req_2_bb"
    _queue_worker_request(state_dir, first_id, work, drain_grace_s=5.0)

    process = subprocess.Popen(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-StateDir",
            str(state_dir),
            "-CFTurboExe",
            sys.executable,
            "-Once",
            "-PollMilliseconds",
            "20",
            "-WaitForRequestSeconds",
            "5",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        first = _wait_for_response(responses / f"{first_id}.json")
        assert first["status"] == "process_returned"
        _queue_worker_request(state_dir, second_id, work, drain_grace_s=0.0)
        second = _wait_for_response(responses / f"{second_id}.json")
        assert second["status"] == "process_returned"
        assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_claimed_request_cancellation_waits_for_cancelled_receipt(tmp_path):
    broker = TerminalBroker(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    processing = broker.root / "processing"
    processing.mkdir()
    write_json_atomic(
        broker.worker_file,
        {
            "state": "idle",
            "pid": 42,
            "worker_id": "fake",
            "updated_at": utc_iso(),
        },
    )
    claimed = threading.Event()

    def fake_worker():
        deadline = time.time() + 5
        while time.time() < deadline:
            requests = list(broker.requests_dir.glob("req_*.json"))
            if requests:
                claim = processing / requests[0].name
                requests[0].rename(claim)
                req = read_json(claim)
                claimed.set()
                cancel_file = work / req["payload"]["cancel_file"]
                until = time.time() + 5
                while time.time() < until and not cancel_file.exists():
                    time.sleep(0.01)
                write_json_atomic(
                    broker.responses_dir / f"{req['request_id']}.json",
                    {
                        "schema_version": 1,
                        "request_id": req["request_id"],
                        "kind": req["kind"],
                        "status": "cancelled",
                        "error": "cancelled fake process",
                    },
                )
                claim.unlink(missing_ok=True)
                return
            time.sleep(0.01)

    thread = threading.Thread(target=fake_worker, daemon=True)
    thread.start()
    try:
        with pytest.raises(JobCancelled, match="cancelled"):
            broker.execute(
                "cfturbo.batch_update",
                {"working_dir": str(work)},
                timeout_s=10,
                should_cancel=claimed.is_set,
            )
    finally:
        thread.join(timeout=2)
    assert claimed.is_set()
    assert list(broker.requests_dir.glob("req_*.json")) == []


def test_unexpected_wait_error_cancels_and_removes_pending_request(tmp_path):
    broker = TerminalBroker(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    write_json_atomic(
        broker.worker_file,
        {"state": "idle", "pid": 42, "worker_id": "fake", "updated_at": utc_iso()},
    )

    calls = [0]

    def broken_cancel_probe():
        calls[0] += 1
        if calls[0] >= 2:
            raise RuntimeError("database temporarily unavailable")
        return False

    with pytest.raises(RuntimeError, match="database temporarily"):
        broker.execute(
            "cfturbo.batch_update",
            {"working_dir": str(work)},
            timeout_s=5,
            should_cancel=broken_cancel_probe,
        )
    assert list(broker.requests_dir.glob("req_*.json")) == []
    assert list(work.glob("req_*.cancel"))
