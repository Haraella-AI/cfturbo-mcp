"""Detached worker entry. Dispatches only explicitly registered operations."""

from __future__ import annotations

import logging
import os
import secrets
import threading
import traceback
from typing import Protocol

from cfturbo_mcp.adapters.storage.designs import SqliteDesignStore
from cfturbo_mcp.adapters.windows.processes import process_start_time
from cfturbo_mcp.application.cfturbo_design import CfturboDesignService
from cfturbo_mcp.application.experiments import PumpCurveService
from cfturbo_mcp.application.npsh import NpshService
from cfturbo_mcp.application.simerics import SimericsService
from cfturbo_mcp.domain.errors import ArtifactError, CftError, InvalidJobTransition, JobCancelled
from cfturbo_mcp.domain.jobs import JobState
from cfturbo_mcp.jobs.service import JobService
from cfturbo_mcp.ports.storage import ArtifactStorePort, JobStore

logger = logging.getLogger("cfturbo_mcp.worker")
LEASE_SECONDS = 30.0


class WorkerRuntime(Protocol):
    @property
    def job_store(self) -> JobStore: ...

    @property
    def design_store(self) -> SqliteDesignStore: ...

    @property
    def artifact_store(self) -> ArtifactStorePort: ...

    @property
    def jobs(self) -> JobService: ...

    @property
    def cfturbo(self) -> CfturboDesignService: ...

    @property
    def simerics(self) -> SimericsService: ...

    @property
    def experiments(self) -> PumpCurveService: ...

    @property
    def npsh(self) -> NpshService: ...


def _mark_terminal(store, job_id: str, state: JobState, stage: str, message: str, **fields) -> bool:
    try:
        store.transition(
            job_id,
            state,
            stage,
            message,
            next_poll_ms=None,
            **fields,
        )
        return True
    except InvalidJobTransition:
        # The lease reaper may already have marked this job interrupted.  An
        # expired worker must never overwrite that terminal decision.
        logger.warning("job %s was already terminal; refusing late %s transition", job_id, state.value)
        return False


def _rollback_provisional_design(runtime: WorkerRuntime, job_id: str) -> None:
    """A design child is valid only if its creating job reaches succeeded."""
    try:
        removed = runtime.design_store.delete_by_job(job_id)
        if removed:
            logger.info("removed %d provisional design record(s) for failed job %s", removed, job_id)
    except Exception:
        logger.warning("could not roll back provisional design for job %s", job_id, exc_info=True)


def run_job(runtime: WorkerRuntime, job_id: str) -> int:
    store = runtime.job_store
    job = store.require_job(job_id)
    if job.terminal:
        return 0
    owner = f"{os.getpid()}:{secrets.token_hex(4)}"
    claimed = store.claim(
        job_id,
        owner,
        lease_seconds=LEASE_SECONDS,
        worker_pid=os.getpid(),
        worker_process_start_time=process_start_time(os.getpid()),
    )
    if claimed is None:
        # Another worker won the atomic queued -> running claim (or the job
        # was cancelled before we got it).  Never execute the handler twice.
        logger.info("job %s was not claimable (already running, terminal or cancelled)", job_id)
        return 0

    stop_heartbeat = threading.Event()

    def heartbeat() -> None:
        while not stop_heartbeat.wait(LEASE_SECONDS / 3.0):
            try:
                if not store.renew_lease(job_id, owner, lease_seconds=LEASE_SECONDS):
                    return
            except Exception:
                logger.warning("job %s lease heartbeat failed", job_id, exc_info=True)
                # A transient SQLite failure must not permanently disable the
                # heartbeat; the next tick retries well before lease expiry.
                continue

    heartbeat_thread = threading.Thread(
        target=heartbeat,
        name=f"job-lease-{job_id}",
        daemon=True,
    )
    heartbeat_thread.start()

    handlers = {
        "cft_apply_updates": runtime.cfturbo.execute_update,
        "cft_export_simerics": runtime.cfturbo.execute_export,
        "sim_mesh": runtime.simerics.execute_mesh,
        "sim_run": runtime.simerics.execute_run,
        "sim_continue": runtime.simerics.execute_continue,
        "pump_curve_run": runtime.experiments.execute_curve,
        "pump_npsh_run": runtime.npsh.execute_npsh,
    }
    handler = handlers.get(job.operation)
    try:
        if runtime.jobs.cancellation_requested(job_id):
            raise JobCancelled("job cancelled before handler execution")
        if handler is None:
            raise CftError(f"unsupported job operation: {job.operation}")
        summary = handler(job_id)
        invalid = [ref.role for ref in store.artifacts(job_id) if not runtime.artifact_store.verify(ref)]
        if invalid:
            raise ArtifactError("attached artifact verification failed: " + ", ".join(invalid))
        if runtime.jobs.cancellation_requested(job_id):
            raise JobCancelled("job cancellation was requested before completion was committed")
        store.transition(
            job_id,
            JobState.SUCCEEDED,
            "verified",
            "Artifacts verified",
            result=summary,
            progress=1.0,
            progress_message="done",
            next_poll_ms=None,
        )
        logger.info("job %s succeeded", job_id)
        return 0
    except JobCancelled as exc:
        _rollback_provisional_design(runtime, job_id)
        logger.info("job %s cancelled: %s", job_id, exc.message)
        _mark_terminal(
            store,
            job_id,
            JobState.CANCELLED,
            "cancelled",
            exc.message,
            error_code=exc.code,
            error_message=exc.message,
            progress_message=exc.message,
        )
        return 1
    except CftError as exc:
        _rollback_provisional_design(runtime, job_id)
        logger.warning("job %s failed (%s): %s", job_id, exc.code, exc.message)
        _mark_terminal(
            store,
            job_id,
            JobState.FAILED,
            "failed",
            exc.message,
            error_code=exc.code,
            error_message=exc.message,
            progress_message=exc.message,
        )
        return 1
    except Exception as exc:  # unexpected worker defect: preserve traceback, never fake success
        _rollback_provisional_design(runtime, job_id)
        logger.error("job %s crashed:\n%s", job_id, traceback.format_exc())
        _mark_terminal(
            store,
            job_id,
            JobState.FAILED,
            "failed",
            f"Unhandled worker error: {exc}",
            error_code="WORKER_INTERNAL_ERROR",
            error_message=str(exc),
            progress_message=str(exc),
        )
        return 1
    finally:
        stop_heartbeat.set()
        heartbeat_thread.join(timeout=1.0)
