"""Simerics solver submission, execution and explicit continuation."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.designs.service import DesignService
from cfturbo_mcp.modules.jobs.models import JobRecord
from cfturbo_mcp.modules.jobs.ports import JobRuntimePort, JobSubmitterPort
from cfturbo_mcp.modules.simerics.common import (
    _absolute_spro,
    _inspect_spro,
    _pin_or_raise,
    _provenance_from_binding,
    _require_mesh_binding,
)
from cfturbo_mcp.modules.simerics.limits import MAX_RUN_ITERATIONS, MAX_TOTAL_ITERATIONS
from cfturbo_mcp.modules.simerics.ports import ResourceLockPort, SimericsRunPlatformPort
from cfturbo_mcp.shared.errors import SimericsRunError
from cfturbo_mcp.shared.ports import ArtifactStorePort


class SimericsRunService:
    def __init__(
        self,
        config: ServerConfig,
        jobs: JobRuntimePort,
        artifacts: ArtifactStorePort,
        launcher: JobSubmitterPort,
        platform: SimericsRunPlatformPort,
        lock_factory: Callable[[Path], ResourceLockPort],
        designs: DesignService,
    ) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.launcher = launcher
        self.platform = platform
        self.lock_factory = lock_factory
        self.designs = designs

    @contextmanager
    def resource_guard(self, job_id: str) -> Iterator[None]:
        """Serialize all Simerics launches across workers for this state dir."""
        lock = self.lock_factory(self.config.runtime_dir / "locks" / "simerics.lock")
        last_wait_update = [-5.0]

        def on_wait(elapsed: float) -> None:
            if elapsed - last_wait_update[0] >= 2.0:
                last_wait_update[0] = elapsed
                self.jobs.update_job(
                    job_id,
                    stage="waiting_for_simerics_resource",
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

    def submit_run(
        self,
        source_spro: str,
        *,
        iterations: int = 500,
        timeout_s: int = 1200,
        save_result_interval: int | None = None,
    ) -> JobRecord:
        path = _absolute_spro(source_spro)
        info = _inspect_spro(self.platform, path)
        if not info["mesh_ready"]:
            raise SimericsRunError(
                f"sim_run requires a GUI-saved mesh-ready SPRO "
                f"(current state={info['mesh_state']}); build the first mesh manually in the "
                "SimericsMP+ GUI from a sim_prepare_case snapshot, then call sim_adopt_gui_mesh"
            )
        binding = _require_mesh_binding(self.platform, path, info)
        provenance = _provenance_from_binding(binding)
        if not 1 <= iterations <= MAX_RUN_ITERATIONS:
            raise SimericsRunError(f"iterations must be between 1 and {MAX_RUN_ITERATIONS}")
        if save_result_interval is not None and not 1 <= save_result_interval <= 100000:
            raise SimericsRunError("save_result_interval must be between 1 and 100000")
        return self.launcher.submit(
            "sim_run",
            "simerics",
            {
                "source_spro": str(path),
                "iterations": int(iterations),
                "timeout_s": int(timeout_s),
                "save_result_interval": save_result_interval,
                "input_pins": _pin_or_raise(self.platform, path, info),
                "source_spro_sha256": info["sha256"],
                "provenance": provenance,
            },
        )

    def submit_continue(
        self,
        parent_job_id: str,
        *,
        total_iterations: int,
        timeout_s: int = 1200,
        save_result_interval: int | None = None,
    ) -> JobRecord:
        self.jobs.recover_stale_jobs(job_id=parent_job_id)
        parent = self.jobs.require_job(parent_job_id)
        if parent.operation not in {"sim_run", "sim_continue"}:
            raise SimericsRunError(f"sim_continue parent must be a sim_run or sim_continue job, got {parent.operation}")
        if parent.state.value != "succeeded" or not isinstance(parent.result, dict):
            raise SimericsRunError(f"parent job {parent_job_id} is not a succeeded simulation")
        completed = int(parent.result.get("last_iteration") or 0)
        previous_limit = int(parent.result.get("requested_iterations") or completed)
        if completed < 1:
            raise SimericsRunError("parent simulation has no completed iterations to restart from")
        if total_iterations <= previous_limit or total_iterations <= completed:
            raise SimericsRunError(
                f"total_iterations must exceed both parent's completed iteration {completed} "
                f"and previous requested limit {previous_limit}"
            )
        if total_iterations > MAX_TOTAL_ITERATIONS:
            raise SimericsRunError(f"total_iterations must not exceed {MAX_TOTAL_ITERATIONS}")
        if save_result_interval is not None and not 1 <= save_result_interval <= 100000:
            raise SimericsRunError("save_result_interval must be between 1 and 100000")
        source = Path(str(parent.result.get("run_spro") or ""))
        if not source.is_file():
            raise SimericsRunError(f"parent run_spro is missing: {source}")
        info = _inspect_spro(self.platform, source)
        if not info["mesh_ready"]:
            raise SimericsRunError(f"parent run_spro is not mesh-ready: {info['mesh_state']}")
        binding = _require_mesh_binding(self.platform, source, info)
        provenance = parent.result.get("provenance")
        if not isinstance(provenance, dict) or not isinstance(provenance.get("design_id"), str):
            provenance = _provenance_from_binding(binding)
        sres_source = Path(str(parent.result.get("outputs", {}).get("sres") or ""))
        if not sres_source.is_file() or sres_source.stat().st_size <= 0:
            raise SimericsRunError(f"parent restart file .sres is missing or empty: {sres_source}")
        return self.launcher.submit(
            "sim_continue",
            "simerics",
            {
                "parent_job_id": parent_job_id,
                "from_iteration": completed,
                "total_iterations": int(total_iterations),
                "timeout_s": int(timeout_s),
                "save_result_interval": save_result_interval,
                "input_pins": _pin_or_raise(self.platform, source, info),
                "restart_sres_sha256": self.platform.sha256_file(sres_source),
                "provenance": provenance,
            },
            parent_job_id=parent_job_id,
        )

    def _attach(self, job_id: str, path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            self.jobs.attach_artifact(job_id, self.artifacts.put_file(path, role))

    def _run_solver_stage(
        self,
        job_id: str,
        dest: Path,
        *,
        iterations: int,
        timeout_s: float,
        save_interval: Any,
        on_tick: Callable[[float], None],
        restart_from: Path | None = None,
    ) -> tuple[dict[str, Any], Path, Path, Path, Path, Path]:
        """Launch one solver stage and attach the same artifact set in every path."""
        work = dest.parent
        stem = dest.stem
        out_path = work / f"{stem}.out"
        integrals_path = work / f"{stem}_integrals.txt"
        sres_path = work / f"{stem}.sres"
        stdout_path = work / "sim.stdout.log"
        stderr_path = work / "sim.stderr.log"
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
                on_tick=on_tick,
                should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                on_start=lambda pid: self.jobs.update_job(job_id, solver_pid=pid),
                restart_from=restart_from,
            )
        except BaseException as exc:
            run_error = exc
        finally:
            for path, role in (
                (out_path, "run.out"),
                (integrals_path, "run.integrals.txt"),
                (sres_path, "run.sres"),
                (work / f"{stem}_points.txt", "run.points.txt"),
                (stdout_path, "run.stdout.log"),
                (stderr_path, "run.stderr.log"),
                (dest, "run.effective.case.spro"),
                (dest.with_name(dest.name + ".mesh-manifest.json"), "run.effective.manifest.json"),
            ):
                self._attach(job_id, path, role)
        if run_error is not None:
            raise run_error
        assert run_info is not None
        if not out_path.is_file() or not integrals_path.is_file():
            raise SimericsRunError(
                "Simerics returned but expected result files are missing: "
                f"out={out_path.is_file()} integrals={integrals_path.is_file()}"
            )
        return run_info, out_path, integrals_path, sres_path, stdout_path, stderr_path

    def execute_run(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.require_job(job_id)
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        source = Path(job.payload["source_spro"])
        iterations = int(job.payload.get("iterations", 500))
        timeout_s = float(job.payload.get("timeout_s", 1200))
        save_interval = job.payload.get("save_result_interval")
        pins = job.payload.get("input_pins")
        if not isinstance(pins, dict) or not pins:
            raise SimericsRunError("sim_run job has no pinned input snapshot")
        work = self.config.jobs_dir / job_id / "work"
        with self.resource_guard(job_id):
            try:
                self.platform.copy_pinned_files(source.parent, work, pins)
            except (OSError, ValueError) as exc:
                raise SimericsRunError(f"cannot create pinned run input: {exc}") from exc
            dest = work / source.name
            info = _inspect_spro(self.platform, dest)
            if not info["mesh_ready"]:
                raise SimericsRunError(f"pinned run input is not mesh-ready: {info['mesh_state']}")
            _require_mesh_binding(self.platform, dest, info)
            sgrd_name = str(self.platform.sole_sgrd_include(info)["name"])
            sgrd_target = self.platform.contained_path(work, sgrd_name)
            mesh_sgrd_sha = self.platform.sha256_file(sgrd_target)
            input_spro_sha = info["sha256"]
            self._attach(job_id, dest, "run.input.case.spro")
            self._attach(job_id, sgrd_target, "run.input.sgrd")
            self.jobs.update_job(
                job_id,
                stage="solving",
                progress=0.03,
                progress_message=f"SimericsMP+ background solver: {iterations} requested iterations",
                next_poll_ms=2000,
            )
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
                self.jobs.update_job(
                    job_id,
                    progress=progress,
                    progress_message=f"Solving: {seen}/{iterations} iterations, elapsed {elapsed:.0f}s",
                    next_poll_ms=2000,
                )

            run_info, out_path, integrals_path, sres_path, stdout_path, stderr_path = self._run_solver_stage(
                job_id,
                dest,
                iterations=iterations,
                timeout_s=timeout_s,
                save_interval=save_interval,
                on_tick=on_tick,
            )
            self.jobs.update_job(
                job_id,
                stage="parsing_results",
                progress=0.96,
                progress_message="Parsing .out, residuals and integrals table",
            )
            try:
                assessment = self.platform.assess_run(out_path, integrals_path, stderr_path, iterations)
            except (OSError, ValueError) as exc:
                raise SimericsRunError(f"cannot parse Simerics run results: {exc}") from exc
            if not assessment["mechanical_ok"]:
                raise SimericsRunError("Simerics run failed integrity checks: " + "; ".join(assessment["issues"]))
            provenance = job.payload.get("provenance")
            if isinstance(provenance, dict) and isinstance(provenance.get("design_id"), str):
                self.designs.record_link(
                    provenance["design_id"],
                    "simulation_run",
                    job_id=job_id,
                    artifact_sha256=self.platform.sha256_file(out_path),
                    details={
                        "operation": "sim_run",
                        "run_dir": str(work),
                        "run_spro": str(dest),
                        "input_spro_sha256": input_spro_sha,
                        "input_sgrd_sha256": mesh_sgrd_sha,
                        "outputs": {
                            "out": str(out_path),
                            "integrals": str(integrals_path),
                            "sres": str(sres_path),
                        },
                        "requested_iterations": iterations,
                        "first_iteration": assessment["first_iteration"],
                        "last_iteration": assessment["last_iteration"],
                        "provenance": provenance,
                    },
                )
            return {
                "source_spro": str(source),
                "run_dir": str(work),
                "run_spro": str(dest),
                "input_spro_sha256": input_spro_sha,
                "input_sgrd_sha256": mesh_sgrd_sha,
                "outputs": {
                    "out": str(out_path),
                    "integrals": str(integrals_path),
                    "sres": str(sres_path),
                    "points": str(work / f"{stem}_points.txt"),
                    "stdout": str(stdout_path),
                    "stderr": str(stderr_path),
                },
                "runner": run_info,
                **assessment,
                "provenance": provenance,
            }

    def execute_continue(self, job_id: str) -> dict[str, Any]:
        """Resume a prior solved case from its .sres, raising only the total iteration limit."""
        job = self.jobs.require_job(job_id)
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        parent_id = str(job.payload["parent_job_id"])
        parent = self.jobs.require_job(parent_id)
        if parent.state.value != "succeeded" or not isinstance(parent.result, dict):
            raise SimericsRunError(f"parent job {parent_id} is not a succeeded simulation")
        previous = parent.result
        from_iteration = int(previous.get("last_iteration") or 0)
        total_iterations = int(job.payload["total_iterations"])
        timeout_s = float(job.payload.get("timeout_s", 1200))
        save_interval = job.payload.get("save_result_interval")
        source = Path(previous["run_spro"])
        prior_outputs = previous.get("outputs", {})
        sres_source = Path(prior_outputs.get("sres", ""))
        if not sres_source.is_file() or sres_source.stat().st_size <= 0:
            raise SimericsRunError(f"parent restart file .sres is missing or empty: {sres_source}")
        pins = job.payload.get("input_pins")
        if not isinstance(pins, dict) or not pins:
            raise SimericsRunError("sim_continue job has no pinned parent snapshot")
        expected_restart_sha = job.payload.get("restart_sres_sha256")
        if not isinstance(expected_restart_sha, str) or not expected_restart_sha:
            raise SimericsRunError("sim_continue job has no pinned parent .sres digest")
        work = self.config.jobs_dir / job_id / "work"
        with self.resource_guard(job_id):
            try:
                self.platform.copy_pinned_files(source.parent, work, pins)
            except (OSError, ValueError) as exc:
                raise SimericsRunError(f"cannot create pinned continuation input: {exc}") from exc
            dest = work / source.name
            info = _inspect_spro(self.platform, dest)
            if not info["mesh_ready"]:
                raise SimericsRunError(f"pinned continuation input is not mesh-ready: {info['mesh_state']}")
            _require_mesh_binding(self.platform, dest, info)
            sres_dest = dest.with_suffix(".sres")
            try:
                shutil.copyfile(sres_source, sres_dest)
            except OSError as exc:
                raise SimericsRunError(f"cannot snapshot parent .sres: {exc}") from exc
            sgrd_name = str(self.platform.sole_sgrd_include(info)["name"])
            sgrd_target = self.platform.contained_path(work, sgrd_name)
            mesh_sgrd_sha = self.platform.sha256_file(sgrd_target)
            restart_sha = self.platform.sha256_file(sres_dest)
            if restart_sha != expected_restart_sha:
                raise SimericsRunError("parent .sres changed after continuation was submitted")
            self._attach(job_id, sres_dest, "continue.restart.sres")
            self._attach(job_id, dest, "continue.input.case.spro")
            self._attach(job_id, sgrd_target, "continue.input.sgrd")
            self.jobs.update_job(
                job_id,
                stage="continuing",
                progress=0.03,
                progress_message=f"Resuming from iteration {from_iteration} toward total limit {total_iterations}",
                next_poll_ms=2000,
            )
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
                progress = min(
                    0.95,
                    max(from_iteration / max(1, total_iterations), (from_iteration + seen) / max(1, total_iterations)),
                )
                self.jobs.update_job(
                    job_id,
                    progress=progress,
                    progress_message=(
                        f"Continuing: {from_iteration + seen}/{total_iterations} total iterations, "
                        f"elapsed {elapsed:.0f}s"
                    ),
                    next_poll_ms=2000,
                )

            # On a .sres restart Simerics' share iteration attribute is the
            # number of ADDITIONAL iterations for this stage, not an absolute
            # limit. The API's total_iterations remains the final requested limit.
            additional_iterations = total_iterations - from_iteration
            run_info, out_path, integrals_path, sres_path, stdout_path, stderr_path = self._run_solver_stage(
                job_id,
                dest,
                iterations=additional_iterations,
                timeout_s=timeout_s,
                save_interval=save_interval,
                on_tick=on_tick,
                restart_from=dest.with_suffix(".sres"),
            )
            run_info["stage_added_iteration_limit"] = additional_iterations
            run_info["total_iterations_requested"] = total_iterations
            self.jobs.update_job(
                job_id,
                stage="parsing_results",
                progress=0.96,
                progress_message="Parsing continuation .out, residuals and integrals",
            )
            try:
                assessment = self.platform.assess_run(out_path, integrals_path, stderr_path, total_iterations)
            except (OSError, ValueError) as exc:
                raise SimericsRunError(f"cannot parse Simerics continuation results: {exc}") from exc
            if not assessment["mechanical_ok"]:
                raise SimericsRunError(
                    "Simerics continuation failed integrity checks: " + "; ".join(assessment["issues"])
                )
            if assessment["first_iteration"] != from_iteration + 1:
                raise SimericsRunError(
                    f"continuation did not resume after iteration {from_iteration}: "
                    f"first output iteration is {assessment['first_iteration']}"
                )
            provenance = job.payload.get("provenance")
            if isinstance(provenance, dict) and isinstance(provenance.get("design_id"), str):
                self.designs.record_link(
                    provenance["design_id"],
                    "simulation_continue",
                    job_id=job_id,
                    artifact_sha256=self.platform.sha256_file(out_path),
                    details={
                        "operation": "sim_continue",
                        "parent_job_id": parent_id,
                        "run_dir": str(work),
                        "run_spro": str(dest),
                        "input_spro_sha256": info["sha256"],
                        "input_sgrd_sha256": mesh_sgrd_sha,
                        "outputs": {
                            "out": str(out_path),
                            "integrals": str(integrals_path),
                            "sres": str(sres_path),
                        },
                        "restart_from_iteration": from_iteration,
                        "requested_total_iterations": total_iterations,
                        "first_iteration": assessment["first_iteration"],
                        "last_iteration": assessment["last_iteration"],
                        "provenance": provenance,
                    },
                )
            return {
                "source_spro": str(source),
                "run_dir": str(work),
                "run_spro": str(dest),
                "parent_job_id": parent_id,
                "restart_from_iteration": from_iteration,
                "restart_sres_sha256": restart_sha,
                "input_spro_sha256": info["sha256"],
                "input_sgrd_sha256": mesh_sgrd_sha,
                "outputs": {
                    "out": str(out_path),
                    "integrals": str(integrals_path),
                    "sres": str(sres_path),
                    "points": str(work / f"{stem}_points.txt"),
                    "stdout": str(stdout_path),
                    "stderr": str(stderr_path),
                },
                "runner": run_info,
                **assessment,
                "provenance": provenance,
            }
