"""NPSH screening experiment on one fixed CFturbo/Simerics pump mesh.

Only the inlet total-pressure expression is changed per point. NPSHa is
computed from absolute inlet total pressure: (pt_in - p_vap)/(rho*g).
This is a screening workflow; NPSH3 is reported only when the points pass
the same stability/mass-balance gates as steady performance runs.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

from cfturbo_mcp.adapters.simerics.case import (
    contained_path, copy_mesh_case, inspect_spro, sha256_file, sole_sgrd_include,
)
from cfturbo_mcp.adapters.simerics.results import analyze_history_chain, assess_run
from cfturbo_mcp.adapters.simerics.runner import SimericsRunner
from cfturbo_mcp.adapters.storage.artifacts import ArtifactStore
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import JobCancelled, SimericsRunError
from cfturbo_mcp.domain.jobs import JobRecord
from cfturbo_mcp.jobs.service import JobService


def normalize_npsha(values: list[float]) -> list[float]:
    if not values or len(values) > 16:
        raise SimericsRunError("npsha_values_m must contain 1 to 16 points")
    clean = []
    for raw in values:
        value = float(raw)
        if not math.isfinite(value) or value <= 0:
            raise SimericsRunError("NPSHa values must be finite and greater than zero")
        clean.append(value)
    if len(set(clean)) != len(clean):
        raise SimericsRunError("duplicate NPSHa points are not allowed")
    return sorted(clean, reverse=True)


def npsh_screening(points: list[dict[str, Any]], reference_head: float | None) -> dict[str, Any]:
    """Locate a 3% head-drop bracket only for stable, mechanically valid points."""
    if not points or reference_head is None or reference_head <= 0:
        return {"status": "not_assessed", "engineering_performance_claim": "not_authorized"}
    for point in points:
        head = point["metrics"].get("H_m")
        if head is None:
            point["head_drop_fraction"] = None
            point["npsh_point_status"] = "head_unavailable"
        else:
            drop = (reference_head - head) / reference_head
            point["head_drop_fraction"] = drop
            stable = (
                point["mechanical_ok"] and point["iterations"] >= 50
                and point["stability_ok"] and point["mass_balance_ok"]
                and point["convergence_status"] in {"stable_early_stop_candidate", "stable_at_iteration_limit"}
            )
            if not stable:
                point["npsh_point_status"] = "not_assessed_not_engineering_stable"
            elif drop >= 0.03:
                point["npsh_point_status"] = "head_drop_ge_3pct_candidate"
            else:
                point["npsh_point_status"] = "no_3pct_drop"
    assessed = all(p["npsh_point_status"] in {"head_drop_ge_3pct_candidate", "no_3pct_drop"} for p in points)
    if not assessed:
        return {
            "status": "not_authorized_smoke_or_unstable_points",
            "engineering_performance_claim": "not_authorized",
            "note": "NPSH3 screening requires every point to pass engineering stability and mass-balance gates; at least one point did not.",
        }
    ordered = sorted(points, key=lambda p: p["npsha_m"], reverse=True)
    pass_point = None
    fail_point = None
    for point in ordered:
        if point["head_drop_fraction"] < 0.03:
            pass_point = point
        elif point["head_drop_fraction"] >= 0.03:
            fail_point = point
            break
    if fail_point is None:
        status = "no_3pct_drop_in_range"
        bracket = None
    elif pass_point is None:
        status = "already_3pct_drop_at_highest_npsh"
        bracket = None
    else:
        status = "npsh3_bracket_requires_engineering_review"
        bracket = {"lower_fail_npsha_m": fail_point["npsha_m"], "upper_pass_npsha_m": pass_point["npsha_m"]}
    return {
        "status": status, "engineering_performance_claim": "requires_engineering_review",
        "bracket": bracket,
        "reference_head_m": reference_head,
        "note": "3% head-drop bracket is a screening candidate only; it is not a certified NPSH3 value.",
    }


class NpshService:
    def __init__(self, config: ServerConfig, jobs: JobService, artifacts: ArtifactStore, simerics: Any) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.simerics = simerics

    def submit_npsh(
        self, source_spro: str, npsha_values_m: list[float], *, iterations: int = 500,
        per_point_timeout_s: int = 1200, recent_window: int = 20,
        max_continuations: int = 0, continuation_increment: int = 250,
        flow_rate_m3s: float | None = None,
    ) -> JobRecord:
        path = Path(source_spro).expanduser()
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".spro":
            raise SimericsRunError("source_spro must be an absolute existing .spro path")
        info = inspect_spro(path.resolve())
        if not info["mesh_ready"]:
            raise SimericsRunError(f"pump_npsh_run requires a GUI-saved mesh-ready SPRO; got {info['mesh_state']}")
        values = normalize_npsha(npsha_values_m)
        if not 1 <= iterations <= 2000:
            raise SimericsRunError("iterations must be between 1 and 2000")
        if not 0 <= max_continuations <= 5:
            raise SimericsRunError("max_continuations must be between 0 and 5")
        if not 1 <= continuation_increment <= 2000:
            raise SimericsRunError("continuation_increment must be between 1 and 2000")
        if flow_rate_m3s is not None and (not math.isfinite(flow_rate_m3s) or flow_rate_m3s <= 0):
            raise SimericsRunError("flow_rate_m3s must be finite and greater than zero")
        sgrd = contained_path(path.resolve().parent, str(sole_sgrd_include(info)["name"]))
        return self.simerics.launcher.submit("pump_npsh_run", "experiments", {
            "source_spro": str(path.resolve()), "npsha_values_m": values,
            "iterations": int(iterations), "per_point_timeout_s": int(per_point_timeout_s),
            "recent_window": int(recent_window), "max_continuations": int(max_continuations),
            "continuation_increment": int(continuation_increment), "flow_rate_m3s": flow_rate_m3s,
            "source_spro_sha256": info["sha256"], "source_sgrd_sha256": sha256_file(sgrd),
        })

    def _attach(self, job_id: str, path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            self.jobs.store.attach_artifact(job_id, self.artifacts.put_file(path, role))

    def execute_npsh(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
        payload = job.payload
        source = Path(payload["source_spro"])
        values = normalize_npsha(list(payload["npsha_values_m"]))
        iterations = int(payload["iterations"])
        timeout_s = float(payload.get("per_point_timeout_s", 1200))
        recent_window = int(payload.get("recent_window", 20))
        max_continuations = int(payload.get("max_continuations", 0))
        continuation_increment = int(payload.get("continuation_increment", 250))
        flow_override = payload.get("flow_rate_m3s")
        info = inspect_spro(source)
        if not info["mesh_ready"]:
            raise SimericsRunError(f"source is not mesh-ready: {info['mesh_state']}")
        sgrd_src = contained_path(source.parent, str(sole_sgrd_include(info)["name"]))
        if info["sha256"] != payload.get("source_spro_sha256") or sha256_file(sgrd_src) != payload.get("source_sgrd_sha256"):
            raise SimericsRunError("source SPRO/SGrd changed after NPSH job submission")
        expressions = info["design_expressions"]
        try:
            rho, g, p_vap = expressions["rho"], expressions["g"], expressions["p_vap"]
        except KeyError as exc:
            raise SimericsRunError(f"missing required fluid expression {exc} in SPRO") from exc
        target_flow = float(flow_override) if flow_override is not None else float(expressions["vflow_out"])
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        work = self.config.jobs_dir / job_id / "work"
        work.mkdir(parents=True, exist_ok=True)
        snapshot_dir = work / "source_snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        snapshot = copy_mesh_case(source, info, snapshot_dir)
        points: list[dict[str, Any]] = []
        try:
            with self.simerics.resource_guard(job_id):
                for index, npsha in enumerate(values, 1):
                    if self.jobs.cancellation_requested(job_id):
                        raise JobCancelled("NPSH job cancelled before next pressure point")
                    pressure = p_vap + npsha * rho * g
                    point_dir = work / f"point_{index:02d}"
                    self.jobs.store.update_job(
                        job_id, stage=f"npsh_point_{index}_of_{len(values)}",
                        progress=(index - 1) / len(values),
                        progress_message=f"Deriving and solving NPSHa={npsha} m (inlet total pressure {pressure:.3f} Pa)",
                        next_poll_ms=2000,
                    )
                    derived = self.simerics.derive_operating_point(
                        snapshot, point_dir, flow_rate_m3s=flow_override, inlet_total_pressure_pa=pressure,
                    )
                    dest = Path(derived["case_spro"])
                    stem = dest.stem
                    stage_results: list[dict[str, Any]] = []
                    current_spro = dest
                    current_sres = dest.with_suffix(".sres")
                    current_requested = iterations
                    current_last = 0
                    continuations_used = 0
                    stage_number = 0
                    stage_run_infos = []
                    assessment: dict[str, Any] | None = None
                    analysis: dict[str, Any] | None = None
                    while True:
                        stage_number += 1
                        stage_dir = point_dir if stage_number == 1 else point_dir / f"continue_{stage_number - 1:02d}"
                        if stage_number > 1:
                            stage_dir.mkdir(parents=True, exist_ok=True)
                            prev_info = inspect_spro(current_spro)
                            stage_spro = copy_mesh_case(current_spro, prev_info, stage_dir)
                            stage_sres = stage_spro.with_suffix(".sres")
                            shutil.copyfile(current_sres, stage_sres)
                            additional = current_requested + continuation_increment - current_last
                            next_total = current_requested + continuation_increment
                            current_spro = stage_spro
                        else:
                            additional = iterations
                            next_total = iterations
                            stage_sres = None
                        stdout_path = stage_dir / "sim.stdout.log"
                        stderr_path = stage_dir / "sim.stderr.log"
                        run_error: BaseException | None = None
                        run_info: dict[str, Any] | None = None
                        try:
                            run_info = SimericsRunner(self.config.simerics_plus_exe).run(
                                current_spro, iterations=additional, timeout_s=timeout_s,
                                stdout_path=stdout_path, stderr_path=stderr_path,
                                restart_from=stage_sres,
                                on_tick=lambda elapsed, idx=index, st=stage_number: self.jobs.store.update_job(
                                    job_id, progress=(idx - 1) / len(values),
                                    progress_message=f"NPSH point {idx}/{len(values)} stage {st}: elapsed {elapsed:.0f}s",
                                ),
                                should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                                on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
                            )
                        except BaseException as exc:
                            run_error = exc
                        finally:
                            for suffix, role in ((".out", "out"), ("_integrals.txt", "integrals.txt"), (".sres", "sres"), ("_points.txt", "points.txt")):
                                self._attach(job_id, stage_dir / f"{current_spro.stem}{suffix}", f"npsh.point.{index:02d}.stage.{stage_number:02d}.{role}")
                            self._attach(job_id, stdout_path, f"npsh.point.{index:02d}.stage.{stage_number:02d}.stdout.log")
                            self._attach(job_id, stderr_path, f"npsh.point.{index:02d}.stage.{stage_number:02d}.stderr.log")
                        if run_error is not None:
                            raise run_error
                        assert run_info is not None
                        out_path = stage_dir / f"{current_spro.stem}.out"
                        integrals_path = stage_dir / f"{current_spro.stem}_integrals.txt"
                        if not out_path.is_file() or not integrals_path.is_file():
                            raise SimericsRunError(f"NPSH point {npsha}: expected solver result files are missing")
                        assessment = assess_run(out_path, integrals_path, stderr_path, next_total)
                        if not assessment["mechanical_ok"]:
                            raise SimericsRunError(f"NPSH point {npsha} failed integrity checks: " + "; ".join(assessment["issues"]))
                        if stage_number > 1 and assessment["first_iteration"] != current_last + 1:
                            raise SimericsRunError("NPSH continuation did not resume from previous last iteration")
                        actual_flow = assessment["metrics_last"].get("q_m3s")
                        if actual_flow is None or not math.isclose(actual_flow, target_flow, rel_tol=1e-5, abs_tol=1e-12):
                            raise SimericsRunError(f"NPSH point {npsha}: solver flow {actual_flow} does not match {target_flow}")
                        stage_results.append({
                            "job_id": f"{job_id}:point{index:02d}:stage{stage_number:02d}",
                            "operation": "sim_run" if stage_number == 1 else "sim_continue",
                            "requested_iterations": next_total,
                            "outputs": {"out": str(out_path), "integrals": str(integrals_path), "stderr": str(stderr_path)},
                        })
                        stage_run_infos.append(run_info)
                        analysis = analyze_history_chain(stage_results, recent_window=recent_window)
                        current_sres = stage_dir / f"{current_spro.stem}.sres"
                        current_last = int(assessment["last_iteration"] or 0)
                        current_requested = next_total
                        if not (continuations_used < max_continuations and analysis["mechanical_ok"] and analysis["convergence_status"] not in {"stable_early_stop_candidate", "stable_at_iteration_limit"}):
                            break
                        continuations_used += 1
                    assert assessment is not None and analysis is not None
                    point = {
                        "npsha_m": npsha, "inlet_total_pressure_pa": pressure,
                        "derived_id": derived["derived_id"], "case_spro": derived["case_spro"],
                        "flow_rate_m3s": target_flow, "mechanical_ok": True,
                        "iterations": analysis["iterations"], "continuations_used": continuations_used,
                        "stage_count": analysis["stage_count"], "metrics": assessment["metrics_last"],
                        "convergence_status": analysis["convergence_status"],
                        "stability_ok": analysis["stability_ok"], "mass_balance_ok": analysis["mass_balance_ok"],
                        "quality_flags": analysis["quality_flags"], "warnings": analysis["warnings"],
                        "runner_duration_ms": sum(item["duration_ms"] for item in stage_run_infos),
                        "mesh_sgrd_sha256": derived["mesh_sgrd_sha256"],
                    }
                    points.append(point)
                    (work / "npsh_checkpoint.json").write_text(json.dumps({"points": points}, ensure_ascii=False, indent=2), encoding="utf-8")
                    self.jobs.store.update_job(job_id, progress=index / len(values), progress_message=f"NPSH point {index}/{len(values)} mechanically valid", next_poll_ms=1000)
        except Exception as exc:
            try:
                self.jobs.store.update_job(job_id, result={"points": points, "status": "incomplete_due_to_failure", "error": f"{type(exc).__name__}: {exc}"})
            except Exception:
                pass
            raise
        reference = points[0]["metrics"].get("H_m") if points else None
        screening = npsh_screening(points, reference)
        self._attach(job_id, work / "npsh_checkpoint.json", "npsh.completed.json")
        return {
            "source_spro": str(source), "source_sgrd_sha256": payload["source_sgrd_sha256"],
            "flow_rate_m3s": target_flow, "rho": rho, "g": g, "p_vap": p_vap,
            "requested_iterations": iterations, "recent_window": recent_window,
            "max_continuations": max_continuations, "continuation_increment": continuation_increment,
            "points": points, "reference_npsha_m": points[0]["npsha_m"] if points else None,
            "reference_head_m": reference, "npsh_screening": screening,
            "formula": "NPSHa = (pt_in_absolute - p_vap) / (rho * g)",
        }
