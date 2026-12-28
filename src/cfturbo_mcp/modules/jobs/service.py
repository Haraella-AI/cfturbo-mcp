"""Application service over the job repository."""

from __future__ import annotations

from typing import Any

from cfturbo_mcp.modules.jobs.models import JobRecord
from cfturbo_mcp.modules.jobs.ports import JobStore
from cfturbo_mcp.shared.artifacts import ArtifactRef


class JobService:
    def __init__(self, store: JobStore) -> None:
        self.store = store

    def submit(
        self,
        operation: str,
        resource: str,
        payload: dict[str, Any] | None = None,
        *,
        parent_job_id: str | None = None,
    ) -> JobRecord:
        """Persist a queued job; callers launch a worker separately."""
        return self.store.create_job(operation, resource, payload, parent_job_id=parent_job_id)

    def require_job(self, job_id: str) -> JobRecord:
        return self.store.require_job(job_id)

    def update_job(self, job_id: str, **fields: Any) -> JobRecord:
        return self.store.update_job(job_id, **fields)

    def attach_artifact(self, job_id: str, ref: ArtifactRef) -> None:
        self.store.attach_artifact(job_id, ref)

    def recover_stale_jobs(self, *, job_id: str | None = None) -> list[str]:
        return self.store.recover_stale_jobs(job_id=job_id)

    def get_view(self, job_id: str, *, include_events: bool = True) -> dict[str, Any]:
        self.store.recover_stale_jobs(job_id=job_id)
        job = self.store.require_job(job_id)
        view = job.model_dump(mode="json", exclude={"payload"})
        view["terminal"] = job.terminal
        view["artifacts"] = [item.model_dump(mode="json") for item in self.store.artifacts(job_id)]
        if include_events:
            view["events"] = [item.model_dump(mode="json") for item in self.store.events(job_id, 20)]
        if job.terminal:
            view["next_poll_ms"] = None
        elif job.next_poll_ms is None:
            view["next_poll_ms"] = 1000 if job.state.value == "queued" else 2000
        return view

    def cancel_view(self, job_id: str) -> dict[str, Any]:
        self.store.recover_stale_jobs(job_id=job_id)
        before = self.store.require_job(job_id)
        after = self.store.cancel(job_id)
        if before.terminal:
            message = f"Job is already terminal ({after.state.value}); nothing to cancel."
        elif after.state.value == "cancelled":
            message = "Job cancelled before it started."
        else:
            message = "Cancellation requested; the running worker will stop the job at its next control check."
        view = self.get_view(job_id)
        view["cancel_outcome"] = message
        return view

    def cancellation_requested(self, job_id: str) -> bool:
        job = self.store.require_job(job_id)
        # Only an explicit user/service cancellation may terminate a child
        # process. A lease-recovery INTERRUPTED state must not make a still
        # running worker kill its own solver behind the user's back.
        return job.cancel_requested
