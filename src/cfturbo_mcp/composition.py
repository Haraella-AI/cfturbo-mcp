"""Composition root: the only place that wires concrete adapters to services."""

from __future__ import annotations

from dataclasses import dataclass

from cfturbo_mcp.adapters.windows.terminal_broker import TerminalBroker
from cfturbo_mcp.adapters.storage.artifacts import ArtifactStore
from cfturbo_mcp.adapters.storage.jobs import SqliteJobStore
from cfturbo_mcp.application.cfturbo_design import CfturboDesignService
from cfturbo_mcp.application.preflight import PreflightService
from cfturbo_mcp.application.simerics import SimericsService
from cfturbo_mcp.application.experiments import PumpCurveService
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.jobs.launcher import JobLauncher
from cfturbo_mcp.jobs.service import JobService
from cfturbo_mcp.logging import configure_logging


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
    preflight = PreflightService(config, terminal)
    return Runtime(config=config, job_store=job_store, artifact_store=artifact_store,
                   jobs=jobs, preflight=preflight, terminal=terminal, launcher=launcher, cfturbo=cfturbo,
                   simerics=simerics, experiments=experiments)
