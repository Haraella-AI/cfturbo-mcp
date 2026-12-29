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
        )
