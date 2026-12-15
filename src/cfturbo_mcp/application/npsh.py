"""Fixed-mesh NPSHa pressure-point execution; raw measurements only.

For each model-supplied NPSHa the tool applies absolute inlet total pressure
pt_in = p_vap + NPSHa*rho*g and runs the solver once. It does not choose a
reference point, head-drop threshold, continuation, or NPSH3 verdict.
"""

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


def calculate_head_drop_fraction(reference_head: float, point_head: float) -> float:
    """Pure arithmetic; caller chooses the reference and interprets the result."""
    if not math.isfinite(reference_head) or reference_head <= 0 or not math.isfinite(point_head):
        raise ValueError("reference and point heads must be finite with positive reference")
    return (reference_head - point_head) / reference_head


class NpshService:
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

    def submit_npsh(
        self,
        source_spro: str,
        npsha_values_m: list[float],
        *,
        iterations: int = 500,
        per_point_timeout_s: int = 1200,
        recent_window: int = 20,
        save_result_interval: int | None = None,
        flow_rate_m3s: float | None = None,
        reference_npsha_m: float | None = None,
    ) -> JobRecord:
        path = Path(source_spro).expanduser()
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != ".spro":
            raise SimericsRunError("source_spro must be an absolute existing .spro path")
        info = self.platform.inspect_spro(path.resolve())
        if not info["mesh_ready"]:
            raise SimericsRunError(f"pump_npsh_run requires a GUI-saved mesh-ready SPRO; got {info['mesh_state']}")
        try:
            self.platform.verify_mesh_binding(path.resolve(), info)
        except ValueError as exc:
            raise SimericsRunError(f"mesh binding check failed: {exc}") from exc
        values = normalize_npsha(npsha_values_m)
        if not 1 <= iterations <= 2000:
            raise SimericsRunError("iterations must be between 1 and 2000")
        if not 10 <= per_point_timeout_s <= 3600:
            raise SimericsRunError("per_point_timeout_s must be between 10 and 3600")
        if not 2 <= recent_window <= 500:
            raise SimericsRunError("recent_window must be between 2 and 500")
        if save_result_interval is not None and not 1 <= save_result_interval <= 100000:
            raise SimericsRunError("save_result_interval must be between 1 and 100000")
        if flow_rate_m3s is not None and (not math.isfinite(flow_rate_m3s) or flow_rate_m3s <= 0):
            raise SimericsRunError("flow_rate_m3s must be finite and greater than zero")
        if reference_npsha_m is not None and reference_npsha_m not in values:
            raise SimericsRunError("reference_npsha_m must be one of npsha_values_m when supplied")
        sgrd = self.platform.contained_path(path.resolve().parent, str(self.platform.sole_sgrd_include(info)["name"]))
        try:
            pins = self.platform.pin_input_files(path.resolve(), info)
        except (OSError, ValueError) as exc:
            raise SimericsRunError(f"cannot pin NPSH inputs: {exc}") from exc
        return self.launcher.submit(
            "pump_npsh_run",
            "experiments",
            {
                "source_spro": str(path.resolve()),
                "npsha_values_m": values,
                "iterations": int(iterations),
                "per_point_timeout_s": int(per_point_timeout_s),
                "recent_window": int(recent_window),
                "save_result_interval": save_result_interval,
                "flow_rate_m3s": flow_rate_m3s,
                "reference_npsha_m": reference_npsha_m,
                "source_spro_sha256": info["sha256"],
                "source_sgrd_sha256": self.platform.sha256_file(sgrd),
                "input_pins": pins,
            },
        )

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
        save_interval = payload.get("save_result_interval")
        flow_override = payload.get("flow_rate_m3s")
        reference_npsha = payload.get("reference_npsha_m")
        info = self.platform.inspect_spro(source)
        if not info["mesh_ready"]:
            raise SimericsRunError(f"source is not mesh-ready: {info['mesh_state']}")
        try:
            self.platform.verify_mesh_binding(source, info)
        except ValueError as exc:
            raise SimericsRunError(f"mesh binding check failed: {exc}") from exc
        sgrd_src = self.platform.contained_path(source.parent, str(self.platform.sole_sgrd_include(info)["name"]))
        if info["sha256"] != payload.get("source_spro_sha256") or self.platform.sha256_file(sgrd_src) != payload.get(
            "source_sgrd_sha256"
        ):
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
        pins = payload.get("input_pins")
        if isinstance(pins, dict) and pins:
            try:
                self.platform.copy_pinned_files(source.parent, snapshot_dir, pins)
            except (OSError, ValueError) as exc:
                raise SimericsRunError(f"cannot create pinned NPSH snapshot: {exc}") from exc
            snapshot = snapshot_dir / source.name
        else:
            snapshot = self.platform.copy_mesh_case(source, info, snapshot_dir)
        snapshot_info = self.platform.inspect_spro(snapshot)
        if not snapshot_info["mesh_ready"]:
            raise SimericsRunError("NPSH snapshot is unexpectedly not mesh-ready")
        try:
            self.platform.verify_mesh_binding(snapshot, snapshot_info)
        except ValueError as exc:
            raise SimericsRunError(f"NPSH snapshot lost its mesh binding: {exc}") from exc
        if isinstance(pins, dict) and pins:
            self.platform.verify_pinned_files(snapshot_dir, pins)
        points: list[dict[str, Any]] = []
        result: dict[str, Any] | None = None
        try:
            with self.simerics.resource_guard(job_id):
                for index, npsha in enumerate(values, 1):
                    if self.jobs.cancellation_requested(job_id):
                        raise JobCancelled("NPSH job cancelled before next pressure point")
                    pressure = p_vap + npsha * rho * g
                    point_dir = work / f"point_{index:02d}"
                    self.jobs.store.update_job(
                        job_id,
                        stage=f"npsh_point_{index}_of_{len(values)}",
                        progress=(index - 1) / len(values),
                        progress_message=(
                            f"Deriving and solving NPSHa={npsha} m (inlet total pressure {pressure:.3f} Pa)"
                        ),
                        next_poll_ms=2000,
                    )
                    derived = self.simerics.derive_operating_point(
                        snapshot,
                        point_dir,
                        flow_rate_m3s=flow_override,
                        inlet_total_pressure_pa=pressure,
                    )
                    if derived["mesh_sgrd_sha256"] != payload["source_sgrd_sha256"]:
                        raise SimericsRunError(
                            f"NPSH point {npsha}: derived SGrd hash differs from the pinned source mesh"
                        )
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
                            timeout_s=timeout_s,
                            save_result_interval=int(save_interval) if save_interval is not None else None,
                            stdout_path=stdout_path,
                            stderr_path=stderr_path,
                            on_tick=lambda elapsed, idx=index: self.jobs.store.update_job(
                                job_id,
                                progress=(idx - 1 + 0.5) / len(values),
                                progress_message=f"Solving NPSH point {idx}/{len(values)}: elapsed {elapsed:.0f}s",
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
                            self._attach(job_id, point_dir / f"{stem}{suffix}", f"npsh.point.{index:02d}.{role}")
                        self._attach(job_id, stdout_path, f"npsh.point.{index:02d}.stdout.log")
                        self._attach(job_id, stderr_path, f"npsh.point.{index:02d}.stderr.log")
                    if run_error is not None:
                        raise run_error
                    assert run_info is not None
                    if not out_path.is_file() or not integrals_path.is_file():
                        raise SimericsRunError(f"NPSH point {npsha}: expected solver result files are missing")
                    assessment = self.platform.assess_run(out_path, integrals_path, stderr_path, iterations)
                    if not assessment["mechanical_ok"]:
                        raise SimericsRunError(
                            f"NPSH point {npsha} failed integrity checks: " + "; ".join(assessment["issues"])
                        )
                    actual_flow = assessment["metrics_last"].get("q_m3s")
                    if actual_flow is None or not math.isclose(actual_flow, target_flow, rel_tol=1e-5, abs_tol=1e-12):
                        raise SimericsRunError(
                            f"NPSH point {npsha}: solver flow {actual_flow} does not match {target_flow}"
                        )
                    analysis = self.platform.analyze_history(
                        out_path, integrals_path, stderr_path, iterations, recent_window=recent_window
                    )
                    points.append(
                        {
                            "npsha_m": npsha,
                            "inlet_total_pressure_pa": pressure,
                            "derived_id": derived["derived_id"],
                            "case_spro": derived["case_spro"],
                            "flow_rate_m3s": target_flow,
                            "mechanical_ok": True,
                            "iterations": analysis["iterations"],
                            "requested_iterations": iterations,
                            "metrics": assessment["metrics_last"],
                            "mass_imbalances": analysis["mass_imbalances"],
                            "stability": analysis["stability"],
                            "residuals_last": analysis["residuals_last"],
                            "warnings": analysis["warnings"],
                            "runner_duration_ms": run_info["duration_ms"],
                            "mesh_sgrd_sha256": derived["mesh_sgrd_sha256"],
                        }
                    )
                    (work / "npsh_checkpoint.json").write_text(
                        json.dumps({"points": points}, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    self.jobs.store.update_job(
                        job_id,
                        progress=index / len(values),
                        progress_message=f"NPSH point {index}/{len(values)} mechanically valid",
                        next_poll_ms=1000,
                    )
                result = {
                    "source_spro": str(source),
                    "source_sgrd_sha256": payload["source_sgrd_sha256"],
                    "flow_rate_m3s": target_flow,
                    "rho": rho,
                    "g": g,
                    "p_vap": p_vap,
                    "requested_iterations": iterations,
                    "recent_window": recent_window,
                    "save_result_interval_requested": save_interval,
                    "points": points,
                    "formula": "pt_in_absolute = p_vap + NPSHa * rho * g",
                }
                if reference_npsha is not None:
                    reference_point = next(point for point in points if point["npsha_m"] == reference_npsha)
                    reference_head = reference_point["metrics"]["H_m"]
                    if reference_head is None or reference_head <= 0:
                        raise SimericsRunError("reference point has no positive measured head")
                    result["reference_npsha_m"] = reference_npsha
                    result["reference_head_m"] = reference_head
                    for point in points:
                        head = point["metrics"].get("H_m")
                        point["head_drop_fraction"] = (
                            calculate_head_drop_fraction(reference_head, head) if head is not None else None
                        )
                (work / "npsh_checkpoint.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except Exception as exc:
            partial = {
                "source_spro": str(source),
                "source_sgrd_sha256": payload.get("source_sgrd_sha256"),
                "flow_rate_m3s": target_flow,
                "rho": rho,
                "g": g,
                "p_vap": p_vap,
                "requested_iterations": iterations,
                "recent_window": recent_window,
                "points": points,
                "status": "incomplete_due_to_failure",
                "error": f"{type(exc).__name__}: {exc}",
            }
            try:
                self.jobs.store.update_job(job_id, result=partial)
            except Exception:
                pass
            raise
        assert result is not None
        self._attach(job_id, work / "npsh_checkpoint.json", "npsh.completed.json")
        return result
