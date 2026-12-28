"""Durable job records and states.  Process exit codes are never success rules."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(UTC)


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


TERMINAL_STATES = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.INTERRUPTED})


class JobRecord(BaseModel):
    """Persisted job state.  ``payload`` is internal and excluded from tool output."""

    model_config = ConfigDict(extra="forbid")

    id: str
    operation: str
    resource: str
    state: JobState = JobState.QUEUED
    stage: str = "submitted"
    parent_job_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    progress: float | None = Field(default=None, ge=0, le=1)
    progress_message: str | None = None
    worker_pid: int | None = None
    worker_process_start_time: float | None = None
    solver_pid: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    cancel_requested: bool = False
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    heartbeat_at: datetime | None = None
    result: dict[str, Any] | None = None
    next_poll_ms: int | None = Field(default=None, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict, exclude=True)

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES


class JobEvent(BaseModel):
    seq: int
    job_id: str
    at: datetime
    state: JobState
    stage: str
    message: str | None = None
    data: dict[str, Any] | None = None
