"""Minimal real Simerics loop: inspect case -> GUI mesh -> background run -> results."""

from __future__ import annotations

import math
import os
import shutil
import time
import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cfturbo_mcp.adapters.simerics.case import (
    contained_path, copy_mesh_case, geometry_digest, inspect_spro, sha256_file,
    sole_sgrd_include,
)
from cfturbo_mcp.adapters.simerics.mesh_gui import GuiMeshBuilder
from cfturbo_mcp.adapters.simerics.controls import apply_expression_updates, normalize_operating_point
from cfturbo_mcp.adapters.simerics.results import analyze_history, assess_run
from cfturbo_mcp.adapters.simerics.runner import SimericsRunner
from cfturbo_mcp.adapters.storage.artifacts import ArtifactStore
from cfturbo_mcp.adapters.windows.resource_lock import ExclusiveFileLock
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import JobCancelled, SimericsMeshError, SimericsRunError
from cfturbo_mcp.domain.jobs import JobRecord
from cfturbo_mcp.jobs.launcher import JobLauncher
from cfturbo_mcp.jobs.service import JobService

DEFAULT_DERIVED_RETENTION_DAYS = 30


def _absolute_spro(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SimericsRunError("source_spro must be an absolute path")
    if path.suffix.lower() != ".spro" or not path.is_file():
        raise SimericsRunError(f"Simerics source_spro does not exist: {path}")
    return path.resolve()


class SimericsService:
    def __init__(
        self, config: ServerConfig, jobs: JobService, artifacts: ArtifactStore, launcher: JobLauncher,
    ) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.launcher = launcher

    @contextmanager
    def resource_guard(self, job_id: str):
        """Serialize all Simerics launches across workers for this state dir."""
        lock = ExclusiveFileLock(self.config.runtime_dir / "locks" / "simerics.lock")
        last_wait_update = [-5.0]

        def on_wait(elapsed: float) -> None:
            if elapsed - last_wait_update[0] >= 2.0:
                last_wait_update[0] = elapsed
                self.jobs.store.update_job(
                    job_id, stage="waiting_for_simerics_resource",
                    progress_message=f"Waiting for the shared Simerics resource ({elapsed:.0f}s)",
                    next_poll_ms=2000,
                )

        lock.acquire(
            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
            on_wait=on_wait,
        )
        try:
            yield
        finally:
            lock.release()

    def inspect_case(self, source_spro: str) -> dict[str, Any]:
        try:
            return inspect_spro(_absolute_spro(source_spro))
        except ValueError as exc:
            raise SimericsRunError(str(exc)) from exc

    def submit_mesh(self, source_spro: str, *, timeout_s: int = 900) -> JobRecord:
        path = _absolute_spro(source_spro)
        info = inspect_spro(path)
        if info["mesh_state"] != "needs_gui_first_mesh":
            raise SimericsMeshError(
                f"sim_mesh input must be a fresh exported SPRO with general mesh builds; current state is {info['mesh_state']}"
            )
        if info["missing_stls"]:
            raise SimericsMeshError("export is missing STL files: " + ", ".join(info["missing_stls"][:5]))
        return self.launcher.submit("sim_mesh", "simerics", {"source_spro": str(path), "timeout_s": int(timeout_s)})

    def submit_run(self, source_spro: str, *, iterations: int = 500, timeout_s: int = 1200) -> JobRecord:
        path = _absolute_spro(source_spro)
        info = inspect_spro(path)
        if not info["mesh_ready"]:
            raise SimericsRunError(
                f"sim_run requires a GUI-saved mesh-ready SPRO (current state={info['mesh_state']}); run sim_mesh on the original export first"
            )
        if not 1 <= iterations <= 100000:
            raise SimericsRunError("iterations must be between 1 and 100000")
        return self.launcher.submit("sim_run", "simerics", {
            "source_spro": str(path), "iterations": int(iterations), "timeout_s": int(timeout_s),
        })

    def set_operating_point(
        self, source_spro: str, *, flow_rate_m3s: float | None = None,
        flow_rate_m3h: float | None = None, inlet_total_pressure_pa: float | None = None,
        rotational_speed_rpm: float | None = None,
    ) -> dict[str, Any]:
        path = _absolute_spro(source_spro)
        self._prune_expired_derived()
        derived_id = f"case_{time.time_ns()}_{secrets.token_hex(4)}"
        target_dir = self.config.state_dir / "derived" / derived_id
        return self.derive_operating_point(
            path, target_dir,
            flow_rate_m3s=flow_rate_m3s, flow_rate_m3h=flow_rate_m3h,
            inlet_total_pressure_pa=inlet_total_pressure_pa,
            rotational_speed_rpm=rotational_speed_rpm,
        )

    def _prune_expired_derived(self) -> None:
        """Best-effort TTL cleanup for standalone derived cases.

        Curve points live inside their job directory and are not governed by
        this TTL.  Set ``CFTURBO_MCP_DERIVED_RETENTION_DAYS=0`` to disable.
        """
        raw = os.environ.get(
            "CFTURBO_MCP_DERIVED_RETENTION_DAYS", str(self.config.retention_days),
        )
        try:
            days = int(raw)
        except ValueError:
            days = DEFAULT_DERIVED_RETENTION_DAYS
        if days <= 0:
            return
        root = (self.config.state_dir / "derived").resolve()
        if not root.is_dir():
            return
        cutoff = time.time() - days * 86400
        for child in root.iterdir():
            try:
                resolved = child.resolve()
                resolved.relative_to(root)
                if (
                    child.is_dir()
                    and not child.is_symlink()
                    and child.stat().st_mtime < cutoff
                ):
                    shutil.rmtree(resolved, ignore_errors=True)
            except (OSError, ValueError):
                continue

    def derive_operating_point(
        self, source: Path, target_dir: Path, *, flow_rate_m3s: float | None = None,
        flow_rate_m3h: float | None = None, inlet_total_pressure_pa: float | None = None,
        rotational_speed_rpm: float | None = None,
    ) -> dict[str, Any]:
        """Create a validated derived case in a fresh target directory.

        All callers (standalone tool and curve points) go through this method,
        so expression/alias validation, include containment and post-write
        verification cannot drift between entry points.
        """
        source = source.resolve()
        info = inspect_spro(source)
        if not info["mesh_ready"]:
            raise SimericsRunError(
                f"sim_set_operating_point requires a GUI-saved mesh-ready SPRO; current state={info['mesh_state']}"
            )
        try:
            expression_updates, requested = normalize_operating_point({
                "flow_rate_m3s": flow_rate_m3s, "flow_rate_m3h": flow_rate_m3h,
                "inlet_total_pressure_pa": inlet_total_pressure_pa,
                "rotational_speed_rpm": rotational_speed_rpm,
            })
        except ValueError as exc:
            raise SimericsRunError(str(exc)) from exc
        sgrd_name = str(sole_sgrd_include(info)["name"])
        created = not target_dir.exists()
        try:
            target_spro = copy_mesh_case(source, info, target_dir)
            text = target_spro.read_text(encoding="utf-8")
            try:
                updated, changed = apply_expression_updates(text, expression_updates)
            except ValueError as exc:
                raise SimericsRunError(str(exc)) from exc
            target_spro.write_text(updated, encoding="utf-8", newline="\n")
            after = inspect_spro(target_spro)
            if not after["mesh_ready"]:
                raise SimericsRunError("derived operating-point case is unexpectedly not mesh-ready")
            for name, expected in expression_updates.items():
                actual = after["design_expressions"].get(name)
                if actual is None or not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-15):
                    raise SimericsRunError(
                        f"derived expression {name} did not take the requested value: "
                        f"expected {expected!r}, got {actual!r}"
                    )
        except Exception:
            if created:
                shutil.rmtree(target_dir, ignore_errors=True)
            raise
        target_sgrd = contained_path(target_dir, sgrd_name)
        return {
            "derived_id": target_dir.name, "source_spro": str(source), "case_spro": str(target_spro),
            "case_sgrd": str(target_sgrd), "requested": requested,
            "expression_updates": expression_updates, "expressions_changed": changed,
            "expressions_after": {name: after["design_expressions"].get(name) for name in expression_updates},
            "mesh_reused": True, "mesh_sgrd_sha256": sha256_file(target_sgrd),
            "case_spro_sha256": after["sha256"],
            "note": "Derived from GUI-saved SPRO+SGrd; no remesh needed for an operating-point-only change. Source is unchanged.",
        }

    def analyze_run(self, job_id: str, *, recent_window: int = 20) -> dict[str, Any]:
        self.jobs.store.recover_stale_jobs(job_id=job_id)
        job = self.jobs.store.require_job(job_id)
        if job.operation != "sim_run":
            raise SimericsRunError(f"sim_analyze requires a sim_run job, got {job.operation}")
        if job.state.value != "succeeded" or not isinstance(job.result, dict):
            raise SimericsRunError(f"sim_run job {job_id} is not succeeded; state={job.state.value}")
        outputs = job.result.get("outputs", {})
        report = analyze_history(
            Path(outputs["out"]), Path(outputs["integrals"]), Path(outputs["stderr"]),
            int(job.result["requested_iterations"]), recent_window=recent_window,
        )
        report["job_id"] = job_id
        return report

    def get_results(self, job_id: str) -> dict[str, Any]:
        self.jobs.store.recover_stale_jobs(job_id=job_id)
        job = self.jobs.store.require_job(job_id)
        if job.operation not in {"sim_mesh", "sim_run", "pump_curve_run"}:
            raise SimericsRunError(f"job {job_id} is not a Simerics mesh/run/curve job")
        data: dict[str, Any] = {
            "job_id": job.id, "operation": job.operation, "state": job.state.value,
            "available": job.state.value == "succeeded" and job.result is not None,
        }
        if job.result is not None:
            data.update(job.result)
        if job.error_code:
            data.update({"error_code": job.error_code, "error_message": job.error_message})
        return data

    def _attach(self, job_id: str, path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            self.jobs.store.attach_artifact(job_id, self.artifacts.put_file(path, role))

    def execute_mesh(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsMeshError("SimericsMP+.exe is not configured or missing")
        source = Path(job.payload["source_spro"])
        timeout_s = float(job.payload.get("timeout_s", 900))
        source_info = inspect_spro(source)
        if source_info["mesh_state"] != "needs_gui_first_mesh":
            raise SimericsMeshError(f"source SPRO state changed to {source_info['mesh_state']}")
        if source_info["missing_stls"] or source_info["invalid_references"]:
            raise SimericsMeshError("source SPRO contains missing or unsafe geometry references")
        work = self.config.jobs_dir / job_id / "work"
        with self.resource_guard(job_id):
            work.mkdir(parents=True, exist_ok=True)
            for name in source_info["stl_files"]:
                source_file = contained_path(source.parent, name)
                target_file = contained_path(work, name)
                target_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_file, target_file)
            dest_spro = work / source.name
            shutil.copyfile(source, dest_spro)
            optional = source.with_suffix(".sdsp")
            if optional.is_file():
                shutil.copyfile(optional, work / optional.name)
            stls = [contained_path(work, name) for name in source_info["stl_files"]]
            geo_digest = geometry_digest(stls)
            self._attach(job_id, source, "export.source.spro")
            self.jobs.store.update_job(job_id, stage="gui_meshing", progress=0.05,
                                        progress_message="SimericsMP+ GUI is importing geometry and building first mesh",
                                        solver_pid=None, next_poll_ms=2000)
            try:
                result = GuiMeshBuilder(self.config.simerics_plus_exe).build(
                    dest_spro, timeout_s=timeout_s,
                    should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                )
            finally:
                self._attach(job_id, work / "sim-gui.stdout.log", "mesh.gui.stdout.log")
                self._attach(job_id, work / "sim-gui.stderr.log", "mesh.gui.stderr.log")
            saved = inspect_spro(dest_spro)
            if not saved["mesh_ready"]:
                raise SimericsMeshError("GUI returned but saved SPRO is not an SGrd include case")
            sgrd = contained_path(work, str(sole_sgrd_include(saved)["name"]))
            if not sgrd.is_file() or sgrd.stat().st_size <= 1_000_000:
                raise SimericsMeshError("GUI-built SGrd is missing or implausibly small")
            self.jobs.store.update_job(job_id, stage="validating_mesh", progress=0.9,
                                        progress_message="Verifying rewritten include-SPRO and SGrd")
            self._attach(job_id, dest_spro, "mesh.case.spro")
            self._attach(job_id, sgrd, "mesh.sgrd")
            gui_stderr_path = work / "sim-gui.stderr.log"
            gui_stderr_text = gui_stderr_path.read_text(encoding="utf-8", errors="replace") if gui_stderr_path.is_file() else ""
            gui_diagnostics = [line.strip() for line in gui_stderr_text.splitlines() if line.strip()]
            return {
                "source_spro": str(source), "case_dir": str(work), "case_spro": str(dest_spro),
                "mesh_sgrd": str(sgrd), "sgrd_bytes": sgrd.stat().st_size, "sgrd_sha256": sha256_file(sgrd),
                "case_spro_sha256": saved["sha256"], "export_spro_sha256": source_info["sha256"],
                "geometry_sha256": geo_digest, "stl_count": len(stls),
                "stl_bytes": sum(item.stat().st_size for item in stls),
                "mesh_state": saved["mesh_state"], "gui": result,
                "gui_diagnostics": {
                    "lines": gui_diagnostics, "line_count": len(gui_diagnostics),
                    "note": "The GUI autorun may log transient MGI diagnostics while creating the SGrd. Acceptance requires the subsequent CLI run on the saved SGrd to have empty stderr.",
                },
            }

    def execute_run(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        source = Path(job.payload["source_spro"])
        iterations = int(job.payload.get("iterations", 500))
        timeout_s = float(job.payload.get("timeout_s", 1200))
        info = inspect_spro(source)
        if not info["mesh_ready"]:
            raise SimericsRunError(f"not mesh-ready: {info['mesh_state']}")
        work = self.config.jobs_dir / job_id / "work"
        with self.resource_guard(job_id):
            dest = copy_mesh_case(source, info, work)
            sgrd_name = str(sole_sgrd_include(info)["name"])
            sgrd_source = contained_path(source.parent, sgrd_name)
            mesh_sgrd_sha = sha256_file(sgrd_source)
            self._attach(job_id, source, "run.input.case.spro")
            self._attach(job_id, sgrd_source, "run.input.sgrd")
            self.jobs.store.update_job(job_id, stage="solving", progress=0.03,
                                        progress_message=f"SimericsMP+ background solver: {iterations} requested iterations",
                                        next_poll_ms=2000)
            stem = dest.stem
            out_path = work / f"{stem}.out"
            integrals_path = work / f"{stem}_integrals.txt"
            sres_path = work / f"{stem}.sres"
            stdout_path = work / "sim.stdout.log"
            stderr_path = work / "sim.stderr.log"

            def on_tick(elapsed: float) -> None:
                seen = 0
                try:
                    if out_path.is_file():
                        seen = out_path.read_text(encoding="utf-8", errors="replace").count("=== Iteration #")
                except OSError:
                    seen = 0
                progress = min(0.95, max(0.05, seen / max(1, iterations)))
                self.jobs.store.update_job(
                    job_id, progress=progress, progress_message=f"Solving: {seen}/{iterations} iterations, elapsed {elapsed:.0f}s",
                    next_poll_ms=2000,
                )

            runner = SimericsRunner(self.config.simerics_plus_exe)
            run_info: dict[str, Any] | None = None
            run_error: BaseException | None = None
            try:
                run_info = runner.run(
                    dest, iterations=iterations, timeout_s=timeout_s,
                    stdout_path=stdout_path, stderr_path=stderr_path, on_tick=on_tick,
                    should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                    on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
                )
            except BaseException as exc:
                run_error = exc
            finally:
                for path, role in (
                    (out_path, "run.out"), (integrals_path, "run.integrals.txt"),
                    (sres_path, "run.sres"), (work / f"{stem}_points.txt", "run.points.txt"),
                    (stdout_path, "run.stdout.log"), (stderr_path, "run.stderr.log"),
                ):
                    self._attach(job_id, path, role)
            if run_error is not None:
                raise run_error
            assert run_info is not None
            self.jobs.store.update_job(job_id, stage="parsing_results", progress=0.96,
                                        progress_message="Parsing .out, residuals and integrals table")
            if not out_path.is_file() or not integrals_path.is_file():
                raise SimericsRunError(
                    f"Simerics returned but expected result files are missing: out={out_path.is_file()} integrals={integrals_path.is_file()}"
                )
            assessment = assess_run(out_path, integrals_path, stderr_path, iterations)
            if not assessment["mechanical_ok"]:
                raise SimericsRunError("Simerics run failed integrity checks: " + "; ".join(assessment["issues"]))
            return {
                "source_spro": str(source), "run_dir": str(work), "run_spro": str(dest),
                "input_sgrd_sha256": mesh_sgrd_sha, "outputs": {
                    "out": str(out_path), "integrals": str(integrals_path), "sres": str(sres_path),
                    "points": str(work / f"{stem}_points.txt"), "stdout": str(stdout_path), "stderr": str(stderr_path),
                },
                "runner": run_info, **assessment,
            }
