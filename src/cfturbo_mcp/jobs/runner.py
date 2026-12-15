"""Detached worker entry. Dispatches only explicitly registered operations."""

from __future__ import annotations

import logging
import traceback

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError
from cfturbo_mcp.domain.jobs import JobState

logger = logging.getLogger("cfturbo_mcp.worker")


def run_job(runtime: Runtime, job_id: str) -> int:
    store = runtime.job_store
    job = store.require_job(job_id)
    if job.terminal:
        return 0
    handlers = {
        "cft_apply_updates": runtime.cfturbo.execute_update,
        "cft_export_simerics": runtime.cfturbo.execute_export,
        "sim_mesh": runtime.simerics.execute_mesh,
        "sim_run": runtime.simerics.execute_run,
        "pump_curve_run": runtime.experiments.execute_curve,
    }
    handler = handlers.get(job.operation)
    try:
        store.transition(job_id, JobState.RUNNING, "starting", "Detached worker started")
        if handler is None:
            raise CftError(f"unsupported job operation: {job.operation}")
        summary = handler(job_id)
        store.transition(
            job_id, JobState.SUCCEEDED, "verified", "Artifacts verified",
            result=summary, progress=1.0, progress_message="done", next_poll_ms=None,
        )
        logger.info("job %s succeeded", job_id)
        return 0
    except CftError as exc:
        logger.warning("job %s failed (%s): %s", job_id, exc.code, exc.message)
        store.transition(job_id, JobState.FAILED, "failed", exc.message, error_code=exc.code,
                         error_message=exc.message, progress_message=exc.message,
                         next_poll_ms=None)
        return 1
    except Exception as exc:  # unexpected worker defect: preserve traceback, never fake success
        logger.error("job %s crashed:\n%s", job_id, traceback.format_exc())
        store.transition(job_id, JobState.FAILED, "failed", f"Unhandled worker error: {exc}",
                         error_code="WORKER_INTERNAL_ERROR", error_message=str(exc),
                         progress_message=str(exc), next_poll_ms=None)
        return 1
