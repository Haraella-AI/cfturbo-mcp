"""Storage contracts used by application services."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from cfturbo_mcp.domain.artifacts import ArtifactRef
from cfturbo_mcp.domain.designs import DesignLinkRecord, DesignRecord
from cfturbo_mcp.domain.jobs import JobEvent, JobRecord, JobState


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


class ArtifactStorePort(Protocol):
    def put_file(self, source: Path, role: str) -> ArtifactRef: ...

    def put_bytes(
        self,
        data: bytes,
        role: str,
        *,
        media_type: str | None = None,
        original_name: str | None = None,
    ) -> ArtifactRef: ...

    def full_path(self, ref: ArtifactRef) -> Path: ...

    def verify(self, ref: ArtifactRef) -> bool: ...


class DesignRepository(Protocol):
    """Persistence contract for immutable designs and their explicit links."""

    def new_id(self) -> str: ...

    def insert(self, record: DesignRecord, *, active: bool = True) -> DesignRecord: ...

    def get(self, design_id: str) -> DesignRecord | None: ...

    def require(self, design_id: str) -> DesignRecord: ...

    def children(self, design_id: str) -> list[DesignRecord]: ...

    def ancestors(self, record: DesignRecord) -> list[DesignRecord]: ...

    def get_by_job(self, job_id: str) -> DesignRecord | None: ...

    def insert_link(self, record: DesignLinkRecord, *, active: bool = True) -> DesignLinkRecord: ...

    def links(self, design_id: str) -> list[DesignLinkRecord]: ...


class StorageDiagnosticsPort(Protocol):
    def inspect(self) -> dict[str, Any]: ...
