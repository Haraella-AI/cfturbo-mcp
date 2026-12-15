"""Fixed-mesh multi-flow execution. Tools execute/measure; the model decides strategy."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

from cfturbo_mcp.application.simerics import SimericsService
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import JobCancelled, SimericsRunError
from cfturbo_mcp.domain.jobs import JobRecord
from cfturbo_mcp.jobs.service import JobService
from cfturbo_mcp.ports.jobs import JobSubmitterPort
from cfturbo_mcp.ports.simerics import SimericsPlatformPort
from cfturbo_mcp.ports.storage import ArtifactStorePort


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
    return {
        "points": points,
        "summary_table": [
            {
                "flow_rate_m3s": p["flow_rate_m3s"],
                "flow_rate_m3h": p["flow_rate_m3h"],
                "H_m": p["metrics"].get("H_m"),
                "eff_tt": p["metrics"].get("eff_tt"),
                "power_W": p["metrics"].get("power_W"),
                "iterations": p["iterations"],
                "mechanical_ok": p["mechanical_ok"],
            }
            for p in points
        ],
        "all_mechanically_valid": all(point["mechanical_ok"] for point in points),
    }


class PumpCurveService:
    def __init__(
        self,
        config: ServerConfig,
        jobs: JobService,
        artifacts: ArtifactStorePort,
        launcher: JobSubmitterPort,
        simerics: SimericsService,
        platform: SimericsPlatformPort,
    ) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.launcher = launcher
        self.simerics = simerics
        self.platform = platform

    def submit_curve(
        self,
        source_spro: str,
        flows_m3s: list[float],
        *,
        iterations: int = 500,
        per_point_timeout_s: int = 1200,
        recent_window: int = 20,
        save_result_interval: int | None = None,
    ) -> JobRecord:
        path = Path(source_spro).expanduser()
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".spro":
            raise SimericsRunError("source_spro must be an absolute existing .spro path")
        info = self.platform.inspect_spro(path.resolve())
        if not info["mesh_ready"]:
            raise SimericsRunError(f"pump_curve_run requires a GUI-saved mesh-ready SPRO; got {info['mesh_state']}")
        try:
            self.platform.verify_mesh_binding(path.resolve(), info)
        except ValueError as exc:
            raise SimericsRunError(f"mesh binding check failed: {exc}") from exc
        flows = normalize_flows(flows_m3s)
        if not 1 <= iterations <= 2000:
            raise SimericsRunError("iterations must be between 1 and 2000")
        if not 10 <= per_point_timeout_s <= 3600:
            raise SimericsRunError("per_point_timeout_s must be between 10 and 3600")
        if not 2 <= recent_window <= 500:
            raise SimericsRunError("recent_window must be between 2 and 500")
        if save_result_interval is not None and not 1 <= save_result_interval <= 100000:
            raise SimericsRunError("save_result_interval must be between 1 and 100000")
        sgrd_name = str(self.platform.sole_sgrd_include(info)["name"])
        source_sgrd = self.platform.contained_path(path.resolve().parent, sgrd_name)
        try:
            pins = self.platform.pin_input_files(path.resolve(), info)
        except (OSError, ValueError) as exc:
            raise SimericsRunError(f"cannot pin curve inputs: {exc}") from exc
        return self.launcher.submit(
            "pump_curve_run",
            "experiments",
            {
                "source_spro": str(path.resolve()),
                "flows_m3s": flows,
                "iterations": int(iterations),
                "per_point_timeout_s": int(per_point_timeout_s),
                "recent_window": int(recent_window),
                "save_result_interval": save_result_interval,
                "source_spro_sha256": info["sha256"],
                "source_sgrd_sha256": self.platform.sha256_file(source_sgrd),
                "input_pins": pins,
            },
        )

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
        save_interval = payload.get("save_result_interval")
        source_info = self.platform.inspect_spro(source)
        if not source_info["mesh_ready"]:
            raise SimericsRunError(f"source SPRO is not mesh-ready: {source_info['mesh_state']}")
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        work = self.config.jobs_dir / job_id / "work"
        work.mkdir(parents=True, exist_ok=True)
        source_sgrd = self.platform.contained_path(
            source.parent, str(self.platform.sole_sgrd_include(source_info)["name"])
        )
        expected_spro = str(payload.get("source_spro_sha256") or source_info["sha256"])
        expected_sgrd = str(payload.get("source_sgrd_sha256") or self.platform.sha256_file(source_sgrd))
        if source_info["sha256"] != expected_spro or self.platform.sha256_file(source_sgrd) != expected_sgrd:
            raise SimericsRunError(
                "source SPRO/SGrd changed after this curve job was submitted; submit a new curve job"
            )
        try:
            self.platform.verify_mesh_binding(source, source_info)
        except ValueError as exc:
            raise SimericsRunError(f"mesh binding check failed: {exc}") from exc
        snapshot_dir = work / "source_snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        pins = payload.get("input_pins")
        if isinstance(pins, dict) and pins:
            try:
                self.platform.copy_pinned_files(source.parent, snapshot_dir, pins)
            except (OSError, ValueError) as exc:
                raise SimericsRunError(f"cannot create pinned curve snapshot: {exc}") from exc
            snapshot_spro = snapshot_dir / source.name
        else:
            snapshot_spro = self.platform.copy_mesh_case(source, source_info, snapshot_dir)
        snapshot_info = self.platform.inspect_spro(snapshot_spro)
        if not snapshot_info["mesh_ready"]:
            raise SimericsRunError("curve source snapshot is unexpectedly not mesh-ready")
        try:
            self.platform.verify_mesh_binding(snapshot_spro, snapshot_info)
        except ValueError as exc:
            raise SimericsRunError(f"curve source snapshot lost its mesh binding: {exc}") from exc
        if isinstance(pins, dict) and pins:
            self.platform.verify_pinned_files(snapshot_dir, pins)
        snapshot_sgrd = self.platform.contained_path(
            snapshot_dir, str(self.platform.sole_sgrd_include(snapshot_info)["name"])
        )
        if snapshot_info["sha256"] != expected_spro or self.platform.sha256_file(snapshot_sgrd) != expected_sgrd:
            raise SimericsRunError("source SPRO/SGrd changed while the curve snapshot was being created; retry")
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
                        job_id,
                        stage=f"curve_point_{index}_of_{len(flows)}",
                        progress=(index - 1) / len(flows),
                        progress_message=f"Deriving and solving flow point {flow} m³/s ({index}/{len(flows)})",
                        next_poll_ms=2000,
                    )
                    point_dir = work / f"point_{index:02d}"
                    derived = self.simerics.derive_operating_point(
                        snapshot_spro,
                        point_dir,
                        flow_rate_m3s=flow,
                    )
                    if derived["mesh_sgrd_sha256"] != expected_sgrd:
                        raise SimericsRunError(f"flow point {flow}: derived SGrd hash differs from frozen source mesh")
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
                        run_info = self.platform.run_solver(
                            dest,
                            iterations=iterations,
                            timeout_s=per_point_timeout,
                            save_result_interval=int(save_interval) if save_interval is not None else None,
                            stdout_path=stdout_path,
                            stderr_path=stderr_path,
                            on_tick=lambda elapsed, idx=index: self.jobs.store.update_job(
                                job_id,
                                progress=(idx - 1 + 0.5) / len(flows),
                                progress_message=f"Solving flow point {idx}/{len(flows)}: elapsed {elapsed:.0f}s",
                            ),
                            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                            on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
                        )
                    except BaseException as exc:
                        run_error = exc
                    finally:
                        for suffix, role in (
                            (".out", "out"),
                            ("_integrals.txt", "integrals.txt"),
                            (".sres", "sres"),
                            ("_points.txt", "points.txt"),
                        ):
                            self._attach(job_id, point_dir / f"{stem}{suffix}", f"curve.point.{index:02d}.{role}")
                        self._attach(job_id, stdout_path, f"curve.point.{index:02d}.stdout.log")
                        self._attach(job_id, stderr_path, f"curve.point.{index:02d}.stderr.log")
                    if run_error is not None:
                        raise run_error
                    assert run_info is not None
                    if not out_path.is_file() or not integrals_path.is_file():
                        raise SimericsRunError(f"flow point {flow}: expected solver result files are missing")
                    assessment = self.platform.assess_run(out_path, integrals_path, stderr_path, iterations)
                    if not assessment["mechanical_ok"]:
                        raise SimericsRunError(
                            f"flow point {flow} failed integrity checks: " + "; ".join(assessment["issues"])
                        )
                    actual_flow = assessment["metrics_last"].get("q_m3s")
                    if actual_flow is None or not math.isclose(actual_flow, flow, rel_tol=1e-5, abs_tol=1e-12):
                        raise SimericsRunError(
                            f"flow point {flow}: solver reported q_m3s={actual_flow!r}, not the requested flow"
                        )
                    analysis = self.platform.analyze_history(
                        out_path, integrals_path, stderr_path, iterations, recent_window=recent_window
                    )
                    points.append(
                        {
                            "flow_rate_m3s": flow,
                            "flow_rate_m3h": round(flow * 3600.0, 10),
                            "derived_id": derived["derived_id"],
                            "derived_case_spro": derived["case_spro"],
                            "mesh_sgrd_sha256": derived["mesh_sgrd_sha256"],
                            "mechanical_ok": True,
                            "iterations": analysis["iterations"],
                            "requested_iterations": iterations,
                            "metrics": assessment["metrics_last"],
                            "mass_imbalances": analysis["mass_imbalances"],
                            "stability": analysis["stability"],
                            "residuals_last": analysis["residuals_last"],
                            "warnings": analysis["warnings"],
                            "runner_duration_ms": run_info["duration_ms"],
                            "runner": run_info,
                            "cells": assessment["cells"],
                            "faces": assessment["faces"],
                            "output_files": {
                                "out": str(out_path),
                                "integrals": str(integrals_path),
                                "sres": str(point_dir / f"{stem}.sres"),
                            },
                        }
                    )
                    checkpoint = {
                        "completed_points": points,
                        "source_spro_sha256": expected_spro,
                        "source_sgrd_sha256": expected_sgrd,
                        "requested_point_count": len(flows),
                    }
                    checkpoint_path = work / "curve_checkpoint.json"
                    checkpoint_path.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
                    self._attach(job_id, checkpoint_path, f"curve.checkpoint.{index:02d}.json")
                    self.jobs.store.update_job(
                        job_id,
                        progress=index / len(flows),
                        progress_message=f"Flow point {index}/{len(flows)} mechanically valid: {flow} m³/s",
                        next_poll_ms=1000,
                    )
        except Exception as exc:
            partial = (
                build_curve_summary(points)
                if points
                else {
                    "points": [],
                    "summary_table": [],
                    "all_mechanically_valid": False,
                }
            )
            partial.update(
                {
                    "source_spro": str(source),
                    "source_snapshot_spro": str(snapshot_spro),
                    "source_spro_sha256": expected_spro,
                    "source_sgrd_sha256": expected_sgrd,
                    "failed_flow_m3s": current_flow,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            try:
                self.jobs.store.update_job(job_id, result=partial)
            except Exception:
                pass
            raise
        if len(mesh_hashes) != 1 or next(iter(mesh_hashes)) != expected_sgrd:
            raise SimericsRunError("curve points did not reuse one identical frozen mesh hash")
        summary = build_curve_summary(points)
        summary.update(
            {
                "source_spro": str(source),
                "source_snapshot_spro": str(snapshot_spro),
                "source_spro_sha256": expected_spro,
                "source_sgrd_sha256": expected_sgrd,
                "requested_iterations": iterations,
                "point_count": len(points),
                "recent_window": recent_window,
                "save_result_interval_requested": save_interval,
            }
        )
        self._attach(job_id, work / "curve_checkpoint.json", "curve.completed.json")
        return summary
