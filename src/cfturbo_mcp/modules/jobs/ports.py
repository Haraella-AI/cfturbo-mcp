"""Application-facing job contracts and the job persistence port."""

from __future__ import annotations

from typing import Any, Protocol

from cfturbo_mcp.modules.jobs.models import JobEvent, JobRecord, JobState
from cfturbo_mcp.shared.artifacts import ArtifactRef


class JobSubmitterPort(Protocol):
    def submit(
        self,
        operation: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        *,
        parent_job_id: str | None = None,
    ) -> JobRecord: ...


class JobRuntimePort(JobSubmitterPort, Protocol):
    """Application-facing job operations; storage details stay behind JobService."""

    def require_job(self, job_id: str) -> JobRecord: ...

    def update_job(self, job_id: str, **fields: Any) -> JobRecord: ...

    def attach_artifact(self, job_id: str, ref: ArtifactRef) -> None: ...

    def recover_stale_jobs(self, *, job_id: str | None = None) -> list[str]: ...

    def cancellation_requested(self, job_id: str) -> bool: ...


class JobStore(Protocol):
    def create_job(
        self,
        operation: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        *,
        parent_job_id: str | None = None,
    ) -> JobRecord: ...

    def get_job(self, job_id: str) -> JobRecord | None: ...

    def require_job(self, job_id: str) -> JobRecord: ...

    def list_jobs(self, limit: int = 20, state: JobState | None = None) -> list[JobRecord]: ...

    def events(self, job_id: str, limit: int = 50) -> list[JobEvent]: ...

    def transition(
        self,
        job_id: str,
        state: JobState,
        stage: str,
        message: str | None = None,
        **fields: Any,
    ) -> JobRecord: ...

    def update_job(self, job_id: str, **fields: Any) -> JobRecord: ...

    def cancel(self, job_id: str) -> JobRecord: ...

    def claim(
        self,
        job_id: str,
        owner: str,
        *,
        lease_seconds: float = 30.0,
        worker_pid: int | None = None,
        worker_process_start_time: float | None = None,
    ) -> JobRecord | None: ...

    def renew_lease(self, job_id: str, owner: str, *, lease_seconds: float = 30.0) -> bool: ...

    def recover_stale_jobs(self, *, job_id: str | None = None, max_queued_age_seconds: float = 300.0) -> list[str]: ...

    def attach_artifact(self, job_id: str, ref: ArtifactRef) -> None: ...

    def artifacts(self, job_id: str) -> list[ArtifactRef]: ...

    def ping(self) -> bool: ...

    def count_jobs(self) -> int: ...
