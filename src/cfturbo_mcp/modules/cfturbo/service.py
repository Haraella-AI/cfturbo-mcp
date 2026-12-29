"""First real engineering use cases: CFturbo design-point update and export."""

from __future__ import annotations

import csv
import json
import math
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.cfturbo.ports import TerminalPort
from cfturbo_mcp.modules.designs.service import DesignService
from cfturbo_mcp.modules.jobs.models import JobRecord, utc_now
from cfturbo_mcp.modules.jobs.ports import JobRuntimePort, JobSubmitterPort
from cfturbo_mcp.modules.simerics.ports import CfturboExportPlatformPort
from cfturbo_mcp.shared.errors import (
    JobCancelled,
    ParameterError,
    SourceProjectError,
    WorkflowValidationError,
)
from cfturbo_mcp.shared.parameters import (
    GEOMETRY_CONSTRAINT_KEYS,
    PARAMETERS,
    PARAMETERS_BY_ID,
    Number,
    ParameterKey,
    assess_project_batch_parameters,
    canonicalize_updates,
    realize_requested,
)
from cfturbo_mcp.shared.ports import ArtifactStorePort, CfturboCodecPort


def _source_path(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SourceProjectError("source_cft must be an absolute path to a CFturbo .cft project")
    if path.suffix.lower() != ".cft":
        raise SourceProjectError("source_cft must have the .cft suffix")
    if not path.is_file():
        raise SourceProjectError(f"CFturbo source project does not exist: {path}")
    return path.resolve()


_LOG_PREFIX = re.compile(
    r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+\[[A-Z]+\]\s+(?:BatchMode\s+-\s+)?"
)
_HINT_TERMINATORS = (
    "***",
    "Save output file",
    "Save resulting parameter file",
    "Batch mode terminated",
    "No info parameters contained",
    "Performance data -",
    "Simerics -",
    "Export -",
    "BatchModeFinishing",
)
_GEOMETRY_KEYS = (
    "outlet_diameter_m",
    "outlet_width_m",
    "suction_diameter_m",
    "hub_diameter_m",
    "blade_count",
    "blade_angle_leading_edge_deg",
    "blade_angle_trailing_edge_deg",
    "blade_thickness_leading_edge_m",
    "blade_thickness_trailing_edge_m",
    "draft_angle_le_deg",
    "draft_angle_te_deg",
    "motor_efficiency",
    "side_friction_efficiency",
    "main_dimensions_auto_update",
    "blade_property_auto_update",
    "diameter_selection_mode",
    "outlet_width_selection_mode",
    "suction_diameter_selection_mode",
    "work_coefficient",
    "outlet_width_ratio",
    "intake_coefficient",
)
_VOLUTE_GEOMETRY_KEYS = (
    "auto_update",
    "rule",
    "velocity_progression_type",
    "wrap_angle_deg",
    "velocity_cu_m_s",
    "swirl_exponent",
    "use_compt",
    "inlet_width_m",
    "diffuser_diameter_m",
    "diffuser_growth_ratio",
    "diffuser_height_offset_m",
    "diffuser_section",
    "diffuser_eccentricity_mode",
    "cutwater_tongue_mode",
    "cutwater_phi_t0_deg",
)
_INLET_GEOMETRY_KEYS = (
    "stator_type",
    "bladed",
    "loss_type",
    "loss_coefficient",
    "ext_intf_mode",
)


def _log_diagnostics(work: Path) -> tuple[list[str], list[str]]:
    """Read original warning lines and CFturbo's INFO-level ``Hints available`` block."""
    log = None
    for name in ("update.log", "cf-turbo-cli.log"):
        candidate = work / name
        if candidate.is_file():
            log = candidate
            break
    if log is None:
        return [], []
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    warnings = [line.strip() for line in lines if "[WARN]" in line or "[ERROR]" in line][:100]
    hints: list[str] = []
    capturing = False
    for raw in lines:
        message = _LOG_PREFIX.sub("", raw.strip(), count=1).strip()
        if message.startswith("Hints available:"):
            capturing = True
            continue
        if not capturing:
            continue
        if message.startswith(_HINT_TERMINATORS):
            capturing = False
            continue
        if message:
            hints.append(message)
    # CFturbo duplicates the same block in its two logs; de-duplicate and bound.
    hints = list(dict.fromkeys(hints))[:100]
    return warnings, hints


def _geometry_snapshot(parsed: dict[str, object]) -> dict[str, object]:
    summary = parsed.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    geometry = summary.get("geometry")
    geometry = geometry if isinstance(geometry, dict) else {}
    observed = summary.get("observed")
    observed = observed if isinstance(observed, dict) else {}
    impeller = observed.get("impeller")
    impeller = impeller if isinstance(impeller, dict) else {}
    volute = observed.get("volute")
    volute = volute if isinstance(volute, dict) else {}
    inlet = observed.get("inlet")
    inlet = inlet if isinstance(inlet, dict) else {}
    snapshot: dict[str, object] = {key: geometry.get(key) for key in _GEOMETRY_KEYS[:5]}
    snapshot.update({key: impeller.get(key) for key in _GEOMETRY_KEYS[5:]})
    snapshot.update({key: volute.get(key) for key in _VOLUTE_GEOMETRY_KEYS})
    snapshot.update({key: inlet.get(key) for key in _INLET_GEOMETRY_KEYS})
    return snapshot


def _geometry_diff(before: dict[str, object], after: dict[str, object]) -> dict[str, object]:
    diff: dict[str, object] = {}
    for key, old in before.items():
        new = after.get(key)
        if isinstance(old, float) and isinstance(new, float):
            if math.isclose(old, new, rel_tol=0.0, abs_tol=1e-12):
                continue
        elif old == new:
            continue
        diff[key] = {"before": old, "after": new}
    return diff


def _mode_consistency(after: dict[str, object], geometry_diff: dict[str, object]) -> dict[str, object]:
    """Flag retained derived-selection inputs after a manual geometry write."""
    retained: dict[str, object] = {}
    for coefficient, mode_key in (
        ("work_coefficient", "diameter_selection_mode"),
        ("outlet_width_ratio", "outlet_width_selection_mode"),
        ("intake_coefficient", "suction_diameter_selection_mode"),
    ):
        mode = after.get(mode_key)
        value = after.get(coefficient)
        if isinstance(mode, str) and mode.strip().lower() not in {"", "none", "manual"} and value is not None:
            retained[coefficient] = {"selection_mode": mode, "value": value}
    auto_update = after.get("main_dimensions_auto_update")
    warnings: list[str] = []
    if geometry_diff and retained and auto_update is False:
        detail = ", ".join(
            f"{key} ({item['selection_mode']}={item['value']})"
            for key, item in retained.items()
            if isinstance(item, dict)
        )
        warnings.append(
            "Manual geometry values were saved with main-dimension AutoUpdate disabled, but derived "
            f"selection inputs remain: {detail}. If AutoUpdate is enabled later in CFturbo, these inputs "
            "may recompute d2/b2/dS."
        )
    return {
        "main_dimensions_auto_update": auto_update,
        "retained_derived_inputs": retained,
        "warnings": warnings,
    }


def _with_hints(message: str, hints: list[str]) -> str:
    if not hints:
        return message
    return message + "; CFturbo hints: " + " | ".join(hints[:5])


_MAX_CANDIDATES = 200
_CANDIDATE_CSV_FIELDS = (
    "index",
    "label",
    "status",
    "eta_pct",
    "head_m",
    "total_pressure_diff_bar",
    "mass_flow_kg_s",
    "max_sphere_radius_m",
    "blade_to_blade_distance_le_m",
    "blade_to_blade_distance_te_m",
    "hub_to_shroud_distance_te_m",
    "outlet_diameter_m",
    "outlet_width_m",
    "suction_diameter_m",
    "hub_diameter_m",
    "blade_count",
    "design_id",
    "error",
)


def _normalize_candidates(candidates: object) -> list[dict[str, object]]:
    if not isinstance(candidates, list) or not candidates:
        raise ParameterError("candidates must be a non-empty list")
    if len(candidates) > _MAX_CANDIDATES:
        raise ParameterError(f"at most {_MAX_CANDIDATES} candidates are allowed per job")
    normalized: list[dict[str, object]] = []
    seen_labels: set[str] = set()
    for index, item in enumerate(candidates, 1):
        if not isinstance(item, dict):
            raise ParameterError(f"candidate {index} must be an object with updates and optional label")
        raw_updates = item.get("updates")
        if not isinstance(raw_updates, dict) or not raw_updates:
            raise ParameterError(f"candidate {index} must contain a non-empty updates object")
        try:
            canonicalize_updates(raw_updates)
        except (TypeError, ValueError) as exc:
            raise ParameterError(f"candidate {index}: {exc}") from exc
        raw_label = item.get("label")
        label = None if raw_label is None else str(raw_label).strip() or None
        if label is not None and len(label) > 120:
            raise ParameterError(f"candidate {index} label must be at most 120 characters")
        label = label or f"candidate_{index:03d}"
        if label in seen_labels:
            raise ParameterError(f"duplicate candidate label: {label}")
        seen_labels.add(label)
        normalized.append({"label": label, "updates": {str(key): value for key, value in raw_updates.items()}})
    return normalized


def _candidate_csv_row(row: dict[str, Any]) -> dict[str, object]:
    performance = row.get("performance_1d")
    performance = performance if isinstance(performance, dict) else {}
    design_point = performance.get("design_point")
    design_point = design_point if isinstance(design_point, dict) else {}
    constraints = row.get("geometry_constraints")
    constraints = constraints if isinstance(constraints, dict) else {}
    realized = row.get("realized")
    realized = realized if isinstance(realized, dict) else {}
    return {
        "index": row.get("index"),
        "label": row.get("label"),
        "status": row.get("status"),
        "eta_pct": design_point.get("efficiency_pct"),
        "head_m": design_point.get("head_m"),
        "total_pressure_diff_bar": design_point.get("total_pressure_diff_bar"),
        "mass_flow_kg_s": design_point.get("mass_flow_kg_s"),
        "max_sphere_radius_m": constraints.get("max_sphere_radius_m"),
        "blade_to_blade_distance_le_m": constraints.get("blade_to_blade_distance_le_m"),
        "blade_to_blade_distance_te_m": constraints.get("blade_to_blade_distance_te_m"),
        "hub_to_shroud_distance_te_m": constraints.get("hub_to_shroud_distance_te_m"),
        "outlet_diameter_m": realized.get("impeller.outlet_diameter_m"),
        "outlet_width_m": realized.get("impeller.outlet_width_m"),
        "suction_diameter_m": realized.get("impeller.suction_diameter_m"),
        "hub_diameter_m": realized.get("impeller.hub_diameter_m"),
        "blade_count": realized.get("impeller.blade_count"),
        "design_id": row.get("design_id"),
        "error": row.get("error"),
    }


def _write_candidate_outputs(
    work: Path,
    rows: list[dict[str, Any]],
    total: int,
    *,
    complete: bool,
) -> dict[str, Path]:
    succeeded = sum(1 for row in rows if row.get("status") == "ok")
    document = {
        "complete": complete,
        "candidate_count": total,
        "completed_count": len(rows),
        "succeeded_count": succeeded,
        "failed_count": len(rows) - succeeded,
        "updated_at": utc_now().isoformat(),
        "results": rows,
    }
    checkpoint = work / "candidates_checkpoint.json"
    summary_json = work / "candidates_results.json"
    summary_csv = work / "candidates_results.csv"
    text = json.dumps(document, ensure_ascii=False, indent=2)
    checkpoint.write_text(text, encoding="utf-8")
    summary_json.write_text(text, encoding="utf-8")
    with summary_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(_CANDIDATE_CSV_FIELDS))
        writer.writeheader()
        for row in rows:
            writer.writerow(_candidate_csv_row(row))
    return {"checkpoint": checkpoint, "summary_json": summary_json, "summary_csv": summary_csv}


_STANDARD_GRAVITY = 9.80665


def _interpolate_curve(curve: object, x: float | None) -> float | None:
    if not isinstance(curve, dict) or x is None:
        return None
    xs = curve.get("x")
    ys = curve.get("y")
    if not isinstance(xs, list) or not isinstance(ys, list) or len(xs) != len(ys) or not xs:
        return None
    # Saved XML floats can differ from the exported curve endpoint by ~1e-15
    # (e.g. QFlow * FluidRho). Treat that rounding scale as the endpoint, but
    # never extrapolate a genuinely out-of-range design point.
    tolerance = max(abs(float(xs[0])), abs(float(xs[-1])), 1.0) * 1e-12
    if x < float(xs[0]) - tolerance or x > float(xs[-1]) + tolerance:
        return None
    if x <= float(xs[0]):
        return float(ys[0])
    if x >= float(xs[-1]):
        return float(ys[-1])
    for index in range(len(xs) - 1):
        x0 = float(xs[index])
        x1 = float(xs[index + 1])
        if x0 <= x <= x1:
            if x1 == x0:
                return float(ys[index])
            y0 = float(ys[index])
            y1 = float(ys[index + 1])
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return float(ys[-1]) if x == float(xs[-1]) else None


def _performance_design_point(parsed_performance: dict[str, object], project: dict[str, object]) -> dict[str, object]:
    summary = project.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    observed = summary.get("observed")
    observed = observed if isinstance(observed, dict) else {}
    design_point = observed.get("design_point")
    design_point = design_point if isinstance(design_point, dict) else {}
    fluid = observed.get("fluid")
    fluid = fluid if isinstance(fluid, dict) else {}
    values = project.get("values")
    values = values if isinstance(values, dict) else {}
    flow_mode = design_point.get("flow_mode")
    rho = fluid.get("FluidRho")
    raw_qflow = values.get("DesignPoint_Pump/QFlow")
    rho = float(rho) if isinstance(rho, (int, float)) and not isinstance(rho, bool) and rho > 0 else None
    # QFlow is only a volumetric flow in CFturbo's total-volume-flow mode.
    # Other modes use different input semantics, so never derive a mass flow
    # from QFlow * rho unless that mode was actually observed and verified.
    q_m3s = (
        float(raw_qflow)
        if flow_mode == "Volume flow (total)"
        and isinstance(raw_qflow, (int, float))
        and not isinstance(raw_qflow, bool)
        else None
    )
    mass_flow = rho * q_m3s if rho is not None and q_m3s is not None else None
    curves = parsed_performance.get("curves")
    curves = curves if isinstance(curves, list) else []
    by_semantic = {
        item.get("semantic"): item
        for item in curves
        if isinstance(item, dict) and isinstance(item.get("semantic"), str)
    }
    efficiency = _interpolate_curve(by_semantic.get("efficiency_pct"), mass_flow)
    pressure_diff = _interpolate_curve(by_semantic.get("total_pressure_diff_bar"), mass_flow)
    head = (
        pressure_diff * 1e5 / (rho * _STANDARD_GRAVITY)
        if pressure_diff is not None and rho is not None
        else None
    )
    notes: list[str] = []
    if mass_flow is None:
        if flow_mode != "Volume flow (total)":
            notes.append(
                f"design point not evaluated: unsupported FlowMode {flow_mode!r}; "
                "expected 'Volume flow (total)'"
            )
        else:
            notes.append("design point not evaluated: needed DesignPoint_Pump/QFlow and FluidLiquid/FluidRho")
    elif efficiency is None or pressure_diff is None:
        notes.append("design-point mass flow is outside the exported curve range or a required curve is missing")
    return {
        "flow_mode": flow_mode,
        "mass_flow_kg_s": mass_flow,
        "flow_m3s": q_m3s,
        "density_kg_m3": rho,
        "efficiency_pct": efficiency,
        "total_pressure_diff_bar": pressure_diff,
        "head_m": head,
        "head_formula": "total_pressure_diff_bar * 1e5 / (density_kg_m3 * 9.80665)",
        "within_exported_curve_range": mass_flow is not None
        and efficiency is not None
        and pressure_diff is not None,
        "notes": notes,
    }


def _angle_distribution_flags(requested_keys: list[str]) -> tuple[bool, bool]:
    """Return whether indexed Beta1/Beta2 (spanwise) values are requested."""
    linear_le = False
    linear_te = False
    for key in requested_keys:
        specification = PARAMETERS_BY_ID[key]
        if specification.array_index is None:
            continue
        if specification.xml_tag == "Beta1":
            linear_le = True
        elif specification.xml_tag == "Beta2":
            linear_te = True
    return linear_le, linear_te


def _fill_array_realized(
    project: dict[str, object],
    requested_keys: list[str],
    realized_internal: dict[str, Number],
) -> None:
    """Fill requested indexed angle values from saved project arrays.

    CFturbo may collapse a uniform sparse array to index 0 in .cft-res. This
    runs only after the .cft-res <-> saved-project cross-check.
    """
    project_arrays = project.get("arrays")
    project_arrays = project_arrays if isinstance(project_arrays, dict) else {}
    for key in requested_keys:
        specification = PARAMETERS_BY_ID[key]
        if specification.array_index is None or specification.realized_key in realized_internal:
            continue
        saved_array = project_arrays.get(specification.element_key)
        if not isinstance(saved_array, dict):
            continue
        saved_value = saved_array.get(specification.array_index)
        if saved_value is None and 0 in saved_array:
            saved_value = saved_array[0]
        if saved_value is not None:
            realized_internal[specification.realized_key] = saved_value


def _validate_update_outputs(
    *,
    codec: CfturboCodecPort,
    work: Path,
    input_copy: Path,
    output_file: Path,
    result_file: Path,
    version: str,
    component: dict[str, object] | None,
    updates: dict[str, Number],
    requested_keys: list[str],
    hint_lines: list[str],
    include_performance_1d: bool,
    include_geometry_constraints: bool,
) -> dict[str, Any]:
    """Validate one CFturbo update result against both .cft-res and the saved project."""
    if not result_file.is_file():
        raise WorkflowValidationError("CFturbo did not produce the expected .cft-res file")
    try:
        parsed = codec.parse_result(result_file)
    except Exception as exc:
        raise WorkflowValidationError(f"cannot parse .cft-res: {exc}") from exc
    if parsed["state"] != "success":
        raise WorkflowValidationError(
            _with_hints(f"CFturbo Save action state is {parsed['state']!r}, not 'success'", hint_lines)
        )
    if not output_file.is_file() or output_file.stat().st_size == 0:
        raise WorkflowValidationError("CFturbo did not write a non-empty updated .cft file")
    raw_values = parsed.get("values")
    if not isinstance(raw_values, dict):
        raise WorkflowValidationError("CFturbo .cft-res has no realized-value mapping")
    realized_internal: dict[str, Number] = {
        str(key): (int(value) if isinstance(value, int) else float(value)) for key, value in raw_values.items()
    }
    try:
        project = codec.parse_project_values(output_file)
    except ValueError as exc:
        raise WorkflowValidationError(f"cannot parse saved CFturbo project: {exc}") from exc
    project_version = str(project.get("version") or "")
    if project_version.split(".")[:2] != version.split(".")[:2]:
        raise WorkflowValidationError(
            f"saved CFturbo project version {project_version!r} does not match input {version!r}"
        )
    project_values = project.get("values", {})
    assert isinstance(project_values, dict)
    for element_id, expected_value in realized_internal.items():
        actual_value = project_values.get(element_id)
        if actual_value is None or not math.isclose(
            float(actual_value), float(expected_value), rel_tol=1e-9, abs_tol=1e-12
        ):
            raise WorkflowValidationError(
                f"saved project value for {element_id} ({actual_value!r}) does not match "
                f"the realized .cft-res value ({expected_value!r})"
            )
    _fill_array_realized(project, requested_keys, realized_internal)
    realized = realize_requested(requested_keys, realized_internal)
    missing_realized = [key for key in requested_keys if key not in realized]
    if missing_realized:
        target = ""
        if component is not None:
            target = f" (batch target: Name={component.get('name')!r}, Index={component.get('index')!r})"
        raise WorkflowValidationError(
            _with_hints(
                "CFturbo result omitted realized values for: " + ", ".join(missing_realized) + target,
                hint_lines,
            )
        )
    adjusted: dict[str, Any] = {}
    for key in requested_keys:
        requested_value = float(updates[key])
        difference = realized[key] - requested_value
        if abs(difference) > max(abs(requested_value) * 1e-9, 1e-10):
            adjusted[key] = {"requested": requested_value, "realized": realized[key]}

    try:
        input_project = codec.parse_project_values(input_copy)
    except ValueError as exc:
        raise WorkflowValidationError(f"cannot parse input CFturbo project: {exc}") from exc
    before_geometry = _geometry_snapshot(input_project)
    after_geometry = _geometry_snapshot(project)
    geometry_diff = _geometry_diff(before_geometry, after_geometry)
    mode_consistency = _mode_consistency(after_geometry, geometry_diff)

    performance_file = work / "performance.cft-pp"
    performance_1d: dict[str, Any] | None = None
    if include_performance_1d:
        if not performance_file.is_file() or performance_file.stat().st_size == 0:
            raise WorkflowValidationError("CFturbo did not write a non-empty PerformanceData .cft-pp file")
        try:
            parsed_performance = codec.parse_performance(performance_file)
        except (OSError, ValueError) as exc:
            raise WorkflowValidationError(f"cannot parse CFturbo PerformanceData export: {exc}") from exc
        performance_1d = {
            "evidence_level": "1D",
            "source": "CFturbo PerformanceData (.cft-pp)",
            "file": str(performance_file),
            "units": {
                "mass_flow": "kg/s",
                "total_pressure_diff": "bar",
                "efficiency": "%",
                "head": "m",
            },
            "x_quantity": parsed_performance.get("x_quantity", "mass_flow"),
            "x_unit": parsed_performance.get("x_unit", "kg/s"),
            "design_point": _performance_design_point(parsed_performance, project),
            "curves": parsed_performance.get("curves", []),
            "interpolation": (
                "linear interpolation between adjacent exported points; "
                "endpoint rounding tolerance is clamped to the endpoint value; "
                "null outside the exported mass-flow range"
            ),
        }

    geometry_constraints: dict[str, Any] | None = None
    if include_geometry_constraints:
        raw_outputs = parsed.get("outputs")
        raw_outputs = raw_outputs if isinstance(raw_outputs, dict) else {}
        missing_outputs = [key for key in GEOMETRY_CONSTRAINT_KEYS if key not in raw_outputs]
        if missing_outputs:
            raise WorkflowValidationError(
                "CFturbo .cft-res Output omitted geometry constraints: " + ", ".join(missing_outputs)
            )
        geometry_constraints = {
            "evidence_level": "1D",
            "source": "CFturbo batch Output in .cft-res",
            "units": {key: "m" for key in GEOMETRY_CONSTRAINT_KEYS},
            **{key: raw_outputs[key] for key in GEOMETRY_CONSTRAINT_KEYS},
        }
    return {
        "parsed_state": parsed["state"],
        "realized": realized,
        "adjusted": adjusted,
        "geometry_diff": geometry_diff,
        "mode_consistency": mode_consistency,
        "performance_file": performance_file if include_performance_1d else None,
        "performance_1d": performance_1d,
        "geometry_constraints": geometry_constraints,
    }


def _component_name_from_stl(name: str) -> str | None:
    match = re.search(r"_Co\d+_(?P<rest>.+)$", Path(name).stem)
    if match is None:
        return None
    rest = match.group("rest")
    if rest.startswith("[") and "]" in rest:
        # CFturbo component names are bracketed, e.g. "[Volute_1]".
        # Extension domains share the same component prefix:
        # "[Volute_1]Extension-CFD Flow domain-...".
        component = rest[: rest.index("]") + 1].strip()
    else:
        component = rest.split("-Flow domain", 1)[0].strip()
    return component or None


def _export_component_summary(
    parsed_project: dict[str, object], stl_files: object
) -> dict[str, object]:
    summary = parsed_project.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    raw_components = summary.get("components")
    components: list[dict[str, object]] = []
    if isinstance(raw_components, list):
        for item in raw_components:
            if isinstance(item, dict):
                components.append(
                    {
                        "tag": item.get("tag"),
                        "name": item.get("name"),
                        "index": item.get("index"),
                    }
                )
    files = [str(name) for name in stl_files] if isinstance(stl_files, list) else []
    exported = sorted({name for name in (_component_name_from_stl(item) for item in files) if name})
    project_names = {
        str(item["name"]) for item in components if isinstance(item.get("name"), str) and item["name"]
    }
    missing = sorted(project_names - set(exported))
    tags = [str(item.get("tag")) for item in components]
    has_impeller = any(tag == "CFturboDesign_RadialImpeller" for tag in tags)
    has_other_component = any(tag != "CFturboDesign_RadialImpeller" for tag in tags)
    return {
        "project_components": components,
        "exported_components": exported,
        "missing_components": missing,
        "exported_component_count": len(exported),
        "project_component_count": len(components),
        "is_full_machine": has_impeller and has_other_component and not missing,
        "scope_note": (
            "Structural summary only: exported component names are parsed from STL filenames. "
            "is_full_machine requires an impeller plus at least one non-impeller project component, "
            "with all named project components present in the export."
        ),
    }


class CfturboDesignService:
    def __init__(
        self,
        config: ServerConfig,
        jobs: JobRuntimePort,
        artifacts: ArtifactStorePort,
        terminal: TerminalPort,
        launcher: JobSubmitterPort,
        codec: CfturboCodecPort,
        platform: CfturboExportPlatformPort,
        designs: DesignService,
    ) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.terminal = terminal
        self.launcher = launcher
        self.codec = codec
        self.platform = platform
        self.designs = designs

    def parameters(self) -> dict[str, Any]:
        return {
            "parameters": [item.public_dict() for item in PARAMETERS],
            "notes": [
                "Only unit-explicit parameters validated against CFturbo 2026.2 are listed.",
                "This is a static server catalog, not project-specific availability; call "
                "design_inspect.batch_inputs to check what the saved project can address and accept.",
                "Geometry inputs follow CFturbo design modes and constraints; CFturbo may auto-adjust "
                "inputs. Inspect realized values and observed geometry in the design.",
            ],
        }

    def submit_update(
        self,
        updates: dict[str, Number],
        *,
        source_cft: str | None = None,
        parent_design_id: str | None = None,
        label: str | None = None,
        timeout_s: int = 120,
        include_performance_1d: bool = False,
        include_geometry_constraints: bool = False,
    ) -> JobRecord:
        if source_cft is None and parent_design_id is None:
            raise SourceProjectError("provide source_cft or parent_design_id")
        try:
            _canonical, requested_keys = canonicalize_updates(updates)
        except (TypeError, ValueError) as exc:
            raise ParameterError(str(exc)) from exc
        if parent_design_id is not None:
            parent = self.designs.require(parent_design_id)
            source = self.designs.immutable_path(parent.id)
            if source_cft is not None:
                supplied = _source_path(source_cft)
                if self.platform.sha256_file(supplied) != parent.artifact.sha256:
                    raise ParameterError("source_cft does not match the immutable project of parent_design_id")
        else:
            if source_cft is None:
                raise SourceProjectError("source_cft is required without parent_design_id")
            source = _source_path(source_cft)
        self._reject_unavailable_parameters(source, requested_keys, updates)
        clean_label = None if label is None else label.strip() or None
        if clean_label is not None and len(clean_label) > 160:
            raise ParameterError("label must be at most 160 characters")
        payload = {
            "source_cft": str(source),
            "updates": dict(updates),
            "timeout_s": int(timeout_s),
            "source_cft_sha256": self.platform.sha256_file(source),
            "parent_design_id": parent_design_id,
            "label": clean_label,
            "include_performance_1d": bool(include_performance_1d),
            "include_geometry_constraints": bool(include_geometry_constraints),
        }
        return self.launcher.submit("cft_apply_updates", "cfturbo", payload)

    def submit_evaluate_candidates(
        self,
        candidates: object,
        *,
        source_cft: str | None = None,
        parent_design_id: str | None = None,
        include_performance_1d: bool = True,
        include_geometry_constraints: bool = True,
        per_candidate_timeout_s: int = 120,
    ) -> JobRecord:
        normalized = _normalize_candidates(candidates)
        if source_cft is None and parent_design_id is None:
            raise SourceProjectError("provide source_cft or parent_design_id")
        if parent_design_id is not None:
            parent = self.designs.require(parent_design_id)
            source = self.designs.immutable_path(parent.id)
            if source_cft is not None:
                supplied = _source_path(source_cft)
                if self.platform.sha256_file(supplied) != parent.artifact.sha256:
                    raise ParameterError("source_cft does not match the immutable project of parent_design_id")
        else:
            if source_cft is None:
                raise SourceProjectError("source_cft is required without parent_design_id")
            source = _source_path(source_cft)
        for candidate in normalized:
            updates = candidate.get("updates")
            if isinstance(updates, dict):
                self._reject_unavailable_parameters(
                    source, [str(key) for key in updates], updates
                )
        timeout_s = int(per_candidate_timeout_s)
        if timeout_s < 5 or timeout_s > 900:
            raise ParameterError("per_candidate_timeout_s must be between 5 and 900")
        payload = {
            "source_cft": str(source),
            "source_cft_sha256": self.platform.sha256_file(source),
            "parent_design_id": parent_design_id,
            "candidates": normalized,
            "include_performance_1d": bool(include_performance_1d),
            "include_geometry_constraints": bool(include_geometry_constraints),
            "per_candidate_timeout_s": timeout_s,
        }
        return self.launcher.submit("cft_evaluate_candidates", "cfturbo", payload)

    def _reject_unavailable_parameters(
        self,
        source: Path,
        requested_keys: list[str],
        updates: dict[str, Number] | None = None,
    ) -> None:
        """Fail fast for parameters the saved project cannot address.

        Two cases are blocked here: hub/shroud angles on impellers without a
        spanwise beta distribution (CFturbo silently collapses them), and
        volute/inlet parameters when that component is absent, ambiguous,
        unnamed, or in an unsupported mode. Other element-availability checks
        remain visible through design_inspect.batch_inputs.
        """
        indexed = [key for key in requested_keys if PARAMETERS_BY_ID[key].array_index is not None]
        component_keys = [key for key in requested_keys if key.startswith(("volute.", "inlet."))]
        if not indexed and not component_keys:
            return
        try:
            parsed = self.codec.parse_project_values(source)
        except ValueError as exc:
            raise WorkflowValidationError(f"cannot inspect CFturbo project before update: {exc}") from exc
        summary = parsed.get("summary")
        summary = summary if isinstance(summary, dict) else {}
        observed = summary.get("observed")
        observed = observed if isinstance(observed, dict) else {}
        values = parsed.get("values")
        values = values if isinstance(values, dict) else {}
        report = assess_project_batch_parameters(values, observed)
        unavailable = {item["id"]: item for item in report["unavailable"]}
        blocked_span = [
            key
            for key in indexed
            if unavailable.get(key, {}).get("reason") == "blade_geometry_mode_has_no_spanwise_distribution"
        ]
        if blocked_span:
            impeller = observed.get("impeller")
            impeller = impeller if isinstance(impeller, dict) else {}
            geometry = impeller.get("blade_geometry_mode")
            raise ParameterError(
                "hub/shroud blade-angle distribution is not supported for blade geometry mode "
                f"{geometry!r}: {', '.join(blocked_span)}. Use the uniform "
                "impeller.blade_angle_le_deg / impeller.blade_angle_te_deg parameters, or switch the "
                "impeller to a 3D blade geometry (FreeForm/RuledSurface) in CFturbo first."
            )
        component_block_reasons = {
            "element_not_present_in_saved_project",
            "volute_not_present",
            "multiple_volutes_not_addressable",
            "volute_component_name_missing",
            "volute_auto_update_mode_unknown",
            "inlet_not_present",
            "multiple_inlets_not_addressable",
            "inlet_component_name_missing",
            "unsupported_stator_loss_type_for_loss_coefficient",
        }
        blocked_components = [
            key
            for key in component_keys
            if unavailable.get(key, {}).get("reason") in component_block_reasons
        ]
        if blocked_components:
            details = "; ".join(
                f"{key}: {unavailable[key]['reason']}" for key in blocked_components
            )
            raise ParameterError(
                "requested component parameter(s) cannot be addressed in this CFturbo project: " + details
            )
        if updates is not None:
            wrap_key = "volute.wrap_angle_deg"
            height_key = "volute.diffuser_height_offset_m"
            if wrap_key in requested_keys and height_key in requested_keys:
                wrap_value = updates.get(wrap_key)
                if isinstance(wrap_value, (int, float)) and not isinstance(wrap_value, bool):
                    if abs(float(wrap_value) - 360.0) > 1e-9:
                        raise ParameterError(
                            "volute.diffuser_height_offset_m and volute.wrap_angle_deg cannot be "
                            "updated together when the requested wrap angle is not 360 deg: CFturbo "
                            "2026.2 removes SpiralCasingDiff/HeightOffset when the wrap angle "
                            "differs from 360 deg. Update HeightOffset first (wrap angle 360) or "
                            "omit it from this request."
                        )

    def prepare_manual_design(
        self,
        *,
        source_cft: str | None = None,
        parent_design_id: str | None = None,
        label: str | None = None,
        note: str | None = None,
        manual_main_dimensions: bool = True,
        manual_blade_angles: bool = True,
        manual_efficiency: bool = True,
    ) -> dict[str, Any]:
        """Create an immutable manual-mode Design copy without running CFturbo."""
        if source_cft is None and parent_design_id is None:
            raise SourceProjectError("provide source_cft or parent_design_id")
        if not (manual_main_dimensions or manual_blade_angles or manual_efficiency):
            raise ParameterError("at least one manualization flag must be true")
        if parent_design_id is not None:
            parent = self.designs.require(parent_design_id)
            source = self.designs.immutable_path(parent.id)
            if source_cft is not None:
                supplied = _source_path(source_cft)
                if self.platform.sha256_file(supplied) != parent.artifact.sha256:
                    raise ParameterError("source_cft does not match the immutable project of parent_design_id")
        else:
            if source_cft is None:
                raise SourceProjectError("source_cft is required without parent_design_id")
            source = _source_path(source_cft)
        with tempfile.TemporaryDirectory(dir=self.config.state_dir, prefix="manual-") as directory:
            output = Path(directory) / "manualized.cft"
            try:
                changes = self.codec.manualize_project(
                    source,
                    output,
                    manual_main_dimensions=manual_main_dimensions,
                    manual_blade_angles=manual_blade_angles,
                    manual_efficiency=manual_efficiency,
                )
            except ValueError as exc:
                raise WorkflowValidationError(f"cannot manualize CFturbo project: {exc}") from exc
            return self.designs.register_manualized(
                output,
                label=label,
                note=note,
                parent_design_id=parent_design_id,
                changes=changes,
            )

    def submit_export(
        self,
        source_cft: str | None = None,
        *,
        design_id: str | None = None,
        timeout_s: int = 240,
    ) -> JobRecord:
        if source_cft is None and design_id is None:
            raise SourceProjectError("provide source_cft or design_id")
        if design_id is not None:
            design = self.designs.require(design_id)
            source = self.designs.immutable_path(design.id)
            if source_cft is not None:
                supplied = _source_path(source_cft)
                if self.platform.sha256_file(supplied) != design.artifact.sha256:
                    raise ParameterError("source_cft does not match the immutable project of design_id")
        else:
            if source_cft is None:
                raise SourceProjectError("source_cft is required without design_id")
            source = _source_path(source_cft)
        payload = {
            "source_cft": str(source),
            "timeout_s": int(timeout_s),
            "source_cft_sha256": self.platform.sha256_file(source),
            "design_id": design_id,
        }
        return self.launcher.submit("cft_export_simerics", "cfturbo", payload)

    def _work_dir(self, job_id: str) -> Path:
        path = self.config.jobs_dir / job_id / "work"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def execute_update(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.require_job(job_id)
        payload = job.payload
        source = Path(payload["source_cft"])
        updates: dict[str, Number] = payload["updates"]
        timeout_s = float(payload.get("timeout_s", 120))
        include_performance_1d = bool(payload.get("include_performance_1d", False))
        include_geometry_constraints = bool(payload.get("include_geometry_constraints", False))
        try:
            canonical, requested_keys = canonicalize_updates(updates)
        except (TypeError, ValueError) as exc:
            raise ParameterError(str(exc)) from exc
        work = self._work_dir(job_id)
        input_copy = work / "input.cft"
        shutil.copyfile(source, input_copy)
        expected_source = payload.get("source_cft_sha256")
        if expected_source is not None and self.platform.sha256_file(input_copy) != expected_source:
            raise WorkflowValidationError("source .cft changed after this job was submitted")
        # Archive the untouched source copy before any working-copy unlock.
        source_artifact = self.artifacts.put_file(input_copy, "input.source.cft")
        manual_unlock: dict[str, dict[str, object]] | None = None
        if any(key.startswith("impeller.blade_angle_") for key in requested_keys):
            linear_le, linear_te = _angle_distribution_flags(requested_keys)
            try:
                manual_unlock = self.codec.prepare_manual_blade_angles(
                    input_copy, linear_le=linear_le, linear_te=linear_te
                )
            except ValueError as exc:
                raise WorkflowValidationError(f"cannot unlock blade-angle automatic update: {exc}") from exc
        if any(key.startswith("volute.") for key in requested_keys):
            try:
                volute_unlock = self.codec.prepare_manual_volute(input_copy)
            except ValueError as exc:
                raise WorkflowValidationError(f"cannot unlock volute automatic update: {exc}") from exc
            manual_unlock = {**(manual_unlock or {}), **volute_unlock}
        version = self.codec.read_version(input_copy)
        output_name = "updated.cft"
        needs_impeller_component = include_geometry_constraints or any(
            "CFturboDesign_RadialImpeller" in parent for parent, _tag in canonical
        )
        component: dict[str, object] | None = None
        if needs_impeller_component:
            try:
                component = self.codec.resolve_batch_component(input_copy)
            except ValueError as exc:
                raise WorkflowValidationError(
                    f"cannot address the CFturbo impeller component for this batch update: {exc}"
                ) from exc
        try:
            component_names = self.codec.resolve_batch_component_names(input_copy)
        except ValueError as exc:
            raise WorkflowValidationError(
                f"cannot resolve CFturbo component names for this batch update: {exc}"
            ) from exc
        try:
            batch_text = self.codec.render_update_batch(
                input_file="input.cft",
                output_file=output_name,
                updates_internal=canonical,
                version=version,
                component_name=str(component["name"]) if component is not None else None,
                include_performance_1d=include_performance_1d,
                include_geometry_constraints=include_geometry_constraints,
                existing_arrays=self.codec.parse_project_values(input_copy).get("arrays"),
                component_names=component_names,
            )
        except ValueError as exc:
            raise WorkflowValidationError(f"cannot render the CFturbo update batch: {exc}") from exc
        (work / "update.cft-batch").write_text(batch_text, encoding="utf-8", newline="\n")
        self.jobs.attach_artifact(job_id, source_artifact)
        self.jobs.update_job(
            job_id,
            stage="dispatching_cfturbo",
            progress=0.1,
            progress_message="Waiting for interactive Windows Terminal worker",
            next_poll_ms=1000,
        )
        response = self.terminal.execute(
            "cfturbo.batch_update",
            {
                "working_dir": str(work),
                "batch_file": "update.cft-batch",
                "log_file": "cf-turbo-cli.log",
                "stdout_file": "cf-turbo.stdout.log",
                "stderr_file": "cf-turbo.stderr.log",
            },
            timeout_s=timeout_s,
            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
        )
        if response.get("status") == "timeout":
            raise WorkflowValidationError(str(response.get("error") or "CFturbo update timed out"))
        warning_lines, hint_lines = _log_diagnostics(work)
        self.jobs.update_job(
            job_id,
            stage="validating_result",
            progress=0.75,
            progress_message="Parsing .cft-res and validating artifacts",
        )
        result_file = work / "input.cft-res"
        output_file = work / output_name
        evaluated = _validate_update_outputs(
            codec=self.codec,
            work=work,
            input_copy=input_copy,
            output_file=output_file,
            result_file=result_file,
            version=version,
            component=component,
            updates=updates,
            requested_keys=requested_keys,
            hint_lines=hint_lines,
            include_performance_1d=include_performance_1d,
            include_geometry_constraints=include_geometry_constraints,
        )
        realized = evaluated["realized"]
        adjusted = evaluated["adjusted"]
        geometry_diff = evaluated["geometry_diff"]
        mode_consistency = evaluated["mode_consistency"]
        performance_file = evaluated["performance_file"]
        performance_1d = evaluated["performance_1d"]
        geometry_constraints = evaluated["geometry_constraints"]
        parsed_state = evaluated["parsed_state"]

        attached = []
        attached.append(self.artifacts.put_file(output_file, "design.updated.cft"))
        attached.append(self.artifacts.put_file(result_file, "design.result.cft-res"))
        if performance_1d is not None and performance_file.is_file():
            attached.append(self.artifacts.put_file(performance_file, "design.performance.cft-pp"))
        for name in ("cf-turbo-cli.log", "cf-turbo.stdout.log", "cf-turbo.stderr.log", "update.log"):
            candidate = work / name
            if candidate.is_file():
                attached.append(self.artifacts.put_file(candidate, "log." + name))
        for artifact in attached:
            self.jobs.attach_artifact(job_id, artifact)
        recorded_design_id = None
        parent_design_id = payload.get("parent_design_id")
        if parent_design_id is not None:
            design_record = self.designs.record_update(
                parent_design_id=parent_design_id,
                output_cft=output_file,
                job_id=job_id,
                requested={key: updates[key] for key in requested_keys},
                realized=realized,
                adjusted=adjusted,
                label=payload.get("label"),
                geometry_diff=geometry_diff,
                mode_consistency=mode_consistency,
                cf_turbo_hints=hint_lines,
                performance_1d=performance_1d,
                geometry_constraints=geometry_constraints,
                manual_unlock=manual_unlock,
            )
            recorded_design_id = design_record.id
        result = {
            "source_cft": str(source),
            "output_cft": str(output_file),
            "result_file": str(result_file),
            "requested": {key: float(updates[key]) for key in requested_keys},
            "realized": realized,
            "adjusted": adjusted,
            "cf_fturbo_batch_state": parsed_state,
            "terminal_duration_ms": response.get("duration_ms"),
            "process_exit_code_is_diagnostic_only": response.get("returncode"),
            "design_id": recorded_design_id,
            "parent_design_id": parent_design_id,
            "cf_turbo_warning_lines": warning_lines,
            "cf_turbo_hints": hint_lines,
            "component_target": component,
            "geometry_diff": geometry_diff,
            "mode_consistency": mode_consistency,
            "manual_unlock": manual_unlock,
        }
        if performance_1d is not None:
            result["performance_1d"] = performance_1d
        if geometry_constraints is not None:
            result["geometry_constraints"] = geometry_constraints
        if performance_1d is not None or geometry_constraints is not None:
            result["evidence_level"] = "1D"
        return result

    def _evaluate_candidate_point(
        self,
        *,
        job_id: str,
        index: int,
        label: str,
        work: Path,
        input_copy: Path,
        updates: dict[str, Number],
        canonical: dict[ParameterKey, Number],
        requested_keys: list[str],
        component: dict[str, object] | None,
        version: str,
        include_performance_1d: bool,
        include_geometry_constraints: bool,
        timeout_s: float,
        drain_grace_s: float,
    ) -> dict[str, Any]:
        point_dir = work / "points" / f"{index:03d}"
        point_dir.mkdir(parents=True, exist_ok=True)
        point_input = point_dir / "input.cft"
        shutil.copyfile(input_copy, point_input)
        manual_unlock: dict[str, dict[str, object]] | None = None
        if any(key.startswith("impeller.blade_angle_") for key in requested_keys):
            linear_le, linear_te = _angle_distribution_flags(requested_keys)
            try:
                manual_unlock = self.codec.prepare_manual_blade_angles(
                    point_input, linear_le=linear_le, linear_te=linear_te
                )
            except ValueError as exc:
                raise WorkflowValidationError(f"cannot unlock blade-angle automatic update: {exc}") from exc
        if any(key.startswith("volute.") for key in requested_keys):
            try:
                volute_unlock = self.codec.prepare_manual_volute(point_input)
            except ValueError as exc:
                raise WorkflowValidationError(f"cannot unlock volute automatic update: {exc}") from exc
            manual_unlock = {**(manual_unlock or {}), **volute_unlock}
        existing_arrays = self.codec.parse_project_values(point_input).get("arrays")
        try:
            component_names = self.codec.resolve_batch_component_names(point_input)
        except ValueError as exc:
            raise WorkflowValidationError(
                f"cannot resolve CFturbo component names for this batch evaluation: {exc}"
            ) from exc
        output_name = "updated.cft"
        try:
            batch_text = self.codec.render_update_batch(
                input_file="input.cft",
                output_file=output_name,
                updates_internal=canonical,
                version=version,
                component_name=str(component["name"]) if component is not None else None,
                include_performance_1d=include_performance_1d,
                include_geometry_constraints=include_geometry_constraints,
                existing_arrays=existing_arrays,
                component_names=component_names,
            )
        except ValueError as exc:
            raise WorkflowValidationError(f"cannot render the CFturbo update batch: {exc}") from exc
        (point_dir / "update.cft-batch").write_text(batch_text, encoding="utf-8", newline="\n")
        response = self.terminal.execute(
            "cfturbo.batch_update",
            {
                "working_dir": str(point_dir),
                "batch_file": "update.cft-batch",
                "log_file": "cf-turbo-cli.log",
                "stdout_file": "cf-turbo.stdout.log",
                "stderr_file": "cf-turbo.stderr.log",
                "drain_grace_s": drain_grace_s,
            },
            timeout_s=timeout_s,
            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
        )
        if response.get("status") == "timeout":
            raise WorkflowValidationError(str(response.get("error") or "CFturbo update timed out"))
        warning_lines, hint_lines = _log_diagnostics(point_dir)
        result_file = point_dir / "input.cft-res"
        output_file = point_dir / output_name
        evaluated = _validate_update_outputs(
            codec=self.codec,
            work=point_dir,
            input_copy=input_copy,
            output_file=output_file,
            result_file=result_file,
            version=version,
            component=component,
            updates=updates,
            requested_keys=requested_keys,
            hint_lines=hint_lines,
            include_performance_1d=include_performance_1d,
            include_geometry_constraints=include_geometry_constraints,
        )
        full_performance = evaluated["performance_1d"]
        performance_1d: dict[str, Any] | None = None
        if full_performance is not None:
            performance_1d = {
                key: full_performance[key]
                for key in (
                    "evidence_level",
                    "source",
                    "file",
                    "units",
                    "x_quantity",
                    "x_unit",
                    "design_point",
                    "interpolation",
                )
            }
            performance_1d["curves_artifact"] = f"candidate.{index:03d}.design.performance.cft-pp"
        realized = evaluated["realized"]
        adjusted = evaluated["adjusted"]
        geometry_diff = evaluated["geometry_diff"]
        mode_consistency = evaluated["mode_consistency"]
        performance_file = evaluated["performance_file"]
        geometry_constraints = evaluated["geometry_constraints"]
        parsed_state = evaluated["parsed_state"]

        return {
            "index": index,
            "label": label,
            "status": "ok",
            "error": None,
            "requested": {key: float(updates[key]) for key in requested_keys},
            "realized": realized,
            "adjusted": adjusted,
            "cf_fturbo_batch_state": parsed_state,
            "terminal_duration_ms": response.get("duration_ms"),
            "component_target": component,
            "geometry_diff": geometry_diff,
            "mode_consistency": mode_consistency,
            "cf_turbo_warning_lines": warning_lines,
            "cf_turbo_hints": hint_lines,
            "output_cft": str(output_file),
            "result_file": str(result_file),
            "performance_file": str(performance_file) if performance_1d is not None else None,
            "performance_1d": performance_1d,
            "geometry_constraints": geometry_constraints,
            "design_id": None,
            "manual_unlock": manual_unlock,
        }

    def _attach_candidate_artifacts(self, job_id: str, index: int, row: dict[str, Any], work: Path) -> None:
        prefix = f"candidate.{index:03d}"
        for field, suffix in (
            ("output_cft", "design.updated.cft"),
            ("result_file", "design.result.cft-res"),
            ("performance_file", "design.performance.cft-pp"),
        ):
            value = row.get(field)
            if isinstance(value, str) and value and Path(value).is_file():
                self.jobs.attach_artifact(job_id, self.artifacts.put_file(Path(value), f"{prefix}.{suffix}"))
        if row.get("status") != "ok":
            point_dir = work / "points" / f"{index:03d}"
            for name in ("update.log", "cf-turbo-cli.log", "input.cft-res"):
                candidate = point_dir / name
                if candidate.is_file():
                    self.jobs.attach_artifact(job_id, self.artifacts.put_file(candidate, f"{prefix}.log.{name}"))

    def execute_evaluate_candidates(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.require_job(job_id)
        payload = job.payload
        source = Path(payload["source_cft"])
        raw_candidates = payload.get("candidates")
        if not isinstance(raw_candidates, list) or not raw_candidates:
            raise WorkflowValidationError("candidate payload is missing a non-empty candidates list")
        timeout_s = float(payload.get("per_candidate_timeout_s", 120))
        include_performance_1d = bool(payload.get("include_performance_1d", True))
        include_geometry_constraints = bool(payload.get("include_geometry_constraints", True))
        parent_design_id = payload.get("parent_design_id")
        work = self._work_dir(job_id)
        input_copy = work / "input.cft"
        shutil.copyfile(source, input_copy)
        expected_source = payload.get("source_cft_sha256")
        if expected_source is not None and self.platform.sha256_file(input_copy) != expected_source:
            raise WorkflowValidationError("source .cft changed after this job was submitted")
        version = self.codec.read_version(input_copy)
        prepared: list[tuple[int, str, dict[str, Number], dict[ParameterKey, Number], list[str]]] = []
        for index, candidate in enumerate(raw_candidates, 1):
            if not isinstance(candidate, dict):
                raise WorkflowValidationError(f"candidate {index} must be an object")
            updates = candidate.get("updates")
            if not isinstance(updates, dict):
                raise WorkflowValidationError(f"candidate {index} has no updates object")
            label = str(candidate.get("label") or f"candidate_{index:03d}")
            try:
                canonical, requested_keys = canonicalize_updates(updates)
            except (TypeError, ValueError) as exc:
                raise WorkflowValidationError(f"candidate {index}: {exc}") from exc
            prepared.append((index, label, updates, canonical, requested_keys))
        total = len(prepared)
        needs_component = include_geometry_constraints or any(
            "CFturboDesign_RadialImpeller" in parent
            for _index, _label, _updates, canonical, _keys in prepared
            for parent, _tag in canonical
        )
        component: dict[str, object] | None = None
        if needs_component:
            try:
                component = self.codec.resolve_batch_component(input_copy)
            except ValueError as exc:
                raise WorkflowValidationError(
                    f"cannot address the CFturbo impeller component for this batch evaluation: {exc}"
                ) from exc

        rows: list[dict[str, Any]] = []

        def write_outputs(*, complete: bool) -> dict[str, Path]:
            return _write_candidate_outputs(work, rows, total, complete=complete)

        def attach_batch_files(files: dict[str, Path]) -> None:
            for role, key in (
                ("batch.summary.json", "summary_json"),
                ("batch.summary.csv", "summary_csv"),
                ("batch.checkpoint.json", "checkpoint"),
            ):
                self.jobs.attach_artifact(job_id, self.artifacts.put_file(files[key], role))

        try:
            for position, (index, label, updates, canonical, requested_keys) in enumerate(prepared):
                if self.jobs.cancellation_requested(job_id):
                    raise JobCancelled(f"candidate evaluation cancelled before candidate {index}")
                self.jobs.update_job(
                    job_id,
                    stage=f"evaluating_candidate_{index}_of_{total}",
                    progress=min(0.95, 0.05 + 0.9 * position / total),
                    progress_message=f"Evaluating candidate {index}/{total}: {label}",
                    next_poll_ms=1000,
                )
                drain_grace_s = 60.0 if position < total - 1 else 0.0
                try:
                    row = self._evaluate_candidate_point(
                        job_id=job_id,
                        index=index,
                        label=label,
                        work=work,
                        input_copy=input_copy,
                        updates=updates,
                        canonical=canonical,
                        requested_keys=requested_keys,
                        component=component,
                        version=version,
                        include_performance_1d=include_performance_1d,
                        include_geometry_constraints=include_geometry_constraints,
                        timeout_s=timeout_s,
                        drain_grace_s=drain_grace_s,
                    )
                    if parent_design_id is not None:
                        record = self.designs.record_candidate(
                            parent_design_id=parent_design_id,
                            output_cft=Path(str(row["output_cft"])),
                            job_id=job_id,
                            candidate_index=index,
                            candidate_label=label,
                            requested=row["requested"],
                            realized=row["realized"],
                            adjusted=row["adjusted"],
                            geometry_diff=row["geometry_diff"],
                            mode_consistency=row["mode_consistency"],
                            cf_turbo_hints=row["cf_turbo_hints"],
                            performance_1d=row["performance_1d"],
                            geometry_constraints=row["geometry_constraints"],
                            manual_unlock=row.get("manual_unlock"),
                        )
                        row["design_id"] = record.id
                except WorkflowValidationError as exc:
                    row = {
                        "index": index,
                        "label": label,
                        "status": "failed",
                        "error": exc.message,
                        "requested": {key: float(updates[key]) for key in requested_keys},
                        "realized": None,
                        "adjusted": None,
                        "output_cft": None,
                        "result_file": None,
                        "performance_file": None,
                        "performance_1d": None,
                        "geometry_constraints": None,
                        "design_id": None,
                        "manual_unlock": None,
                    }
                rows.append(row)
                self._attach_candidate_artifacts(job_id, index, row, work)
                write_outputs(complete=False)
                performance = row.get("performance_1d")
                design_point = performance.get("design_point") if isinstance(performance, dict) else None
                efficiency = design_point.get("efficiency_pct") if isinstance(design_point, dict) else None
                suffix = f", eta_pct={efficiency:.6g}" if isinstance(efficiency, (int, float)) else ""
                self.jobs.update_job(
                    job_id,
                    progress=min(0.95, 0.05 + 0.9 * (position + 1) / total),
                    progress_message=f"Candidate {index}/{total} {row['status']}{suffix}",
                    next_poll_ms=1000,
                )
            files = write_outputs(complete=True)
            attach_batch_files(files)
        except JobCancelled:
            files = write_outputs(complete=False)
            attach_batch_files(files)
            raise

        succeeded_count = sum(1 for row in rows if row.get("status") == "ok")
        return {
            "source_cft": str(source),
            "parent_design_id": parent_design_id,
            "evidence_level": "1D",
            "candidate_count": total,
            "completed_count": len(rows),
            "succeeded_count": succeeded_count,
            "failed_count": len(rows) - succeeded_count,
            "partial": False,
            "results": rows,
            "checkpoint_file": str(files["checkpoint"]),
            "summary_json": str(files["summary_json"]),
            "summary_csv": str(files["summary_csv"]),
            "design_ids": [row["design_id"] for row in rows if row.get("design_id")],
        }

    def execute_export(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.require_job(job_id)
        source = Path(job.payload["source_cft"])
        timeout_s = float(job.payload.get("timeout_s", 240))
        work = self._work_dir(job_id)
        input_copy = work / "input.cft"
        shutil.copyfile(source, input_copy)
        expected_source = job.payload.get("source_cft_sha256")
        if expected_source is not None and self.platform.sha256_file(input_copy) != expected_source:
            raise WorkflowValidationError("source .cft changed after this export was submitted")
        source_artifact = self.artifacts.put_file(input_copy, "input.source.cft")
        self.jobs.attach_artifact(job_id, source_artifact)
        self.jobs.update_job(
            job_id,
            stage="dispatching_cfturbo",
            progress=0.05,
            progress_message="Waiting for interactive Windows Terminal worker",
            next_poll_ms=1000,
        )
        response = self.terminal.execute(
            "cfturbo.export",
            {
                "working_dir": str(work),
                "project_file": "input.cft",
                "log_file": "cf-turbo-export-cli.log",
                "stdout_file": "cf-turbo-export.stdout.log",
                "stderr_file": "cf-turbo-export.stderr.log",
            },
            timeout_s=timeout_s,
            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
        )
        if response.get("status") == "timeout":
            raise WorkflowValidationError(str(response.get("error") or "CFturbo export timed out"))
        self.jobs.update_job(
            job_id,
            stage="validating_export",
            progress=0.85,
            progress_message="Checking export success marker and generated files",
        )
        spro = work / "input.spro"
        sdsp = work / "input.sdsp"
        stl_files = sorted(work.glob("input_*.stl"))
        success_marker = False
        for name in ("cf-turbo-export-cli.log", "cf-turbo-export.stdout.log", "input.log"):
            candidate = work / name
            if candidate.is_file():
                text = candidate.read_text(encoding="utf-8", errors="replace")
                if "Export completed successfully!" in text:
                    success_marker = True
                    break
        if not success_marker:
            raise WorkflowValidationError("CFturbo export success marker not found in logs")
        if not spro.is_file() or spro.stat().st_size == 0:
            raise WorkflowValidationError("Simerics .spro was not exported")
        if not sdsp.is_file() or sdsp.stat().st_size == 0 or not stl_files:
            raise WorkflowValidationError("CFturbo export is incomplete: .sdsp or STL files are missing")
        try:
            self.platform.validate_sdsp(sdsp)
        except (OSError, ValueError) as exc:
            raise WorkflowValidationError(str(exc)) from exc
        if any(stl.stat().st_size == 0 for stl in stl_files):
            raise WorkflowValidationError("CFturbo export contains an empty STL file")
        try:
            exported = self.platform.inspect_spro(spro)
        except (OSError, ValueError) as exc:
            raise WorkflowValidationError(f"exported .spro cannot be inspected: {exc}") from exc
        if (
            exported["mesh_state"] != "needs_gui_first_mesh"
            or exported["missing_stls"]
            or exported["invalid_references"]
            or exported["stl_count"] < 1
        ):
            raise WorkflowValidationError("exported .spro is not a complete fresh GUI-mesh-ready export")
        try:
            input_project = self.codec.parse_project_values(input_copy)
        except ValueError as exc:
            raise WorkflowValidationError(f"cannot parse CFturbo project for export component summary: {exc}") from exc
        component_summary = _export_component_summary(input_project, exported.get("stl_files"))
        artifacts = [self.artifacts.put_file(spro, "simerics.spro"), self.artifacts.put_file(sdsp, "simerics.sdsp")]
        for index, stl in enumerate(stl_files, 1):
            artifacts.append(self.artifacts.put_file(stl, f"simerics.stl.{index:02d}"))
        for artifact in artifacts:
            self.jobs.attach_artifact(job_id, artifact)
        design_id = job.payload.get("design_id")
        design_origin: dict[str, Any] | None = None
        provenance_file: str | None = None
        if design_id is not None:
            design = self.designs.require(design_id)
            geometry_sha = self.platform.geometry_digest(stl_files)
            design_origin = self.platform.write_spro_provenance(
                spro,
                {
                    "design_id": design.id,
                    "export_job_id": job_id,
                    "design_sha256": design.artifact.sha256,
                    "export_spro_sha256": exported["sha256"],
                    "geometry_sha256": geometry_sha,
                    "stl_count": len(stl_files),
                },
            )
            provenance_path = self.platform.spro_provenance_path(spro)
            provenance_file = str(provenance_path)
            self.jobs.attach_artifact(
                job_id,
                self.artifacts.put_file(provenance_path, "export.provenance.json"),
            )
            self.designs.record_link(
                design.id,
                "export",
                job_id=job_id,
                artifact_sha256=str(exported["sha256"]),
                details={
                    "export_job_id": job_id,
                    "export_dir": str(work),
                    "spro": str(spro),
                    "sdsp": str(sdsp),
                    "stl_count": len(stl_files),
                    "geometry_sha256": geometry_sha,
                    "exported_components": component_summary["exported_components"],
                    "missing_components": component_summary["missing_components"],
                    "is_full_machine": component_summary["is_full_machine"],
                    "design_origin": {key: value for key, value in design_origin.items() if key != "schema_version"},
                },
            )
        return {
            "source_cft": str(source),
            "export_dir": str(work),
            "spro": str(spro),
            "sdsp": str(sdsp),
            "stl_count": len(stl_files),
            "stl_bytes": sum(item.stat().st_size for item in stl_files),
            "spro_bytes": spro.stat().st_size,
            "export_completed_marker": True,
            "terminal_duration_ms": response.get("duration_ms"),
            "process_exit_code_is_diagnostic_only": response.get("returncode"),
            "design_id": design_id,
            "export_job_id": job_id,
            "design_origin": design_origin,
            "provenance_file": provenance_file,
            "exported_components": component_summary["exported_components"],
            "missing_components": component_summary["missing_components"],
            "is_full_machine": component_summary["is_full_machine"],
            "component_summary": component_summary,
        }
