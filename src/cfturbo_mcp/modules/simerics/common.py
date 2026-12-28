"""Shared validation helpers and result-shape accessors for Simerics use cases."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cfturbo_mcp.modules.simerics.models import SproInfo
from cfturbo_mcp.modules.simerics.ports import MeshBindingPort, SproInspectionPort
from cfturbo_mcp.shared.errors import SimericsRunError


def _absolute_spro(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SimericsRunError("source_spro must be an absolute path")
    if path.suffix.lower() != ".spro" or not path.is_file():
        raise SimericsRunError(f"Simerics source_spro does not exist: {path}")
    return path.resolve()


def _absolute_result_file(value: str, argument: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SimericsRunError(f"{argument} must be an absolute path")
    if not path.is_file():
        raise SimericsRunError(f"{argument} does not exist or is not a file: {path}")
    return path.resolve()


def _require_mesh_binding(
    platform: MeshBindingPort,
    path: Path,
    info: Mapping[str, Any],
) -> dict[str, Any]:
    try:
        return platform.verify_mesh_binding(path, info)
    except ValueError as exc:
        raise SimericsRunError(f"mesh binding check failed: {exc}") from exc


def _inspect_spro(platform: SproInspectionPort, path: Path) -> SproInfo:
    try:
        return platform.inspect_spro(path)
    except (OSError, ValueError) as exc:
        raise SimericsRunError(f"cannot inspect Simerics SPRO: {exc}") from exc


def _pin_or_raise(
    platform: MeshBindingPort,
    path: Path,
    info: Mapping[str, Any],
) -> dict[str, str]:
    try:
        return platform.pin_input_files(path, info)
    except (OSError, ValueError) as exc:
        raise SimericsRunError(f"cannot pin Simerics case inputs: {exc}") from exc


def _mesh_manual_guidance(info: Mapping[str, Any]) -> list[str]:
    if info.get("needs_gui_first_mesh"):
        return [
            "The first general volume mesh is GUI-only and is not automated. Run "
            "sim_prepare_case on the fresh export, open the returned case_spro in the "
            "SimericsMP+ GUI, wait for meshing to finish and save.",
            "Keep the prepared directory intact (SPRO, STL files and its .mesh-source.json "
            "baseline), then call sim_adopt_gui_mesh(saved_spro=<prepared case_spro>).",
        ]
    binding = info.get("mesh_binding")
    if info.get("mesh_ready") and isinstance(binding, dict) and not binding.get("bound"):
        return [
            "This GUI-saved SPRO has an SGrd include but no valid mesh binding. If it was "
            "saved manually from a prepared export, call sim_adopt_gui_mesh(saved_spro=...) "
            "before sim_run; supply reference_spro only if no prepared baseline remains.",
        ]
    return []


def _provenance_from_binding(binding: dict[str, Any]) -> dict[str, str] | None:
    design_id = binding.get("design_id")
    export_job_id = binding.get("export_job_id")
    if isinstance(design_id, str) and isinstance(export_job_id, str):
        return {"design_id": design_id, "export_job_id": export_job_id}
    return None
