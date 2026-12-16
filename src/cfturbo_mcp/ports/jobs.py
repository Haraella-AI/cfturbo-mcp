"""Application-facing job submission contract."""

from __future__ import annotations

from typing import Any, Protocol

from cfturbo_mcp.domain.artifacts import ArtifactRef
from cfturbo_mcp.domain.jobs import JobRecord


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
