"""Ports shared by more than one capability."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from cfturbo_mcp.shared.artifacts import ArtifactRef
from cfturbo_mcp.shared.parameters import Number, ParameterKey


class ArtifactStorePort(Protocol):
    def put_file(self, source: Path, role: str) -> ArtifactRef: ...

    def put_bytes(
        self,
        data: bytes,
        role: str,
        *,
        media_type: str | None = None,
        original_name: str | None = None,
    ) -> ArtifactRef: ...

    def full_path(self, ref: ArtifactRef) -> Path: ...

    def verify(self, ref: ArtifactRef) -> bool: ...


class FileHashingPort(Protocol):
    def sha256_file(self, path: Path) -> str: ...


class CfturboCodecPort(Protocol):
    def parse_project_values(self, cft_path: Path) -> dict[str, object]: ...

    def parse_result(self, path: Path) -> dict[str, object]: ...

    def parse_performance(self, path: Path) -> dict[str, object]: ...

    def read_version(self, cft_path: Path) -> str: ...

    def resolve_batch_component(self, cft_path: Path) -> dict[str, object]: ...

    def resolve_batch_component_names(self, cft_path: Path) -> dict[str, str]: ...

    def prepare_manual_blade_angles(
        self,
        cft_path: Path,
        *,
        linear_le: bool = False,
        linear_te: bool = False,
    ) -> dict[str, dict[str, object]]: ...

    def prepare_manual_volute(self, cft_path: Path) -> dict[str, dict[str, object]]: ...

    def manualize_project(
        self,
        cft_path: Path,
        output_path: Path,
        *,
        manual_main_dimensions: bool = True,
        manual_blade_angles: bool = True,
        manual_efficiency: bool = True,
    ) -> dict[str, dict[str, object]]: ...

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
    ) -> str: ...
