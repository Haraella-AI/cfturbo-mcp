"""Parse Simerics .out / *_integrals.txt without trusting process exit codes."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

METRIC_COLUMNS = {
    "H_m": "userdef.H", "eff_tt": "userdef.Eff_tt", "torque_Nm": "userdef.Torque2",
    "power_W": "userdef.PC2", "q_m3s": "userdef.v", "m_outlet_kg_s": "userdef.m",
    "mass_imbalance_1": "userdef.mImbalance1", "mass_imbalance_2": "userdef.mImbalance2",
    "mass_imbalance_3": "userdef.mImbalance3", "DPtt_Pa": "userdef.DPtt",
}
RESIDUAL_KEYS = {
    "Flow:V": "res_flow_v", "Flow:P": "res_flow_p", "Turbulence:tke": "res_tke",
    "Turbulence:ted": "res_ted", "Cavitation:Fvap": "res_fvap",
}
MASS_IMBALANCE_KEYS = ("mass_imbalance_1", "mass_imbalance_2", "mass_imbalance_3")
MASS_BALANCE_LIMIT = 0.01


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
    finished = re.search(r"Steady simulation total time\s+([0-9.]+)\s*sec\s*x\s*([0-9.]+)\s*\(CPU:\s*([0-9.]+)\s*sec\)", text)
    errors = [line.strip() for line in lines if re.search(r"\b(FATAL|ERROR)\b", line)]
    warnings = [line.strip() for line in lines if re.search(r"\bWARNING\b", line)]
    return {
        "solver_banner": version_match.group(1).strip() if version_match else None,
        "cells": int(cells.group(1)) if cells else None, "faces": int(cells.group(2)) if cells else None,
        "iterations": iterations, "iteration_count": len(iterations),
        "first_iteration": iterations[0] if iterations else None, "last_iteration": iterations[-1] if iterations else None,
        "completed_marker": bool(finished), "wall_seconds_reported": float(finished.group(1)) if finished else None,
        "solver_threads_factor": float(finished.group(2)) if finished else None,
        "cpu_seconds_reported": float(finished.group(3)) if finished else None,
        "last_residuals": residuals_by_iteration.get(iterations[-1], {}) if iterations else {},
        "first_residuals": residuals_by_iteration.get(iterations[0], {}) if iterations else {},
        "errors": errors, "warnings": warnings,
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
    return {"columns": len(header), "data_rows": len(parsed_rows), "last": last_metrics, "rows": parsed_rows}


def assess_run(out_path: Path, integrals_path: Path, stderr_path: Path | None, requested_iterations: int) -> dict[str, Any]:
    out = parse_out(out_path)
    integrals = parse_integrals(integrals_path)
    stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace").strip() if stderr_path and stderr_path.is_file() else ""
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
    mass_balance_ok = all(
        value is not None and abs(value) <= MASS_BALANCE_LIMIT
        for value in mass_imbalances.values()
    )
    flags: list[str] = []
    if (out["last_iteration"] or 0) < 50:
        flags.append("too_few_iterations_for_performance")
    eff = last.get("eff_tt")
    if eff is None:
        flags.append("efficiency_unavailable")
    elif eff < 0 or eff > 1:
        flags.append("efficiency_outside_zero_to_one")
    if any(value is None for value in mass_imbalances.values()):
        flags.append("mass_imbalance_unavailable")
    if any(value is not None and abs(value) > MASS_BALANCE_LIMIT for value in mass_imbalances.values()):
        flags.append("mass_imbalance_above_one_percent")
    too_few = (out["last_iteration"] or 0) < 50
    if too_few:
        convergence_status = "smoke_only_not_converged"
    elif out["last_iteration"] is not None and out["last_iteration"] < requested_iterations:
        convergence_status = "stopped_before_limit_requires_stability_review"
    else:
        convergence_status = "iteration_limit_reached_not_convergence_certified"
    mechanical_ok = not issues
    return {
        "mechanical_ok": mechanical_ok, "issues": issues, "warnings": out["warnings"],
        "completed_marker": out["completed_marker"], "requested_iterations": requested_iterations,
        "iteration_count": out["iteration_count"], "first_iteration": out["first_iteration"],
        "last_iteration": out["last_iteration"], "stopped_before_limit": out["last_iteration"] < requested_iterations if out["last_iteration"] is not None else False,
        "solver": out["solver_banner"], "cells": out["cells"], "faces": out["faces"],
        "integrals_columns": integrals["columns"], "integrals_rows": integrals["data_rows"],
        "metrics_last": last, "residuals_first": out["first_residuals"], "residuals_last": out["last_residuals"],
        "wall_seconds_reported": out["wall_seconds_reported"], "cpu_seconds_reported": out["cpu_seconds_reported"],
        "solver_errors": out["errors"], "stderr_bytes": len(stderr_text.encode("utf-8")),
        "convergence_status": "mechanically_invalid" if not mechanical_ok else convergence_status,
        "quality_flags": flags, "engineering_performance_claim": "not_authorized",
        "mass_balance_ok": mechanical_ok and mass_balance_ok,
        "mass_imbalances": mass_imbalances,
    }


def analyze_history(
    out_path: Path, integrals_path: Path, stderr_path: Path | None,
    requested_iterations: int, *, recent_window: int = 20,
) -> dict[str, Any]:
    """Assess tail stability and mass conservation without certifying performance."""
    import statistics

    assessment = assess_run(out_path, integrals_path, stderr_path, requested_iterations)
    out = parse_out(out_path)
    integrals = parse_integrals(integrals_path)
    window = max(2, min(recent_window, len(integrals["rows"])))
    tail = integrals["rows"][-window:]
    stability_columns = {
        "H_m": ("userdef.H", 0.05), "eff_tt": ("userdef.Eff_tt", 0.05),
        "torque_Nm": ("userdef.Torque2", 0.05), "power_W": ("userdef.PC2", 0.05),
    }
    stability: dict[str, dict[str, float | None]] = {}
    for metric, (column, threshold_percent) in stability_columns.items():
        values = [_number(row.get(column, "")) for row in tail]
        numeric = [value for value in values if value is not None]
        if len(numeric) != window:
            stability[metric] = {"mean": None, "std": None, "relative_std_percent": None, "threshold_percent": threshold_percent}
            continue
        mean = statistics.mean(numeric)
        std = statistics.stdev(numeric)
        relative = abs(std / mean) * 100.0 if mean != 0 else None
        stability[metric] = {
            "mean": mean, "std": std, "relative_std_percent": relative, "threshold_percent": threshold_percent,
            "min": min(numeric), "max": max(numeric),
        }
    stability_ok = all(
        item["relative_std_percent"] is not None and item["relative_std_percent"] <= item["threshold_percent"]
        for item in stability.values()
    )
    imbalances = assessment["mass_imbalances"]
    imbalance_2 = imbalances.get("mass_imbalance_2")
    mass_balance_ok = bool(assessment["mechanical_ok"] and assessment["mass_balance_ok"])
    if not assessment["mechanical_ok"]:
        status = "mechanically_invalid"
        claim = "not_authorized"
    elif (out["last_iteration"] or 0) < 50:
        status = "smoke_only_not_converged"
        claim = "not_authorized"
    elif "efficiency_outside_zero_to_one" in assessment["quality_flags"]:
        status = "quality_metrics_invalid"
        claim = "not_authorized"
    elif not stability_ok:
        status = "unstable_tail"
        claim = "not_authorized"
    elif assessment["stopped_before_limit"] and mass_balance_ok:
        status = "stable_early_stop_candidate"
        claim = "requires_engineering_review"
    elif mass_balance_ok:
        status = "stable_at_iteration_limit"
        claim = "requires_engineering_review"
    else:
        status = "stable_core_mass_balance_unresolved"
        claim = "not_authorized"
    return {
        "job_id": None, "mechanical_ok": assessment["mechanical_ok"],
        "iterations": out["last_iteration"], "stage_iteration_count": out["iteration_count"],
        "first_iteration": out["first_iteration"],
        "last_iteration": out["last_iteration"], "requested_iterations": requested_iterations,
        "stopped_before_limit": assessment["stopped_before_limit"],
        "recent_window": window, "stability": stability, "stability_ok": stability_ok,
        "mass_balance_ok": mass_balance_ok,
        "last_mass_imbalance_2": imbalance_2, "last_mass_imbalances": imbalances,
        "residuals_first": out["first_residuals"], "residuals_last": out["last_residuals"],
        "warnings": assessment["warnings"], "issues": assessment["issues"],
        "quality_flags": assessment["quality_flags"], "convergence_status": status,
        "engineering_performance_claim": claim,
        "interpretation": "Tail stability and mass balance are engineering review evidence, not a substitute for mesh-independence or experimental validation.",
    }


def analyze_history_chain(stage_results: list[dict[str, Any]], *, recent_window: int = 20) -> dict[str, Any]:
    """Merge root solve and successive .sres continuation stages by real iteration numbers."""
    import statistics

    if not stage_results:
        raise ValueError("at least one stage result is required")
    all_rows: list[dict[str, Any]] = []
    stage_summaries: list[dict[str, Any]] = []
    issues: list[str] = []
    warnings: list[str] = []
    expected_first: int | None = None
    root_out: dict[str, Any] | None = None
    last_out: dict[str, Any] | None = None
    last_assessment: dict[str, Any] | None = None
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
        for iteration, row in zip(out["iterations"], integrals["rows"]):
            all_rows.append({"iteration": iteration, **row})
        stage_summaries.append({
            "job_id": result.get("job_id"), "operation": result.get("operation"),
            "first_iteration": first, "last_iteration": last, "iteration_count": len(out["iterations"]),
            "requested_iterations": requested, "mechanical_ok": assessment["mechanical_ok"],
            "issues": assessment["issues"],
        })
        expected_first = (last + 1) if last is not None else expected_first
    assert root_out is not None and last_out is not None and last_assessment is not None
    window = max(2, min(recent_window, len(all_rows)))
    tail = all_rows[-window:]
    stability_columns = {
        "H_m": ("userdef.H", 0.05), "eff_tt": ("userdef.Eff_tt", 0.05),
        "torque_Nm": ("userdef.Torque2", 0.05), "power_W": ("userdef.PC2", 0.05),
    }
    stability: dict[str, dict[str, float | None]] = {}
    for metric, (column, threshold_percent) in stability_columns.items():
        numeric = [_number(str(row.get(column, ""))) for row in tail]
        if any(value is None for value in numeric):
            stability[metric] = {"mean": None, "std": None, "relative_std_percent": None, "threshold_percent": threshold_percent}
            continue
        values = [value for value in numeric if value is not None]
        mean = statistics.mean(values)
        std = statistics.stdev(values)
        stability[metric] = {
            "mean": mean, "std": std, "relative_std_percent": abs(std / mean) * 100.0 if mean != 0 else None,
            "threshold_percent": threshold_percent, "min": min(values), "max": max(values),
        }
    stability_ok = all(
        item["relative_std_percent"] is not None and item["relative_std_percent"] <= item["threshold_percent"]
        for item in stability.values()
    )
    total_iterations = last_out["last_iteration"] or 0
    requested_total = int(stage_results[-1].get("requested_iterations") or total_iterations)
    last_metrics = last_assessment["metrics_last"]
    imbalances = last_assessment["mass_imbalances"]
    mass_balance_ok = bool(not issues and last_assessment["mass_balance_ok"])
    flags: list[str] = []
    if total_iterations < 50:
        flags.append("too_few_iterations_for_performance")
    eff = last_metrics.get("eff_tt")
    eff_invalid = eff is None or eff < 0 or eff > 1
    if eff is None:
        flags.append("efficiency_unavailable")
    elif eff < 0 or eff > 1:
        flags.append("efficiency_outside_zero_to_one")
    if any(value is None for value in imbalances.values()):
        flags.append("mass_imbalance_unavailable")
    if any(value is not None and abs(value) > MASS_BALANCE_LIMIT for value in imbalances.values()):
        flags.append("mass_imbalance_above_one_percent")
    if issues:
        status, claim = "mechanically_invalid", "not_authorized"
    elif total_iterations < 50:
        status, claim = "smoke_only_not_converged", "not_authorized"
    elif eff_invalid:
        status, claim = "quality_metrics_invalid", "not_authorized"
    elif not stability_ok:
        status, claim = "unstable_tail", "not_authorized"
    elif total_iterations < requested_total and mass_balance_ok:
        status, claim = "stable_early_stop_candidate", "requires_engineering_review"
    elif mass_balance_ok:
        status, claim = "stable_at_iteration_limit", "requires_engineering_review"
    else:
        status, claim = "stable_core_mass_balance_unresolved", "not_authorized"
    return {
        "mechanical_ok": not issues, "issues": issues, "warnings": list(dict.fromkeys(warnings)),
        "stage_count": len(stage_results), "stages": stage_summaries,
        "iterations": total_iterations, "first_iteration": root_out["first_iteration"],
        "last_iteration": total_iterations, "stage_rows_merged": len(all_rows),
        "requested_iterations": requested_total, "stopped_before_limit": total_iterations < requested_total,
        "recent_window": window, "stability": stability, "stability_ok": stability_ok,
        "mass_balance_ok": mass_balance_ok, "mass_imbalances": imbalances,
        "last_mass_imbalance_2": imbalances.get("mass_imbalance_2"),
        "residuals_first": root_out["first_residuals"], "residuals_last": last_out["last_residuals"],
        "last_metrics": last_metrics, "quality_flags": flags,
        "convergence_status": status, "engineering_performance_claim": claim,
        "interpretation": "Merged root+continuation history assesses the final tail across stages. A stable early-stop is still a review candidate, not automatic engineering certification.",
    }
