"""Application-facing job submission contract."""

from __future__ import annotations

from typing import Any, Protocol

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
