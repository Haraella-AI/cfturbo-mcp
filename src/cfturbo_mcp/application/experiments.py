"""Multi-operating-point performance experiment on one fixed GUI-built mesh."""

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
from cfturbo_mcp.domain.jobs import JobRecord, JobState
from cfturbo_mcp.jobs.service import JobService


def normalize_flows(flows: list[float], *, max_points: int = 16) -> list[float]:
    if not flows:
        raise SimericsRunError("flow point list must not be empty")
    if len(flows) > max_points:
        raise SimericsRunError(f"at most {max_points} flow points are allowed per curve job")
    values = []
    for raw in flows:
        value = float(raw)
        if not math.isfinite(value) or value <= 0:
            raise SimericsRunError("all flow points must be finite and greater than zero")
        values.append(value)
    if len(set(values)) != len(values):
        raise SimericsRunError("duplicate flow points are not allowed")
    return sorted(values)


def build_curve_summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    if not points:
        raise SimericsRunError("curve has no completed points")
    smoke = any(point["iterations"] < 50 for point in points)
    all_review = all(
        point["convergence_status"] in {"stable_early_stop_candidate", "stable_at_iteration_limit"}
        and point["engineering_performance_claim"] == "requires_engineering_review"
        for point in points
    )
    if smoke:
        status, claim = "smoke_only_not_for_engineering", "not_authorized"
    elif all_review:
        status, claim = "stable_review_candidates_not_certified", "requires_engineering_review"
    else:
        status, claim = "contains_unstable_or_unresolved_points", "not_authorized"
    return {
        "points": points,
        "summary_table": [
            {
                "flow_rate_m3s": p["flow_rate_m3s"], "flow_rate_m3h": p["flow_rate_m3h"],
                "H_m": p["metrics"].get("H_m"), "eff_tt": p["metrics"].get("eff_tt"),
                "power_W": p["metrics"].get("power_W"), "convergence_status": p["convergence_status"],
            }
            for p in points
        ],
        "curve_status": status, "engineering_performance_claim": claim,
        "all_mechanically_valid": all(point["mechanical_ok"] for point in points),
        "note": "Each point uses the same mesh hash. Smoke or unstable points cannot be used as an engineering performance curve; stable points still require engineering review.",
    }


def should_continue_curve_point(analysis: dict[str, Any]) -> bool:
    """A point is extended only when it is mechanically valid but not yet a stable review candidate."""
    if not analysis["mechanical_ok"]:
        return False
    return analysis["convergence_status"] not in {
        "stable_early_stop_candidate", "stable_at_iteration_limit",
    }


class PumpCurveService:
    def __init__(self, config: ServerConfig, jobs: JobService, artifacts: ArtifactStore, simerics: Any) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.simerics = simerics

    def submit_curve(
        self, source_spro: str, flows_m3s: list[float], *, iterations: int = 500,
        per_point_timeout_s: int = 1200, recent_window: int = 20,
        max_continuations: int = 0, continuation_increment: int = 250,
    ) -> JobRecord:
        path = Path(source_spro).expanduser()
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".spro":
            raise SimericsRunError("source_spro must be an absolute existing .spro path")
        info = inspect_spro(path.resolve())
        if not info["mesh_ready"]:
            raise SimericsRunError(f"pump_curve_run requires a GUI-saved mesh-ready SPRO; got {info['mesh_state']}")
        flows = normalize_flows(flows_m3s)
        if not 1 <= iterations <= 2000:
            raise SimericsRunError("iterations must be between 1 and 2000")
        if not 10 <= per_point_timeout_s <= 3600:
            raise SimericsRunError("per_point_timeout_s must be between 10 and 3600")
        if not 2 <= recent_window <= 500:
            raise SimericsRunError("recent_window must be between 2 and 500")
        if not 0 <= max_continuations <= 5:
            raise SimericsRunError("max_continuations must be between 0 and 5")
        if not 1 <= continuation_increment <= 2000:
            raise SimericsRunError("continuation_increment must be between 1 and 2000")
        sgrd_name = str(sole_sgrd_include(info)["name"])
        source_sgrd = contained_path(path.resolve().parent, sgrd_name)
        return self.simerics.launcher.submit("pump_curve_run", "experiments", {
            "source_spro": str(path.resolve()), "flows_m3s": flows, "iterations": int(iterations),
            "per_point_timeout_s": int(per_point_timeout_s), "recent_window": int(recent_window),
            "max_continuations": int(max_continuations),
            "continuation_increment": int(continuation_increment),
            "source_spro_sha256": info["sha256"],
            "source_sgrd_sha256": sha256_file(source_sgrd),
        })

    def _attach(self, job_id: str, path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            self.jobs.store.attach_artifact(job_id, self.artifacts.put_file(path, role))

    def execute_curve(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
        payload = job.payload
        source = Path(payload["source_spro"])
        flows = normalize_flows(list(payload["flows_m3s"]))
        iterations = int(payload["iterations"])
        per_point_timeout = float(payload.get("per_point_timeout_s", 1200))
        recent_window = int(payload.get("recent_window", 20))
        max_continuations = int(payload.get("max_continuations", 0))
        continuation_increment = int(payload.get("continuation_increment", 250))
        source_info = inspect_spro(source)
        if not source_info["mesh_ready"]:
            raise SimericsRunError(f"source SPRO is not mesh-ready: {source_info['mesh_state']}")
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        work = self.config.jobs_dir / job_id / "work"
        work.mkdir(parents=True, exist_ok=True)
        source_sgrd = contained_path(
            source.parent, str(sole_sgrd_include(source_info)["name"]),
        )
        expected_spro = str(payload.get("source_spro_sha256") or source_info["sha256"])
        expected_sgrd = str(payload.get("source_sgrd_sha256") or sha256_file(source_sgrd))
        if source_info["sha256"] != expected_spro or sha256_file(source_sgrd) != expected_sgrd:
            raise SimericsRunError(
                "source SPRO/SGrd changed after this curve job was submitted; submit a new curve job"
            )
        # Freeze a private snapshot and derive every flow point from it.  The
        # original source may change after this point without mixing cases.
        snapshot_dir = work / "source_snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        snapshot_spro = copy_mesh_case(source, source_info, snapshot_dir)
        snapshot_info = inspect_spro(snapshot_spro)
        if not snapshot_info["mesh_ready"]:
            raise SimericsRunError("curve source snapshot is unexpectedly not mesh-ready")
        snapshot_sgrd = contained_path(
            snapshot_dir, str(sole_sgrd_include(snapshot_info)["name"]),
        )
        if (
            snapshot_info["sha256"] != expected_spro
            or sha256_file(snapshot_sgrd) != expected_sgrd
        ):
            raise SimericsRunError(
                "source SPRO/SGrd changed while the curve snapshot was being created; retry"
            )
        points: list[dict[str, Any]] = []
        mesh_hashes: set[str] = set()
        current_flow: float | None = None
        try:
            with self.simerics.resource_guard(job_id):
                for index, flow in enumerate(flows, 1):
                    current_flow = flow
                    if self.jobs.cancellation_requested(job_id):
                        raise JobCancelled("curve job cancelled before the next flow point")
                    self.jobs.store.update_job(
                        job_id, stage=f"curve_point_{index}_of_{len(flows)}",
                        progress=(index - 1) / len(flows),
                        progress_message=f"Deriving and solving flow point {flow} m³/s ({index}/{len(flows)})",
                        next_poll_ms=2000,
                    )
                    point_dir = work / f"point_{index:02d}"
                    derived = self.simerics.derive_operating_point(
                        snapshot_spro, point_dir, flow_rate_m3s=flow,
                    )
                    if derived["mesh_sgrd_sha256"] != expected_sgrd:
                        raise SimericsRunError(
                            f"flow point {flow}: derived SGrd hash differs from the frozen source mesh"
                        )
                    mesh_hashes.add(derived["mesh_sgrd_sha256"])
                    dest = Path(derived["case_spro"])
                    stem = dest.stem
                    out_path = point_dir / f"{stem}.out"
                    integrals_path = point_dir / f"{stem}_integrals.txt"
                    stderr_path = point_dir / "sim.stderr.log"
                    stdout_path = point_dir / "sim.stdout.log"
                    run_info: dict[str, Any] | None = None
                    run_error: BaseException | None = None
                    try:
                        run_info = SimericsRunner(self.config.simerics_plus_exe).run(
                            dest, iterations=iterations, timeout_s=per_point_timeout,
                            stdout_path=stdout_path, stderr_path=stderr_path,
                            on_tick=lambda elapsed, idx=index: self.jobs.store.update_job(
                                job_id, progress=(idx - 1 + 0.5) / len(flows),
                                progress_message=f"Solving flow point {idx}/{len(flows)}: elapsed {elapsed:.0f}s",
                            ),
                            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                            on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
                        )
                    except BaseException as exc:
                        run_error = exc
                    finally:
                        for suffix, role in (
                            (".out", "out"), ("_integrals.txt", "integrals.txt"),
                            (".sres", "sres"), ("_points.txt", "points.txt"),
                        ):
                            self._attach(
                                job_id, point_dir / f"{stem}{suffix}",
                                f"curve.point.{index:02d}.{role}",
                            )
                        self._attach(job_id, stdout_path, f"curve.point.{index:02d}.stdout.log")
                        self._attach(job_id, stderr_path, f"curve.point.{index:02d}.stderr.log")
                    if run_error is not None:
                        raise run_error
                    assert run_info is not None
                    if not out_path.is_file() or not integrals_path.is_file():
                        raise SimericsRunError(f"flow point {flow}: expected solver result files are missing")
                    assessment = assess_run(out_path, integrals_path, stderr_path, iterations)
                    if not assessment["mechanical_ok"]:
                        raise SimericsRunError(f"flow point {flow} failed integrity checks: " + "; ".join(assessment["issues"]))

                    def require_actual_flow(candidate: dict[str, Any]) -> None:
                        actual_flow = candidate["metrics_last"].get("q_m3s")
                        if actual_flow is None or not math.isclose(
                            actual_flow, flow, rel_tol=1e-5, abs_tol=1e-12,
                        ):
                            raise SimericsRunError(
                                f"flow point {flow}: solver reported q_m3s={actual_flow!r}, not the requested flow"
                            )

                    require_actual_flow(assessment)
                    root_outputs = {
                        "out": str(out_path), "integrals": str(integrals_path),
                        "stderr": str(stderr_path), "stdout": str(stdout_path),
                        "sres": str(point_dir / f"{stem}.sres"),
                    }
                    stage_results: list[dict[str, Any]] = [{
                        "job_id": f"{job_id}:point{index:02d}:stage01",
                        "operation": "sim_run", "requested_iterations": iterations,
                        "outputs": root_outputs,
                    }]
                    stage_run_infos = [run_info]
                    current_run_spro = dest
                    current_sres = Path(root_outputs["sres"])
                    current_requested = iterations
                    current_last = int(assessment["last_iteration"] or 0)
                    continuations_used = 0
                    analysis = analyze_history_chain(stage_results, recent_window=recent_window)

                    # Optional bounded auto-continuation.  A point is extended
                    # only when mechanically valid but not yet a stable review
                    # candidate.  New total > old requested limit is required
                    # because Simerics' restart attribute counts ADDITIONAL
                    # iterations, while our API uses the total iteration number.
                    while (
                        continuations_used < max_continuations
                        and should_continue_curve_point(analysis)
                    ):
                        if self.jobs.cancellation_requested(job_id):
                            raise JobCancelled("curve job cancelled before an automatic continuation")
                        stage_no = continuations_used + 1
                        next_total = max(
                            current_requested + continuation_increment,
                            current_last + continuation_increment,
                        )
                        additional = next_total - current_last
                        if additional <= 0:
                            raise SimericsRunError("automatic continuation computed a non-positive additional iteration count")
                        stage_dir = point_dir / f"continue_{stage_no:02d}"
                        stage_dir.mkdir(parents=True, exist_ok=True)
                        previous_info = inspect_spro(current_run_spro)
                        stage_spro = copy_mesh_case(current_run_spro, previous_info, stage_dir)
                        stage_sres = stage_spro.with_suffix(".sres")
                        shutil.copyfile(current_sres, stage_sres)
                        stage_stdout = stage_dir / "sim.stdout.log"
                        stage_stderr = stage_dir / "sim.stderr.log"
                        self.jobs.store.update_job(
                            job_id, stage=f"curve_point_{index}_continuation_{stage_no}",
                            progress_message=(
                                f"Flow point {index}/{len(flows)} auto-continuation {stage_no}/{max_continuations}: "
                                f"from iteration {current_last} to total limit {next_total}"
                            ),
                            next_poll_ms=2000,
                        )
                        stage_info: dict[str, Any] | None = None
                        stage_error: BaseException | None = None
                        try:
                            stage_info = SimericsRunner(self.config.simerics_plus_exe).run(
                                stage_spro, iterations=additional, timeout_s=per_point_timeout,
                                stdout_path=stage_stdout, stderr_path=stage_stderr,
                                restart_from=stage_sres,
                                on_tick=lambda elapsed, idx=index, s=stage_no: self.jobs.store.update_job(
                                    job_id,
                                    progress=(idx - 1 + min(0.9, 0.5 + s / (2 * max_continuations + 2))) / len(flows),
                                    progress_message=f"Auto-continuing flow point {idx}/{len(flows)} stage {s}: elapsed {elapsed:.0f}s",
                                ),
                                should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                                on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
                            )
                        except BaseException as exc:
                            stage_error = exc
                        finally:
                            for suffix, role in (
                                (".out", "out"), ("_integrals.txt", "integrals.txt"),
                                (".sres", "sres"), ("_points.txt", "points.txt"),
                            ):
                                self._attach(
                                    job_id, stage_dir / f"{stage_spro.stem}{suffix}",
                                    f"curve.point.{index:02d}.continue.{stage_no:02d}.{role}",
                                )
                            self._attach(job_id, stage_stdout, f"curve.point.{index:02d}.continue.{stage_no:02d}.stdout.log")
                            self._attach(job_id, stage_stderr, f"curve.point.{index:02d}.continue.{stage_no:02d}.stderr.log")
                        if stage_error is not None:
                            raise stage_error
                        assert stage_info is not None
                        stage_out = stage_dir / f"{stage_spro.stem}.out"
                        stage_integrals = stage_dir / f"{stage_spro.stem}_integrals.txt"
                        if not stage_out.is_file() or not stage_integrals.is_file():
                            raise SimericsRunError(f"flow point {flow} continuation {stage_no}: expected result files are missing")
                        stage_assessment = assess_run(stage_out, stage_integrals, stage_stderr, next_total)
                        if not stage_assessment["mechanical_ok"]:
                            raise SimericsRunError(
                                f"flow point {flow} continuation {stage_no} failed integrity checks: "
                                + "; ".join(stage_assessment["issues"])
                            )
                        if stage_assessment["first_iteration"] != current_last + 1:
                            raise SimericsRunError(
                                f"flow point {flow} continuation {stage_no} did not resume after iteration {current_last}: "
                                f"first iteration {stage_assessment['first_iteration']}"
                            )
                        require_actual_flow(stage_assessment)
                        stage_result = {
                            "job_id": f"{job_id}:point{index:02d}:stage{stage_no + 1:02d}",
                            "operation": "sim_continue", "requested_iterations": next_total,
                            "outputs": {
                                "out": str(stage_out), "integrals": str(stage_integrals),
                                "stderr": str(stage_stderr), "stdout": str(stage_stdout),
                                "sres": str(stage_dir / f"{stage_spro.stem}.sres"),
                            },
                        }
                        stage_run_infos.append({**stage_info, "additional_iterations": additional})
                        stage_results.append(stage_result)
                        current_run_spro = stage_spro
                        current_sres = Path(stage_result["outputs"]["sres"])
                        current_requested = next_total
                        current_last = int(stage_assessment["last_iteration"] or 0)
                        assessment = stage_assessment
                        continuations_used += 1
                        analysis = analyze_history_chain(stage_results, recent_window=recent_window)
                        self.jobs.store.update_job(
                            job_id,
                            progress_message=(
                                f"Flow point {index}/{len(flows)} after continuation {continuations_used}: "
                                f"iteration {current_last}, status {analysis['convergence_status']}"
                            ),
                            next_poll_ms=1000,
                        )

                    latest_outputs = (stage_results[-1]["outputs"])
                    points.append({
                        "flow_rate_m3s": flow, "flow_rate_m3h": round(flow * 3600.0, 10),
                        "derived_id": derived["derived_id"], "derived_case_spro": derived["case_spro"],
                        "mesh_sgrd_sha256": derived["mesh_sgrd_sha256"],
                        "mechanical_ok": True, "iterations": analysis["iterations"],
                        "initial_iterations": iterations,
                        "requested_iterations": analysis["requested_iterations"],
                        "continuations_used": continuations_used,
                        "stage_count": analysis["stage_count"],
                        "convergence_status": analysis["convergence_status"],
                        "engineering_performance_claim": analysis["engineering_performance_claim"],
                        "stability_ok": analysis["stability_ok"], "mass_balance_ok": analysis["mass_balance_ok"],
                        "metrics": assessment["metrics_last"], "quality_flags": analysis["quality_flags"],
                        "stability": {key: {"relative_std_percent": value.get("relative_std_percent"), "std": value.get("std"),
                                            "mean": value.get("mean"), "min": value.get("min"), "max": value.get("max")}
                                      for key, value in analysis["stability"].items()},
                        "residuals_last": analysis["residuals_last"], "warnings": analysis["warnings"],
                        "runner_duration_ms": sum(info["duration_ms"] for info in stage_run_infos),
                        "stage_runner_infos": stage_run_infos,
                        "cells": assessment["cells"], "faces": assessment["faces"],
                        "history_stage_summaries": analysis["stages"],
                        "output_files": {key: latest_outputs[key] for key in ("out", "integrals", "sres")},
                        "root_output_files": {key: root_outputs[key] for key in ("out", "integrals", "sres")},
                    })
                    checkpoint = {
                        "completed_points": points, "source_spro_sha256": expected_spro,
                        "source_sgrd_sha256": expected_sgrd, "requested_point_count": len(flows),
                    }
                    checkpoint_path = work / "curve_checkpoint.json"
                    checkpoint_path.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
                    self._attach(job_id, checkpoint_path, f"curve.checkpoint.{index:02d}.json")
                    self.jobs.store.update_job(
                        job_id, progress=index / len(flows),
                        progress_message=f"Flow point {index}/{len(flows)} mechanically valid: {flow} m³/s",
                        next_poll_ms=1000,
                    )
        except Exception as exc:
            partial = build_curve_summary(points) if points else {
                "points": [], "summary_table": [],
                "all_mechanically_valid": False,
                "note": "No flow point completed.",
            }
            partial.update({
                "curve_status": "incomplete_due_to_failure",
                "engineering_performance_claim": "not_authorized",
                "source_spro": str(source), "source_snapshot_spro": str(snapshot_spro),
                "source_spro_sha256": expected_spro, "source_sgrd_sha256": expected_sgrd,
                "failed_flow_m3s": current_flow, "error": f"{type(exc).__name__}: {exc}",
            })
            try:
                self.jobs.store.update_job(job_id, result=partial)
            except Exception:
                pass
            raise
        if len(mesh_hashes) != 1 or next(iter(mesh_hashes)) != expected_sgrd:
            raise SimericsRunError("curve points did not reuse one identical frozen mesh hash")
        summary = build_curve_summary(points)
        summary.update({
            "source_spro": str(source), "source_snapshot_spro": str(snapshot_spro),
            "source_spro_sha256": expected_spro, "source_sgrd_sha256": expected_sgrd,
            "requested_iterations": iterations, "point_count": len(points),
            "recent_window": recent_window,
            "max_continuations": max_continuations,
            "continuation_increment": continuation_increment,
        })
        self._attach(job_id, work / "curve_checkpoint.json", "curve.completed.json")
        return summary
