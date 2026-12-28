"""Typed internal result shapes for high-value Simerics port boundaries.

These TypedDicts are drop-in dictionaries at runtime, but give mypy and callers
one checked definition for keys returned by project inspection, mesh binding
and mechanical run assessment.
"""

from __future__ import annotations

from typing import Any, TypedDict


class MeshBindingStatus(TypedDict, total=False):
    bound: bool
    reason: str | None
    export_spro_sha256: str | None
    geometry_sha256: str | None
    design_id: str | None
    export_job_id: str | None


class SproInfo(TypedDict, total=False):
    path: str
    bytes: int
    sha256: str
    program: str | None
    version: str | None
    mesh_state: str
    needs_gui_first_mesh: bool
    mesh_ready: bool
    grid_includes: list[dict[str, Any]]
    invalid_references: list[str]
    sgrd_include: str | None
    general_mesh_builds: int
    stl_count: int
    missing_stls: list[str]
    stl_files: list[str]
    modules: list[str]
    iteration: int | None
    save_result_interval: int | None
    has_mgi: bool
    expression_count: int
    design_expressions: dict[str, float]
    solver_settings: dict[str, Any]
    mesh_binding: MeshBindingStatus
    manual_guidance: list[str]


class RunAssessment(TypedDict, total=False):
    mechanical_ok: bool
    issues: list[str]
    warnings: list[str]
    completed_marker: bool
    requested_iterations: int
    iteration_count: int
    first_iteration: int | None
    last_iteration: int | None
    stopped_before_limit: bool
    solver: str | None
    cells: int | None
    faces: int | None
    integrals_columns: int
    integrals_rows: int
    metrics_last: dict[str, float | None]
    mass_imbalances: dict[str, float | None]
    residuals_first: dict[str, float]
    residuals_last: dict[str, float]
    wall_seconds_reported: float | None
    cpu_seconds_reported: float | None
    solver_errors: list[str]
    stderr_bytes: int
