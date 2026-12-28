"""Parse Simerics outputs into facts and deterministic statistics only.

This module does not decide whether a run is converged, engineering-grade, or
authorized for a performance claim. Thresholds and interpretation belong to
the calling model.
"""

from __future__ import annotations

import hashlib
import math
import re
import statistics
from pathlib import Path
from typing import Any

from cfturbo_mcp.modules.simerics.models import RunAssessment

METRIC_COLUMNS = {
    "H_m": "userdef.H",
    "eff_tt": "userdef.Eff_tt",
    "torque_Nm": "userdef.Torque2",
    "power_W": "userdef.PC2",
    "q_m3s": "userdef.v",
    "m_outlet_kg_s": "userdef.m",
    "mass_imbalance_1": "userdef.mImbalance1",
    "mass_imbalance_2": "userdef.mImbalance2",
    "mass_imbalance_3": "userdef.mImbalance3",
    "DPtt_Pa": "userdef.DPtt",
}
RESIDUAL_KEYS = {
    "Flow:V": "res_flow_v",
    "Flow:P": "res_flow_p",
    "Turbulence:tke": "res_tke",
    "Turbulence:ted": "res_ted",
    "Cavitation:Fvap": "res_fvap",
}
MASS_IMBALANCE_KEYS = ("mass_imbalance_1", "mass_imbalance_2", "mass_imbalance_3")
STABILITY_COLUMNS = {
    "H_m": "userdef.H",
    "eff_tt": "userdef.Eff_tt",
    "torque_Nm": "userdef.Torque2",
    "power_W": "userdef.PC2",
}

MAX_DIAGNOSTIC_LINES = 100


def _number(raw: str) -> float | None:
    try:
        value = float(raw)
        return value if math.isfinite(value) else None
    except ValueError:
        return None


def parse_out(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    version_match = re.search(r"Running:\s*(.+)", text)
    cells = re.search(r"Total cells number:\s*(\d+),\s*total faces number:\s*(\d+)", text)
    iterations = [int(value) for value in re.findall(r"=== Iteration #(\d+)", text)]
    residuals_by_iteration: dict[int, dict[str, float]] = {}
    current_iteration: int | None = None
    for line in lines:
        match = re.search(r"=== Iteration #(\d+)", line)
        if match:
            current_iteration = int(match.group(1))
            residuals_by_iteration[current_iteration] = {}
            continue
        if current_iteration is not None:
            for prefix, key in RESIDUAL_KEYS.items():
                m = re.search(rf":{re.escape(prefix)}:[^)]+\):\s*Residual:\s*([-+0-9.eE]+)", line)
                if m:
                    value = _number(m.group(1))
                    if value is not None:
                        residuals_by_iteration[current_iteration][key] = value
    finished = re.search(
        r"Steady simulation total time\s+([0-9.]+)\s*sec\s*x\s*([0-9.]+)\s*\(CPU:\s*([0-9.]+)\s*sec\)", text
    )
    errors = [line.strip() for line in lines if re.search(r"\b(FATAL|ERROR)\b", line)]
    warnings = [line.strip() for line in lines if re.search(r"\bWARNING\b", line)]
    return {
        "solver_banner": version_match.group(1).strip() if version_match else None,
        "cells": int(cells.group(1)) if cells else None,
        "faces": int(cells.group(2)) if cells else None,
        "iterations": iterations,
        "iteration_count": len(iterations),
        "first_iteration": iterations[0] if iterations else None,
        "last_iteration": iterations[-1] if iterations else None,
        "completed_marker": bool(finished),
        "wall_seconds_reported": float(finished.group(1)) if finished else None,
        "solver_threads_factor": float(finished.group(2)) if finished else None,
        "cpu_seconds_reported": float(finished.group(3)) if finished else None,
        "last_residuals": residuals_by_iteration.get(iterations[-1], {}) if iterations else {},
        "first_residuals": residuals_by_iteration.get(iterations[0], {}) if iterations else {},
        "residuals_by_iteration": residuals_by_iteration,
        "errors": errors,
        "warnings": warnings,
    }


def parse_integrals(path: Path) -> dict[str, Any]:
    raw_lines = [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    if not raw_lines:
        raise ValueError("integrals table is empty")
    header = raw_lines[0].split("\t")
    rows = [line.split("\t") for line in raw_lines[1:]]
    parsed_rows = []
    for index, row in enumerate(rows, 1):
        if len(row) != len(header):
            raise ValueError(f"integrals row {index} has {len(row)} columns, expected {len(header)}")
        parsed_rows.append(dict(zip(header, row, strict=True)))
    last = parsed_rows[-1] if parsed_rows else {}
    last_metrics = {name: _number(last.get(column, "")) for name, column in METRIC_COLUMNS.items()}
    return {
        "columns": len(header),
        "column_names": header,
        "data_rows": len(parsed_rows),
        "last": last_metrics,
        "rows": parsed_rows,
    }


def assess_run(
    out_path: Path, integrals_path: Path, stderr_path: Path | None, requested_iterations: int
) -> RunAssessment:
    """Mechanical integrity + raw parsed output. No convergence verdict or thresholds."""
    out = parse_out(out_path)
    integrals = parse_integrals(integrals_path)
    stderr_text = (
        stderr_path.read_text(encoding="utf-8", errors="replace").strip()
        if stderr_path and stderr_path.is_file()
        else ""
    )
    stderr_lines = [line.strip() for line in stderr_text.splitlines() if line.strip()]
    issues: list[str] = []
    if out["errors"]:
        issues.append("solver output contains FATAL/ERROR")
    if stderr_lines:
        issues.append("solver stderr is not empty")
    if not out["completed_marker"]:
        issues.append("normal steady completion marker missing")
    if out["iteration_count"] < 1:
        issues.append("no iterations recorded")
    if out["iteration_count"] != integrals["data_rows"]:
        issues.append(f"iteration count {out['iteration_count']} != integrals rows {integrals['data_rows']}")
    if out["last_iteration"] is not None and out["last_iteration"] > requested_iterations:
        issues.append("solver exceeded requested iteration limit")
    last = integrals["last"]
    mass_imbalances = {key: last.get(key) for key in MASS_IMBALANCE_KEYS}
    return {
        "mechanical_ok": not issues,
        "issues": issues,
        "warnings": out["warnings"],
        "completed_marker": out["completed_marker"],
        "requested_iterations": requested_iterations,
        "iteration_count": out["iteration_count"],
        "first_iteration": out["first_iteration"],
        "last_iteration": out["last_iteration"],
        "stopped_before_limit": out["last_iteration"] < requested_iterations
        if out["last_iteration"] is not None
        else False,
        "solver": out["solver_banner"],
        "cells": out["cells"],
        "faces": out["faces"],
        "integrals_columns": integrals["columns"],
        "integrals_rows": integrals["data_rows"],
        "metrics_last": last,
        "mass_imbalances": mass_imbalances,
        "residuals_first": out["first_residuals"],
        "residuals_last": out["last_residuals"],
        "wall_seconds_reported": out["wall_seconds_reported"],
        "cpu_seconds_reported": out["cpu_seconds_reported"],
        "solver_errors": out["errors"],
        "stderr_bytes": len(stderr_text.encode("utf-8")),
    }


def _tail_statistics(rows: list[dict[str, Any]], recent_window: int) -> tuple[int, dict[str, dict[str, float | None]]]:
    if not rows:
        raise ValueError("at least one result row is required for tail statistics")
    window = max(1, min(recent_window, len(rows)))
    tail = rows[-window:]
    result: dict[str, dict[str, float | None]] = {}
    for metric, column in STABILITY_COLUMNS.items():
        numeric = [_number(str(row.get(column, ""))) for row in tail]
        if any(value is None for value in numeric):
            result[metric] = {"mean": None, "std": None, "relative_std_percent": None, "min": None, "max": None}
            continue
        values = [value for value in numeric if value is not None]
        mean = statistics.mean(values)
        std = statistics.stdev(values) if len(values) >= 2 else None
        result[metric] = {
            "mean": mean,
            "std": std,
            "relative_std_percent": abs(std / mean) * 100.0 if std is not None and mean != 0 else None,
            "min": min(values),
            "max": max(values),
        }
    return window, result


def analyze_history(
    out_path: Path,
    integrals_path: Path,
    stderr_path: Path | None,
    requested_iterations: int,
    *,
    recent_window: int = 20,
) -> dict[str, Any]:
    """Raw stage measurements + tail statistics. The model decides what they mean."""
    assessment = assess_run(out_path, integrals_path, stderr_path, requested_iterations)
    out = parse_out(out_path)
    integrals = parse_integrals(integrals_path)
    window, stability = _tail_statistics(integrals["rows"], recent_window)
    return {
        "mechanical_ok": assessment["mechanical_ok"],
        "issues": assessment["issues"],
        "warnings": assessment["warnings"],
        "iterations": out["last_iteration"],
        "stage_iteration_count": out["iteration_count"],
        "first_iteration": out["first_iteration"],
        "last_iteration": out["last_iteration"],
        "requested_iterations": requested_iterations,
        "stopped_before_limit": assessment["stopped_before_limit"],
        "recent_window": window,
        "stability": stability,
        "mass_imbalances": assessment["mass_imbalances"],
        "metrics_last": assessment["metrics_last"],
        "residuals_first": out["first_residuals"],
        "residuals_last": out["last_residuals"],
        "wall_seconds_reported": assessment["wall_seconds_reported"],
        "cpu_seconds_reported": assessment["cpu_seconds_reported"],
    }


def _file_fact(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "path": str(path),
        "exists": True,
        "bytes": path.stat().st_size,
        "sha256": digest.hexdigest(),
    }


def inspect_result_files(
    out_path: Path,
    *,
    integrals_path: Path | None,
    stderr_path: Path | None,
    requested_iterations: int | None = None,
    recent_window: int = 20,
) -> dict[str, Any]:
    """Read-only inspection of existing Simerics files without a job record.

    Missing/unparsable companion files are reported as facts. No threshold or
    engineering-quality verdict is produced; mechanical_ok only means that the
    observed artifacts passed the listed mechanical consistency checks.
    """
    issues: list[str] = []
    try:
        out = parse_out(out_path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read Simerics .out file: {exc}") from exc
    integrals: dict[str, Any] | None = None
    if integrals_path is not None and integrals_path.is_file():
        try:
            integrals = parse_integrals(integrals_path)
        except (OSError, ValueError) as exc:
            issues.append(f"integrals table could not be parsed: {exc}")
    else:
        issues.append("integrals table not found")

    stderr_text: str | None = None
    stderr_lines: list[str] = []
    if stderr_path is not None and stderr_path.is_file():
        stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
        stderr_lines = [line.strip() for line in stderr_text.splitlines() if line.strip()]
        if stderr_lines:
            issues.append("solver stderr is not empty")
    if out["errors"]:
        issues.append("solver output contains FATAL/ERROR")
    if not out["completed_marker"]:
        issues.append("normal steady completion marker missing")
    if out["iteration_count"] < 1:
        issues.append("no iterations recorded")
    iterations_contiguous = False
    if out["iterations"]:
        iterations_contiguous = out["iterations"] == list(
            range(out["iterations"][0], out["iterations"][0] + len(out["iterations"]))
        )
        if not iterations_contiguous:
            issues.append("iteration sequence has gaps or duplicates")
    if integrals is not None:
        if out["iteration_count"] != integrals["data_rows"]:
            issues.append(f"iteration count {out['iteration_count']} != integrals rows {integrals['data_rows']}")
    if (
        requested_iterations is not None
        and out["last_iteration"] is not None
        and out["last_iteration"] > requested_iterations
    ):
        issues.append("solver exceeded requested iteration limit")

    stability: dict[str, Any] | None = None
    actual_window: int | None = None
    if integrals is not None and integrals["rows"]:
        actual_window, stability = _tail_statistics(integrals["rows"], recent_window)
    metrics_last: dict[str, Any] | None = None
    mass_imbalances: dict[str, Any] | None = None
    if integrals is not None:
        metrics_last = integrals["last"]
        mass_imbalances = {key: metrics_last.get(key) for key in MASS_IMBALANCE_KEYS}
    warning_lines = list(out["warnings"])
    error_lines = list(out["errors"])
    return {
        "inputs": {
            "out": _file_fact(out_path),
            "integrals": _file_fact(integrals_path),
            "stderr": _file_fact(stderr_path),
            "requested_iterations": requested_iterations,
        },
        "mechanical_ok": not issues,
        "issues": issues,
        "completed_marker": out["completed_marker"],
        "iteration_count": out["iteration_count"],
        "first_iteration": out["first_iteration"],
        "last_iteration": out["last_iteration"],
        "iterations_contiguous": iterations_contiguous,
        "integrals_rows": integrals["data_rows"] if integrals is not None else None,
        "integrals_columns": integrals["columns"] if integrals is not None else None,
        "requested_iterations": requested_iterations,
        "stopped_before_limit": (
            out["last_iteration"] < requested_iterations
            if requested_iterations is not None and out["last_iteration"] is not None
            else None
        ),
        "solver": out["solver_banner"],
        "cells": out["cells"],
        "faces": out["faces"],
        "metrics_last": metrics_last,
        "mass_imbalances": mass_imbalances,
        "residuals_first": out["first_residuals"],
        "residuals_last": out["last_residuals"],
        "wall_seconds_reported": out["wall_seconds_reported"],
        "cpu_seconds_reported": out["cpu_seconds_reported"],
        "solver_errors": error_lines[:MAX_DIAGNOSTIC_LINES],
        "solver_error_count": len(error_lines),
        "warnings": warning_lines[:MAX_DIAGNOSTIC_LINES],
        "warning_count": len(warning_lines),
        "warnings_truncated": len(warning_lines) > MAX_DIAGNOSTIC_LINES,
        "stderr": {
            "checked": stderr_text is not None,
            "bytes": len(stderr_text.encode("utf-8")) if stderr_text is not None else None,
            "nonempty": bool(stderr_lines) if stderr_text is not None else None,
            "line_count": len(stderr_lines) if stderr_text is not None else None,
            "lines": stderr_lines[:MAX_DIAGNOSTIC_LINES],
            "truncated": len(stderr_lines) > MAX_DIAGNOSTIC_LINES,
        },
        "recent_window": actual_window,
        "stability": stability,
    }


def build_bounded_history(
    stages: list[dict[str, Any]],
    *,
    first_n: int = 0,
    last_n: int = 0,
    iteration_start: int | None = None,
    iteration_end: int | None = None,
    max_rows: int = 100,
) -> dict[str, Any]:
    """Return a bounded, source-attributed raw iteration slice.

    Selectors form a union: first N overall, last N overall and/or inclusive
    iteration range. Rows are ordered by iteration and capped at max_rows; no
    values are averaged or interpreted as convergence.
    """
    if max_rows < 1 or max_rows > 500:
        raise ValueError("max_rows must be between 1 and 500")
    if first_n < 0 or last_n < 0:
        raise ValueError("first_n and last_n must be non-negative")
    if iteration_start is not None and iteration_end is not None and iteration_start > iteration_end:
        raise ValueError("iteration_start must be <= iteration_end")
    if not stages:
        raise ValueError("at least one result stage is required")
    collected: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    for index, stage in enumerate(stages):
        outputs = stage.get("outputs")
        if not isinstance(outputs, dict):
            raise ValueError(f"stage {index + 1} has no outputs mapping")
        out_path = Path(str(outputs.get("out") or ""))
        integrals_path = Path(str(outputs.get("integrals") or ""))
        if not out_path.is_file() or not integrals_path.is_file():
            raise ValueError(f"stage {index + 1} result files are missing")
        stderr_raw = outputs.get("stderr")
        stderr_path = Path(str(stderr_raw)) if stderr_raw else None
        if stderr_path is not None and not stderr_path.is_file():
            stderr_path = None
        out = parse_out(out_path)
        integrals = parse_integrals(integrals_path)
        if len(out["iterations"]) != len(integrals["rows"]):
            raise ValueError(
                f"stage {index + 1}: iteration count {len(out['iterations'])} "
                f"!= integrals rows {len(integrals['rows'])}"
            )
        source_id = str(stage.get("source_id") or stage.get("job_id") or f"stage_{index + 1}")
        stderr_lines: list[str] = []
        if stderr_path is not None:
            stderr_lines = [
                line.strip()
                for line in stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip()
            ]
        sources.append(
            {
                "source_id": source_id,
                "job_id": stage.get("job_id"),
                "out": _file_fact(out_path),
                "integrals": _file_fact(integrals_path),
                "stderr": _file_fact(stderr_path),
                "warning_count": len(out["warnings"]),
                "warnings": out["warnings"][:MAX_DIAGNOSTIC_LINES],
                "warnings_truncated": len(out["warnings"]) > MAX_DIAGNOSTIC_LINES,
                "solver_error_count": len(out["errors"]),
                "solver_errors": out["errors"][:MAX_DIAGNOSTIC_LINES],
                "stderr_line_count": len(stderr_lines),
                "stderr_lines": stderr_lines[:MAX_DIAGNOSTIC_LINES],
                "stderr_truncated": len(stderr_lines) > MAX_DIAGNOSTIC_LINES,
            }
        )
        for iteration, row in zip(out["iterations"], integrals["rows"], strict=True):
            metrics = {name: _number(str(row.get(column, ""))) for name, column in METRIC_COLUMNS.items()}
            collected.append(
                {
                    "iteration": int(iteration),
                    "metrics": metrics,
                    "residuals": out["residuals_by_iteration"].get(iteration, {}),
                    "source_id": source_id,
                }
            )
    collected.sort(key=lambda row: (row["iteration"], str(row["source_id"])))
    total = len(collected)
    selected_indices: set[int] = set()
    if first_n > 0:
        selected_indices.update(range(min(first_n, total)))
    if last_n > 0:
        selected_indices.update(range(max(0, total - last_n), total))
    if iteration_start is not None or iteration_end is not None:
        for position, row in enumerate(collected):
            if iteration_start is not None and row["iteration"] < iteration_start:
                continue
            if iteration_end is not None and row["iteration"] > iteration_end:
                continue
            selected_indices.add(position)
    selected = [collected[position] for position in sorted(selected_indices)]
    truncated = len(selected) > max_rows
    returned = selected[:max_rows]
    iterations = [row["iteration"] for row in collected]
    return {
        "available": {
            "row_count": total,
            "first_iteration": iterations[0] if iterations else None,
            "last_iteration": iterations[-1] if iterations else None,
            "duplicate_iterations": len(set(iterations)) != len(iterations),
            "integrals_columns": integrals["column_names"] if len(stages) == 1 else None,
        },
        "columns": {
            "metrics": dict(METRIC_COLUMNS),
            "residuals": dict(RESIDUAL_KEYS),
        },
        "selection": {
            "first_n": first_n,
            "last_n": last_n,
            "iteration_start": iteration_start,
            "iteration_end": iteration_end,
            "max_rows": max_rows,
            "requested": bool(first_n or last_n or iteration_start is not None or iteration_end is not None),
        },
        "selected_count": len(selected),
        "returned_count": len(returned),
        "truncated_by_max_rows": truncated,
        "rows": returned,
        "sources": sources,
    }


def analyze_history_chain(stage_results: list[dict[str, Any]], *, recent_window: int = 20) -> dict[str, Any]:
    """Merge explicitly supplied stages by real iteration number; report raw statistics only."""
    if not stage_results:
        raise ValueError("at least one stage result is required")
    all_rows: list[dict[str, Any]] = []
    stage_summaries: list[dict[str, Any]] = []
    issues: list[str] = []
    warnings: list[str] = []
    expected_first: int | None = None
    root_out: dict[str, Any] | None = None
    last_out: dict[str, Any] | None = None
    last_assessment: RunAssessment | None = None
    for index, result in enumerate(stage_results):
        outputs = result.get("outputs", {})
        out_path, integrals_path = Path(outputs["out"]), Path(outputs["integrals"])
        stderr_path = Path(outputs["stderr"]) if outputs.get("stderr") else None
        requested = int(result.get("requested_iterations") or result.get("last_iteration") or 0)
        assessment = assess_run(out_path, integrals_path, stderr_path, requested)
        out = parse_out(out_path)
        integrals = parse_integrals(integrals_path)
        if not assessment["mechanical_ok"]:
            issues.extend(f"stage {index + 1}: {item}" for item in assessment["issues"])
        if len(out["iterations"]) != len(integrals["rows"]):
            issues.append(f"stage {index + 1}: iteration count and integrals rows disagree")
        first, last = out["first_iteration"], out["last_iteration"]
        if expected_first is not None and first != expected_first:
            issues.append(f"stage {index + 1}: expected first iteration {expected_first}, got {first}")
        if index == 0:
            root_out = out
        last_out = out
        last_assessment = assessment
        warnings.extend(assessment["warnings"])
        for iteration, row in zip(out["iterations"], integrals["rows"], strict=True):
            all_rows.append({"iteration": iteration, **row})
        stage_summaries.append(
            {
                "job_id": result.get("job_id"),
                "operation": result.get("operation"),
                "first_iteration": first,
                "last_iteration": last,
                "iteration_count": len(out["iterations"]),
                "requested_iterations": requested,
                "mechanical_ok": assessment["mechanical_ok"],
                "issues": assessment["issues"],
            }
        )
        expected_first = (last + 1) if last is not None else expected_first
    assert root_out is not None and last_out is not None and last_assessment is not None
    window, stability = _tail_statistics(all_rows, recent_window)
    total_iterations = last_out["last_iteration"] or 0
    requested_total = int(stage_results[-1].get("requested_iterations") or total_iterations)
    return {
        "mechanical_ok": not issues,
        "issues": issues,
        "warnings": list(dict.fromkeys(warnings)),
        "stage_count": len(stage_results),
        "stages": stage_summaries,
        "iterations": total_iterations,
        "first_iteration": root_out["first_iteration"],
        "last_iteration": total_iterations,
        "stage_rows_merged": len(all_rows),
        "requested_iterations": requested_total,
        "stopped_before_limit": total_iterations < requested_total,
        "recent_window": window,
        "stability": stability,
        "mass_imbalances": last_assessment["mass_imbalances"],
        "residuals_first": root_out["first_residuals"],
        "residuals_last": last_out["last_residuals"],
        "last_metrics": last_assessment["metrics_last"],
        "wall_seconds_reported_last_stage": last_assessment["wall_seconds_reported"],
        "cpu_seconds_reported_last_stage": last_assessment["cpu_seconds_reported"],
    }
