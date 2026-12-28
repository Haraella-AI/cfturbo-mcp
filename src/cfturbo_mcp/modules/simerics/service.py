"""Stable facade over focused Simerics case, run and result services."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.jobs.models import JobRecord
from cfturbo_mcp.modules.simerics.cases import SimericsCaseService
from cfturbo_mcp.modules.simerics.ports import ResourceLockPort
from cfturbo_mcp.modules.simerics.results import SimericsResultService
from cfturbo_mcp.modules.simerics.runs import SimericsRunService


class SimericsService:
    """Compatibility facade; each method delegates to one cohesive service."""

    def __init__(self, cases: SimericsCaseService, runs: SimericsRunService, results: SimericsResultService) -> None:
        self.cases = cases
        self.runs = runs
        self.results = results
        self.config: ServerConfig = runs.config
        self.jobs = runs.jobs
        self.artifacts = runs.artifacts
        self.launcher = runs.launcher
        self.platform = runs.platform
        self.lock_factory: Callable[[Path], ResourceLockPort] = runs.lock_factory
        self.designs = runs.designs
        self._sync()

    def _sync(self) -> None:
        for service in (self.cases, self.runs, self.results):
            service.platform = self.platform
        for service in (self.cases, self.runs):
            service.config = self.config
            service.jobs = self.jobs
            service.artifacts = self.artifacts
            service.launcher = self.launcher
            service.designs = self.designs

    def resource_guard(self, job_id: str) -> AbstractContextManager[None]:
        return self.runs.resource_guard(job_id)

    def inspect_case(self, source_spro: str) -> dict[str, Any]:
        return self.cases.inspect_case(source_spro)

    def adopt_gui_mesh(self, saved_spro: str, *, reference_spro: str | None = None) -> dict[str, Any]:
        return self.cases.adopt_gui_mesh(saved_spro, reference_spro=reference_spro)

    def set_operating_point(
        self,
        source_spro: str,
        *,
        flow_rate_m3s: float | None = None,
        flow_rate_m3h: float | None = None,
        inlet_total_pressure_pa: float | None = None,
        rotational_speed_rpm: float | None = None,
    ) -> dict[str, Any]:
        return self.cases.set_operating_point(
            source_spro,
            flow_rate_m3s=flow_rate_m3s,
            flow_rate_m3h=flow_rate_m3h,
            inlet_total_pressure_pa=inlet_total_pressure_pa,
            rotational_speed_rpm=rotational_speed_rpm,
        )

    def prepare_case(self, source_spro: str) -> dict[str, Any]:
        return self.cases.prepare_case(source_spro)

    def set_solver(
        self,
        source_spro: str,
        *,
        flow_relaxation_velocity: float | None = None,
        flow_relaxation_pressure: float | None = None,
        flow_numeric_velocity: str | None = None,
        flow_numeric_pressure: str | None = None,
        cavitation_model: str | None = None,
    ) -> dict[str, Any]:
        return self.cases.set_solver(
            source_spro,
            flow_relaxation_velocity=flow_relaxation_velocity,
            flow_relaxation_pressure=flow_relaxation_pressure,
            flow_numeric_velocity=flow_numeric_velocity,
            flow_numeric_pressure=flow_numeric_pressure,
            cavitation_model=cavitation_model,
        )

    def prune_expired_derived(self) -> None:
        self.cases.prune_expired_derived()

    def derive_operating_point(
        self,
        source: Path,
        target_dir: Path,
        *,
        job_id: str | None = None,
        flow_rate_m3s: float | None = None,
        flow_rate_m3h: float | None = None,
        inlet_total_pressure_pa: float | None = None,
        rotational_speed_rpm: float | None = None,
    ) -> dict[str, Any]:
        return self.cases.derive_operating_point(
            source,
            target_dir,
            job_id=job_id,
            flow_rate_m3s=flow_rate_m3s,
            flow_rate_m3h=flow_rate_m3h,
            inlet_total_pressure_pa=inlet_total_pressure_pa,
            rotational_speed_rpm=rotational_speed_rpm,
        )

    def submit_run(
        self,
        source_spro: str,
        *,
        iterations: int = 500,
        timeout_s: int = 1200,
        save_result_interval: int | None = None,
    ) -> JobRecord:
        return self.runs.submit_run(
            source_spro,
            iterations=iterations,
            timeout_s=timeout_s,
            save_result_interval=save_result_interval,
        )

    def submit_continue(
        self,
        parent_job_id: str,
        *,
        total_iterations: int,
        timeout_s: int = 1200,
        save_result_interval: int | None = None,
    ) -> JobRecord:
        return self.runs.submit_continue(
            parent_job_id,
            total_iterations=total_iterations,
            timeout_s=timeout_s,
            save_result_interval=save_result_interval,
        )

    def execute_run(self, job_id: str) -> dict[str, Any]:
        return self.runs.execute_run(job_id)

    def execute_continue(self, job_id: str) -> dict[str, Any]:
        return self.runs.execute_continue(job_id)

    def analyze_run(self, job_id: str, **kwargs: Any) -> dict[str, Any]:
        return self.results.analyze_run(job_id, **kwargs)

    def get_results(self, job_id: str, **kwargs: Any) -> dict[str, Any]:
        return self.results.get_results(job_id, **kwargs)

    def inspect_results(self, result_path: str, **kwargs: Any) -> dict[str, Any]:
        return self.results.inspect_results(result_path, **kwargs)
