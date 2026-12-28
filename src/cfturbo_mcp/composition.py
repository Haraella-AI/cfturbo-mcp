"""Composition root: the only place that wires concrete adapters to services."""

from __future__ import annotations

import logging
import shutil
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.cfturbo.codec import CfturboCodec
from cfturbo_mcp.integrations.jobs.launcher import JobLauncher
from cfturbo_mcp.integrations.simerics.platform import SimericsPlatform
from cfturbo_mcp.integrations.storage.artifacts import ArtifactStore
from cfturbo_mcp.integrations.storage.designs import SqliteDesignStore
from cfturbo_mcp.integrations.storage.jobs import SqliteJobStore, SqliteStorageDiagnostics
from cfturbo_mcp.integrations.windows.resource_lock import ExclusiveFileLock
from cfturbo_mcp.integrations.windows.screenshot import (
    capture_window_png,
    list_visible_windows,
)
from cfturbo_mcp.integrations.windows.terminal_broker import TerminalBroker
from cfturbo_mcp.logging import configure_logging
from cfturbo_mcp.modules.cfturbo.service import CfturboDesignService
from cfturbo_mcp.modules.designs.service import DesignService
from cfturbo_mcp.modules.desktop.service import DesktopCaptureService
from cfturbo_mcp.modules.jobs.models import utc_now
from cfturbo_mcp.modules.jobs.service import JobService
from cfturbo_mcp.modules.preflight.service import Check, PreflightReport, PreflightService
from cfturbo_mcp.modules.simerics.cases import SimericsCaseService
from cfturbo_mcp.modules.simerics.experiments import PumpCurveService
from cfturbo_mcp.modules.simerics.npsh import NpshService
from cfturbo_mcp.modules.simerics.results import SimericsResultService
from cfturbo_mcp.modules.simerics.runs import SimericsRunService
from cfturbo_mcp.modules.simerics.service import SimericsService


class _WindowsDesktopCapture:
    def list_visible_windows(self) -> list[dict[str, Any]]:
        return list_visible_windows()

    def capture_window_png(self, hwnd: int) -> dict[str, Any]:
        return capture_window_png(hwnd)


@dataclass(slots=True)
class Runtime:
    config: ServerConfig
    job_store: SqliteJobStore
    design_store: SqliteDesignStore
    artifact_store: ArtifactStore
    jobs: JobService
    preflight: PreflightService
    desktop_capture: DesktopCaptureService
    terminal: TerminalBroker
    launcher: JobLauncher
    designs: DesignService
    cfturbo: CfturboDesignService
    simerics: SimericsService
    experiments: PumpCurveService
    npsh: NpshService


def build_runtime(config: ServerConfig) -> Runtime:
    config.ensure_directories()
    configure_logging(config.log_level, config.logs_dir)
    job_store = SqliteJobStore(config.state_dir)
    design_store = SqliteDesignStore(config.state_dir)
    artifact_store = ArtifactStore(config.state_dir)
    jobs = JobService(job_store)
    desktop_capture = DesktopCaptureService(_WindowsDesktopCapture(), artifact_store)
    terminal = TerminalBroker(config.state_dir, cfturbo_exe=config.cfturbo_exe)
    launcher = JobLauncher(jobs, config)
    simerics_platform = SimericsPlatform(config.simerics_plus_exe)
    codec = CfturboCodec()
    designs = DesignService(design_store, artifact_store, codec, simerics_platform)
    cfturbo = CfturboDesignService(
        config,
        jobs,
        artifact_store,
        terminal,
        launcher,
        codec,
        simerics_platform,
        designs,
    )
    simerics_cases = SimericsCaseService(
        config,
        jobs,
        artifact_store,
        launcher,
        simerics_platform,
        designs,
    )
    simerics_runs = SimericsRunService(
        config,
        jobs,
        artifact_store,
        launcher,
        simerics_platform,
        ExclusiveFileLock,
        designs,
    )
    simerics_results = SimericsResultService(jobs, simerics_platform)
    simerics = SimericsService(simerics_cases, simerics_runs, simerics_results)
    experiments = PumpCurveService(
        config,
        jobs,
        artifact_store,
        launcher,
        simerics,
        simerics_platform,
    )
    npsh = NpshService(
        config,
        jobs,
        artifact_store,
        launcher,
        simerics,
        simerics_platform,
    )
    preflight = PreflightService(config, terminal, SqliteStorageDiagnostics(config.db_path))
    return Runtime(
        config=config,
        job_store=job_store,
        design_store=design_store,
        artifact_store=artifact_store,
        jobs=jobs,
        preflight=preflight,
        desktop_capture=desktop_capture,
        terminal=terminal,
        launcher=launcher,
        designs=designs,
        cfturbo=cfturbo,
        simerics=simerics,
        experiments=experiments,
        npsh=npsh,
    )


def cleanup_expired_state(runtime: Runtime) -> int:
    """Best-effort retention cleanup; 0 keeps all durable history."""
    days = runtime.config.retention_days
    removed_jobs: list[str] = []
    if days > 0:
        cutoff = utc_now() - timedelta(days=days)
        old_jobs = runtime.job_store.terminal_jobs_before(cutoff)
        jobs_root = runtime.config.jobs_dir.resolve()
        for job in old_jobs:
            target = (jobs_root / job.id).resolve()
            try:
                target.relative_to(jobs_root)
            except ValueError:
                continue
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            if not target.exists():
                removed_jobs.append(job.id)
        if removed_jobs:
            runtime.job_store.delete_jobs(removed_jobs)
        runtime.artifact_store.gc_unreferenced(
            runtime.job_store.referenced_artifact_paths() | runtime.design_store.referenced_artifact_paths(),
            cutoff.timestamp(),
        )
    runtime.simerics.prune_expired_derived()
    return len(removed_jobs)


def start_retention_cleanup(runtime: Runtime, *, interval_seconds: float = 3600.0) -> threading.Event:
    """Run retention periodically while the stdio server remains alive."""
    stop = threading.Event()
    if runtime.config.retention_days <= 0 and runtime.config.derived_retention_days <= 0:
        stop.set()
        return stop
    logger = logging.getLogger("cfturbo_mcp.maintenance")

    def run() -> None:
        while not stop.wait(interval_seconds):
            try:
                cleanup_expired_state(runtime)
            except Exception:
                logger.warning("periodic retention cleanup failed", exc_info=True)

    threading.Thread(target=run, name="cfturbo-retention", daemon=True).start()
    return stop


def fallback_preflight_report(config: ServerConfig, bootstrap_error: Exception) -> PreflightReport:
    """Produce a structured blocked report even when storage cannot initialize."""
    report = PreflightService(
        config,
        diagnostics=SqliteStorageDiagnostics(config.db_path),
    ).run()
    report.overall = "blocked"
    report.checks.append(
        Check(
            id="runtime.bootstrap",
            status="error",
            summary="Full runtime bootstrap failed before serving",
            detail=f"{type(bootstrap_error).__name__}: {bootstrap_error}",
        )
    )
    report.notes.append("Preflight ran in diagnostics-only mode because full runtime bootstrap failed.")
    return report
