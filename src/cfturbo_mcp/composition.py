"""Composition root: the only place that wires concrete adapters to services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import shutil

from cfturbo_mcp.adapters.windows.terminal_broker import TerminalBroker
from cfturbo_mcp.adapters.storage.artifacts import ArtifactStore
from cfturbo_mcp.adapters.storage.jobs import SqliteJobStore
from cfturbo_mcp.application.cfturbo_design import CfturboDesignService
from cfturbo_mcp.application.preflight import PreflightService
from cfturbo_mcp.application.simerics import SimericsService
from cfturbo_mcp.application.experiments import PumpCurveService
from cfturbo_mcp.application.npsh import NpshService
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.jobs.launcher import JobLauncher
from cfturbo_mcp.jobs.service import JobService
from cfturbo_mcp.logging import configure_logging
from cfturbo_mcp.domain.jobs import utc_now


@dataclass(slots=True)
class Runtime:
    config: ServerConfig
    job_store: SqliteJobStore
    artifact_store: ArtifactStore
    jobs: JobService
    preflight: PreflightService
    terminal: TerminalBroker
    launcher: JobLauncher
    cfturbo: CfturboDesignService
    simerics: SimericsService
    experiments: PumpCurveService
    npsh: NpshService


def build_runtime(config: ServerConfig) -> Runtime:
    config.ensure_directories()
    configure_logging(config.log_level, config.logs_dir)
    job_store = SqliteJobStore(config.state_dir)
    artifact_store = ArtifactStore(config.state_dir)
    jobs = JobService(job_store)
    terminal = TerminalBroker(config.state_dir, cfturbo_exe=config.cfturbo_exe)
    launcher = JobLauncher(jobs, config)
    cfturbo = CfturboDesignService(config, jobs, artifact_store, terminal, launcher)
    simerics = SimericsService(config, jobs, artifact_store, launcher)
    experiments = PumpCurveService(config, jobs, artifact_store, simerics)
    npsh = NpshService(config, jobs, artifact_store, simerics)
    preflight = PreflightService(config, terminal)
    return Runtime(config=config, job_store=job_store, artifact_store=artifact_store,
                   jobs=jobs, preflight=preflight, terminal=terminal, launcher=launcher, cfturbo=cfturbo,
                   simerics=simerics, experiments=experiments, npsh=npsh)


def cleanup_expired_state(runtime: Runtime) -> int:
    """Best-effort retention cleanup; 0 keeps all durable history."""
    days = runtime.config.retention_days
    if days <= 0:
        return 0
    cutoff = utc_now() - timedelta(days=days)
    old_jobs = runtime.job_store.terminal_jobs_before(cutoff)
    jobs_root = runtime.config.jobs_dir.resolve()
    removed_jobs: list[str] = []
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
        runtime.job_store.referenced_artifact_paths(), cutoff.timestamp(),
    )
    runtime.simerics._prune_expired_derived()
    return len(removed_jobs)
