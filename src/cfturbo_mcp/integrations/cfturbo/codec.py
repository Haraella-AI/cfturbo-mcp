"""Concrete CFturbo codec facade used by the application layer."""

from __future__ import annotations

from pathlib import Path

from cfturbo_mcp.integrations.cfturbo import batch
from cfturbo_mcp.shared.parameters import Number, ParameterKey


class CfturboCodec:
    def parse_project_values(self, cft_path: Path) -> dict[str, object]:
        return batch.parse_project_values(cft_path)

    def parse_result(self, path: Path) -> dict[str, object]:
        return batch.parse_result(path)

    def parse_performance(self, path: Path) -> dict[str, object]:
        return batch.parse_performance(path)

    def read_version(self, cft_path: Path) -> str:
        return batch.read_version(cft_path)

    def resolve_batch_component(self, cft_path: Path) -> dict[str, object]:
        return batch.resolve_batch_component(cft_path)

    def resolve_batch_component_names(self, cft_path: Path) -> dict[str, str]:
        return batch.resolve_batch_component_names(cft_path)

    def prepare_manual_blade_angles(
        self,
        cft_path: Path,
        *,
        linear_le: bool = False,
        linear_te: bool = False,
    ) -> dict[str, dict[str, object]]:
        return batch.prepare_manual_blade_angles(cft_path, linear_le=linear_le, linear_te=linear_te)

    def prepare_manual_volute(self, cft_path: Path) -> dict[str, dict[str, object]]:
        return batch.prepare_manual_volute(cft_path)

    def manualize_project(
        self,
        cft_path: Path,
        output_path: Path,
        *,
        manual_main_dimensions: bool = True,
        manual_blade_angles: bool = True,
        manual_efficiency: bool = True,
    ) -> dict[str, dict[str, object]]:
        return batch.manualize_project(
            cft_path,
            output_path,
            manual_main_dimensions=manual_main_dimensions,
            manual_blade_angles=manual_blade_angles,
            manual_efficiency=manual_efficiency,
        )

    def render_update_batch(
        self,
        *,
        input_file: str,
        output_file: str,
        updates_internal: dict[ParameterKey, Number],
        version: str = "2026.2",
        component_name: str | None = None,
        include_performance_1d: bool = False,
        include_geometry_constraints: bool = False,
        performance_base_name: str = "performance",
        existing_arrays: dict[str, dict[int, Number]] | None = None,
        component_names: dict[str, str] | None = None,
    ) -> str:
        return batch.render_update_batch(
            input_file=input_file,
            output_file=output_file,
            updates_internal=updates_internal,
            version=version,
            component_name=component_name,
            include_performance_1d=include_performance_1d,
            include_geometry_constraints=include_geometry_constraints,
            performance_base_name=performance_base_name,
            existing_arrays=existing_arrays,
            component_names=component_names,
        )
