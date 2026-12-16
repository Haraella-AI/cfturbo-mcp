"""Concrete Simerics adapter bundle injected into application services."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from cfturbo_mcp.adapters.simerics import case, controls, results, solver_controls
from cfturbo_mcp.adapters.simerics.mesh_gui import GuiMeshBuilder
from cfturbo_mcp.adapters.simerics.runner import SimericsRunner
from cfturbo_mcp.domain.errors import SimericsMeshError, SimericsRunError


class SimericsPlatform:
    """Thin object facade over the stateless Simerics adapters."""

    def __init__(self, simerics_plus_exe: Path | None) -> None:
        self.simerics_plus_exe = simerics_plus_exe

    def inspect_spro(self, path: Path) -> dict[str, Any]:
        return case.inspect_spro(path)

    def contained_path(self, base: Path, name: str) -> Path:
        return case.contained_path(base, name)

    def copy_mesh_case(
        self,
        source_spro: Path,
        info: dict[str, Any],
        target_dir: Path,
    ) -> Path:
        return case.copy_mesh_case(source_spro, info, target_dir)

    def copy_pinned_files(
        self,
        source_dir: Path,
        target_dir: Path,
        pins: dict[str, str],
    ) -> None:
        case.copy_pinned_files(source_dir, target_dir, pins)

    def geometry_digest(self, files: list[Path]) -> str:
        return case.geometry_digest(files)

    def sha256_file(self, path: Path) -> str:
        return case.sha256_file(path)

    def sole_sgrd_include(self, info: dict[str, Any]) -> dict[str, Any]:
        return case.sole_sgrd_include(info)

    def verify_mesh_binding(
        self,
        spro_path: Path,
        info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return case.verify_mesh_binding(spro_path, info)

    def refresh_mesh_manifest_spro_hash(self, spro_path: Path) -> dict[str, Any] | None:
        return case.refresh_mesh_manifest_spro_hash(spro_path)

    def write_mesh_manifest(
        self,
        spro_path: Path,
        *,
        export_spro_sha256: str,
        geometry_sha256: str | None,
        stl_count: int,
        design_id: str | None = None,
        export_job_id: str | None = None,
    ) -> dict[str, Any]:
        return case.write_mesh_manifest(
            spro_path,
            export_spro_sha256=export_spro_sha256,
            geometry_sha256=geometry_sha256,
            stl_count=stl_count,
            design_id=design_id,
            export_job_id=export_job_id,
        )

    def write_spro_provenance(self, spro_path: Path, provenance: dict[str, Any]) -> dict[str, Any]:
        return case.write_spro_provenance(spro_path, provenance)

    def read_spro_provenance(self, spro_path: Path) -> dict[str, Any] | None:
        return case.read_spro_provenance(spro_path)

    def spro_provenance_path(self, spro_path: Path) -> Path:
        return case.provenance_path_for(spro_path)

    def write_mesh_source_baseline(self, spro_path: Path, info: dict[str, Any] | None = None) -> dict[str, Any]:
        return case.write_mesh_source_baseline(spro_path, info)

    def resolve_mesh_source_provenance(
        self,
        saved_spro: Path,
        saved_info: dict[str, Any],
        reference_spro: Path | None = None,
    ) -> dict[str, Any]:
        return case.resolve_mesh_source_provenance(saved_spro, saved_info, reference_spro)

    def pin_input_files(
        self,
        spro_path: Path,
        info: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        return case.pin_input_files(spro_path, info)

    def verify_pinned_files(self, base_dir: Path, pins: dict[str, str]) -> None:
        case.verify_pinned_files(base_dir, pins)

    def apply_expression_updates(
        self,
        text: str,
        updates: dict[str, float],
    ) -> tuple[str, int]:
        return controls.apply_expression_updates(text, updates)

    def normalize_operating_point(
        self,
        values: dict[str, float | None],
    ) -> tuple[dict[str, float], dict[str, float]]:
        return controls.normalize_operating_point(values)

    def apply_solver_updates(
        self,
        text: str,
        updates: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        return solver_controls.apply_solver_updates(text, updates)

    def analyze_history_chain(
        self,
        stage_results: list[dict[str, Any]],
        *,
        recent_window: int = 20,
    ) -> dict[str, Any]:
        return results.analyze_history_chain(stage_results, recent_window=recent_window)

    def analyze_history(
        self,
        out_path: Path,
        integrals_path: Path,
        stderr_path: Path | None,
        requested_iterations: int,
        *,
        recent_window: int = 20,
    ) -> dict[str, Any]:
        return results.analyze_history(
            out_path,
            integrals_path,
            stderr_path,
            requested_iterations,
            recent_window=recent_window,
        )

    def inspect_result_files(
        self,
        out_path: Path,
        *,
        integrals_path: Path | None,
        stderr_path: Path | None,
        requested_iterations: int | None = None,
        recent_window: int = 20,
    ) -> dict[str, Any]:
        return results.inspect_result_files(
            out_path,
            integrals_path=integrals_path,
            stderr_path=stderr_path,
            requested_iterations=requested_iterations,
            recent_window=recent_window,
        )

    def build_bounded_history(
        self,
        stages: list[dict[str, Any]],
        *,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        return results.build_bounded_history(
            stages,
            first_n=first_n,
            last_n=last_n,
            iteration_start=iteration_start,
            iteration_end=iteration_end,
            max_rows=max_rows,
        )

    def assess_run(
        self,
        out_path: Path,
        integrals_path: Path,
        stderr_path: Path | None,
        requested_iterations: int,
    ) -> dict[str, Any]:
        return results.assess_run(out_path, integrals_path, stderr_path, requested_iterations)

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
    ) -> dict[str, Any]:
        if self.simerics_plus_exe is None:
            raise SimericsRunError("SimericsMP+.exe is not configured")
        return SimericsRunner(self.simerics_plus_exe).run(
            spro_path,
            iterations=iterations,
            timeout_s=timeout_s,
            stdout_path=stdout_path,
            stderr_path=stderr_path,
            save_result_interval=save_result_interval,
            on_tick=on_tick,
            should_cancel=should_cancel,
            on_start=on_start,
            restart_from=restart_from,
        )

    def build_mesh(
        self,
        spro_path: Path,
        *,
        timeout_s: float = 900.0,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if self.simerics_plus_exe is None:
            raise SimericsMeshError("SimericsMP+.exe is not configured")
        return GuiMeshBuilder(self.simerics_plus_exe).build(
            spro_path,
            timeout_s=timeout_s,
            should_cancel=should_cancel,
        )
