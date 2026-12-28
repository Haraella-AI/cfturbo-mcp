"""Start one detached Python worker for a queued durable job."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.jobs.models import JobRecord, JobState
from cfturbo_mcp.modules.jobs.service import JobService


def windowless_python(executable: str | os.PathLike[str] | None = None, *, platform: str | None = None) -> str:
    """Prefer the GUI-subsystem sibling of python.exe on Windows.

    A console-subsystem interpreter can make a new console visible when a
    launcher's creation flags are dropped or changed.  pythonw.exe still
    exposes redirected stdin/stdout (MCP and the worker both use pipes/files),
    but Windows never allocates a console window for it.
    """
    raw = Path(sys.executable if executable is None else executable)
    if (platform or os.name) != "nt" or raw.name.lower() != "python.exe":
        return str(raw)
    candidate = raw.with_name("pythonw.exe")
    try:
        if candidate.is_file():
            return str(candidate)
    except OSError:
        pass
    return str(raw)


class JobLauncher:
    def __init__(self, jobs: JobService, config: ServerConfig) -> None:
        self.jobs = jobs
        self.config = config

    def submit(
        self,
        operation: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        *,
        parent_job_id: str | None = None,
    ) -> JobRecord:
        job = self.jobs.submit(operation, resource, payload, parent_job_id=parent_job_id)
        job_dir = self.config.jobs_dir / job.id
        try:
            job_dir.mkdir(parents=True, exist_ok=True)
            log_path = job_dir / "worker.log"
            env = os.environ.copy()
            env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
            command = [
                windowless_python(),
                "-m",
                "cfturbo_mcp",
                "worker",
                job.id,
                "--state-dir",
                str(self.config.state_dir),
                "--log-level",
                self.config.log_level,
            ]
            if self.config.cfturbo_exe:
                command += ["--cfturbo-exe", str(self.config.cfturbo_exe)]
            if self.config.simerics_plus_exe:
                command += ["--simerics-plus-exe", str(self.config.simerics_plus_exe)]
            if self.config.simerics_mp_exe:
                command += ["--simerics-mp-exe", str(self.config.simerics_mp_exe)]
            command += [
                "--retention-days",
                str(self.config.retention_days),
                "--derived-retention-days",
                str(self.config.derived_retention_days),
            ]
            kwargs: dict[str, Any] = {}
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            else:
                kwargs["start_new_session"] = True
            with log_path.open("ab") as log_handle:
                subprocess.Popen(
                    command,
                    cwd=str(self.config.state_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    env=env,
                    **kwargs,
                )
        except Exception as exc:
            # Do not leave an orphan queued row the caller cannot identify
            # after submit raised.
            self.jobs.store.transition(
                job.id,
                JobState.INTERRUPTED,
                "launch_failed",
                "could not launch worker",
                error_code="WORKER_LAUNCH_FAILED",
                error_message=str(exc),
                next_poll_ms=None,
            )
            raise
        return self.jobs.store.require_job(job.id)
