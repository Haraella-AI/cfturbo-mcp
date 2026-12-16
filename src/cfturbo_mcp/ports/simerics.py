"""Segregated Simerics contracts used by application services."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol

from cfturbo_mcp.domain.simerics import RunAssessment, SproInfo


class FileHashingPort(Protocol):
    def sha256_file(self, path: Path) -> str: ...


class SproInspectionPort(FileHashingPort, Protocol):
    def inspect_spro(self, path: Path) -> SproInfo: ...

    def validate_sdsp(self, path: Path) -> None: ...

    def contained_path(self, base: Path, name: str) -> Path: ...

    def sole_sgrd_include(self, info: Mapping[str, Any]) -> dict[str, Any]: ...

    def geometry_digest(self, files: list[Path]) -> str: ...


class CfturboExportPlatformPort(FileHashingPort, Protocol):
    def validate_sdsp(self, path: Path) -> None: ...

    def inspect_spro(self, path: Path) -> SproInfo: ...

    def geometry_digest(self, files: list[Path]) -> str: ...

    def write_spro_provenance(self, spro_path: Path, provenance: dict[str, Any]) -> dict[str, Any]: ...

    def spro_provenance_path(self, spro_path: Path) -> Path: ...


class MeshBindingPort(Protocol):
    def copy_mesh_case(self, source_spro: Path, info: Mapping[str, Any], target_dir: Path) -> Path: ...

    def copy_pinned_files(self, source_dir: Path, target_dir: Path, pins: dict[str, str]) -> None: ...

    def verify_mesh_binding(
        self,
        spro_path: Path,
        info: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    def refresh_mesh_manifest_spro_hash(self, spro_path: Path) -> dict[str, Any] | None: ...

    def write_mesh_manifest(
        self,
        spro_path: Path,
        *,
        export_spro_sha256: str,
        geometry_sha256: str | None,
        stl_count: int,
        design_id: str | None = None,
        export_job_id: str | None = None,
    ) -> dict[str, Any]: ...

    def write_spro_provenance(self, spro_path: Path, provenance: dict[str, Any]) -> dict[str, Any]: ...

    def read_spro_provenance(self, spro_path: Path) -> dict[str, Any] | None: ...

    def spro_provenance_path(self, spro_path: Path) -> Path: ...

    def write_mesh_source_baseline(self, spro_path: Path, info: Mapping[str, Any] | None = None) -> dict[str, Any]: ...

    def resolve_mesh_source_provenance(
        self,
        saved_spro: Path,
        saved_info: Mapping[str, Any],
        reference_spro: Path | None = None,
    ) -> dict[str, Any]: ...

    def pin_input_files(
        self,
        spro_path: Path,
        info: Mapping[str, Any] | None = None,
    ) -> dict[str, str]: ...

    def verify_pinned_files(self, base_dir: Path, pins: dict[str, str]) -> None: ...


class CaseTransformPort(Protocol):
    def apply_expression_updates(self, text: str, updates: dict[str, float]) -> tuple[str, int]: ...

    def normalize_operating_point(
        self,
        values: dict[str, float | None],
    ) -> tuple[dict[str, float], dict[str, float]]: ...

    def apply_solver_updates(
        self,
        text: str,
        updates: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]: ...


class SolverExecutionPort(Protocol):
    def run_solver(
        self,
        spro_path: Path,
        *,
        iterations: int,
        timeout_s: float,
        stdout_path: Path,
        stderr_path: Path,
        save_result_interval: int | None = None,
        on_tick: Callable[..., Any] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_start: Callable[..., Any] | None = None,
        restart_from: Path | None = None,
    ) -> dict[str, Any]: ...


class ResultAnalysisPort(Protocol):
    def analyze_history_chain(
        self,
        stage_results: list[dict[str, Any]],
        *,
        recent_window: int = 20,
    ) -> dict[str, Any]: ...

    def analyze_history(
        self,
        out_path: Path,
        integrals_path: Path,
        stderr_path: Path | None,
        requested_iterations: int,
        *,
        recent_window: int = 20,
    ) -> dict[str, Any]: ...

    def inspect_result_files(
        self,
        out_path: Path,
        *,
        integrals_path: Path | None,
        stderr_path: Path | None,
        requested_iterations: int | None = None,
        recent_window: int = 20,
    ) -> dict[str, Any]: ...

    def build_bounded_history(
        self,
        stages: list[dict[str, Any]],
        *,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]: ...

    def assess_run(
        self,
        out_path: Path,
        integrals_path: Path,
        stderr_path: Path | None,
        requested_iterations: int,
    ) -> RunAssessment: ...


class SimericsCasePlatformPort(SproInspectionPort, MeshBindingPort, CaseTransformPort, Protocol):
    pass


class SimericsRunPlatformPort(SproInspectionPort, MeshBindingPort, SolverExecutionPort, ResultAnalysisPort, Protocol):
    pass


class SimericsExperimentPlatformPort(
    SproInspectionPort, MeshBindingPort, SolverExecutionPort, ResultAnalysisPort, Protocol
):
    pass


class SimericsPlatformPort(
    SproInspectionPort, MeshBindingPort, CaseTransformPort, SolverExecutionPort, ResultAnalysisPort, Protocol
):
    """Compatibility bundle for adapter implementations; consumers should use narrow ports."""

    pass


class ResourceLockPort(Protocol):
    def acquire(
        self,
        *,
        wait_timeout_s: float | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_wait: Callable[[float], None] | None = None,
    ) -> ResourceLockPort: ...

    def release(self) -> None: ...

    def __enter__(self) -> ResourceLockPort: ...

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None: ...


class SweepSimericsPort(Protocol):
    """Narrow capability required by fixed-mesh curve and NPSH sweeps."""

    def resource_guard(self, job_id: str) -> AbstractContextManager[None]: ...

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
    ) -> dict[str, Any]: ...
