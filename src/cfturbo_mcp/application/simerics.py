"""Minimal real Simerics loop: inspect case -> GUI mesh -> background run -> results."""

from __future__ import annotations

import math
import secrets
import shutil
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cfturbo_mcp.application.designs import DesignService
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import SimericsMeshError, SimericsRunError
from cfturbo_mcp.domain.jobs import JobRecord
from cfturbo_mcp.jobs.service import JobService
from cfturbo_mcp.ports.jobs import JobSubmitterPort
from cfturbo_mcp.ports.simerics import ResourceLockPort, SimericsPlatformPort
from cfturbo_mcp.ports.storage import ArtifactStorePort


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
    platform: SimericsPlatformPort,
    path: Path,
    info: dict[str, Any],
) -> dict[str, Any]:
    try:
        return platform.verify_mesh_binding(path, info)
    except ValueError as exc:
        raise SimericsRunError(f"mesh binding check failed: {exc}") from exc


def _pin_or_raise(
    platform: SimericsPlatformPort,
    path: Path,
    info: dict[str, Any],
) -> dict[str, str]:
    try:
        return platform.pin_input_files(path, info)
    except (OSError, ValueError) as exc:
        raise SimericsRunError(f"cannot pin Simerics case inputs: {exc}") from exc


def _mesh_manual_guidance(info: dict[str, Any]) -> list[str]:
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


class SimericsService:
    def __init__(
        self,
        config: ServerConfig,
        jobs: JobService,
        artifacts: ArtifactStorePort,
        launcher: JobSubmitterPort,
        platform: SimericsPlatformPort,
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
    def resource_guard(self, job_id: str):
        """Serialize all Simerics launches across workers for this state dir."""
        lock = self.lock_factory(self.config.runtime_dir / "locks" / "simerics.lock")
        last_wait_update = [-5.0]

        def on_wait(elapsed: float) -> None:
            if elapsed - last_wait_update[0] >= 2.0:
                last_wait_update[0] = elapsed
                self.jobs.store.update_job(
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

    def inspect_case(self, source_spro: str) -> dict[str, Any]:
        try:
            info = self.platform.inspect_spro(_absolute_spro(source_spro))
        except ValueError as exc:
            raise SimericsRunError(str(exc)) from exc
        info["manual_guidance"] = _mesh_manual_guidance(info)
        return info

    def adopt_gui_mesh(
        self,
        saved_spro: str,
        *,
        reference_spro: str | None = None,
    ) -> dict[str, Any]:
        """Validate and register a user-built GUI mesh without controlling the GUI."""
        saved = _absolute_spro(saved_spro)
        reference = _absolute_spro(reference_spro) if reference_spro is not None else None
        info = self.platform.inspect_spro(saved)
        if not info["mesh_ready"]:
            state = info["mesh_state"]
            if info["needs_gui_first_mesh"]:
                raise SimericsMeshError(
                    "saved_spro is still a fresh export awaiting the GUI-only first mesh "
                    f"(mesh_state={state}); open a prepared copy in the SimericsMP+ GUI, "
                    "finish the general volume mesh and save, then call sim_adopt_gui_mesh again"
                )
            raise SimericsMeshError(
                f"saved_spro is not a GUI-saved mesh-ready SPRO with one existing SGrd include (mesh_state={state})"
            )
        if info["mesh_binding"]["bound"]:
            raise SimericsMeshError("saved_spro already has a valid mesh binding; no manual adoption is needed")
        try:
            provenance = self.platform.resolve_mesh_source_provenance(saved, info, reference)
        except ValueError as exc:
            raise SimericsMeshError(str(exc)) from exc
        sgrd = self.platform.contained_path(saved.parent, str(self.platform.sole_sgrd_include(info)["name"]))
        if sgrd.stat().st_size <= 1_000_000:
            raise SimericsMeshError(
                f"GUI-saved SGrd is implausibly small ({sgrd.stat().st_size} bytes); "
                "confirm the GUI volume mesh finished and was saved"
            )
        case_id = f"case_{time.time_ns()}_{secrets.token_hex(4)}"
        target_dir = self.config.state_dir / "cases" / case_id
        target_dir.mkdir(parents=True, exist_ok=False)
        try:
            target_spro = self.platform.copy_mesh_case(saved, info, target_dir)
            after = self.platform.inspect_spro(target_spro)
            if not after["mesh_ready"]:
                raise SimericsMeshError("isolated adopted case is unexpectedly not mesh-ready")
            if after["sha256"] != info["sha256"]:
                raise SimericsMeshError("adopted SPRO copy differs from the inspected saved SPRO")
            target_sgrd = self.platform.contained_path(target_dir, str(self.platform.sole_sgrd_include(after)["name"]))
            sgrd_sha = self.platform.sha256_file(target_sgrd)
            manifest = self.platform.write_mesh_manifest(
                target_spro,
                export_spro_sha256=str(provenance["export_spro_sha256"]),
                geometry_sha256=str(provenance["geometry_sha256"]),
                stl_count=int(provenance["stl_count"]),
                design_id=(
                    provenance["design_origin"].get("design_id")
                    if isinstance(provenance.get("design_origin"), dict)
                    else None
                ),
                export_job_id=(
                    provenance["design_origin"].get("export_job_id")
                    if isinstance(provenance.get("design_origin"), dict)
                    else None
                ),
            )
            bound = self.platform.verify_mesh_binding(target_spro)
            origin = provenance.get("design_origin")
            if isinstance(origin, dict) and isinstance(origin.get("design_id"), str):
                self.designs.record_link(
                    origin["design_id"],
                    "manual_mesh_adoption",
                    artifact_sha256=after["sha256"],
                    details={
                        "case_id": case_id,
                        "case_spro": str(target_spro),
                        "case_spro_sha256": after["sha256"],
                        "mesh_sgrd": str(target_sgrd),
                        "sgrd_sha256": sgrd_sha,
                        "export_job_id": origin.get("export_job_id"),
                        "export_spro_sha256": provenance["export_spro_sha256"],
                        "geometry_sha256": provenance["geometry_sha256"],
                        "mesh_manifest": str(target_spro.with_name(target_spro.name + ".mesh-manifest.json")),
                    },
                )
            return {
                "case_id": case_id,
                "saved_spro": str(saved),
                "reference_spro": str(reference) if reference is not None else None,
                "case_dir": str(target_dir),
                "case_spro": str(target_spro),
                "mesh_sgrd": str(target_sgrd),
                "sgrd_bytes": target_sgrd.stat().st_size,
                "sgrd_sha256": sgrd_sha,
                "case_spro_sha256": after["sha256"],
                "mesh_state": after["mesh_state"],
                "mesh_bound": True,
                "mesh_manifest": manifest,
                "bound_manifest": bound,
                "provenance": provenance["provenance"],
                "export_spro_sha256": provenance["export_spro_sha256"],
                "geometry_sha256": provenance["geometry_sha256"],
                "stl_count": provenance["stl_count"],
                "source_baseline_path": provenance["source_baseline_path"],
                "design_id": origin.get("design_id") if isinstance(origin, dict) else None,
                "export_job_id": origin.get("export_job_id") if isinstance(origin, dict) else None,
            }
        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise

    def submit_mesh(self, source_spro: str, *, timeout_s: int = 900) -> JobRecord:
        path = _absolute_spro(source_spro)
        info = self.platform.inspect_spro(path)
        if info["mesh_state"] != "needs_gui_first_mesh":
            raise SimericsMeshError(
                "sim_mesh input must be a fresh exported SPRO with general mesh builds; "
                f"current state is {info['mesh_state']}"
            )
        if info["missing_stls"] or info["invalid_references"]:
            raise SimericsMeshError("export is missing STL files: " + ", ".join(info["missing_stls"][:5]))
        return self.launcher.submit(
            "sim_mesh",
            "simerics",
            {
                "source_spro": str(path),
                "timeout_s": int(timeout_s),
                "input_pins": _pin_or_raise(self.platform, path, info),
            },
        )

    def submit_run(
        self,
        source_spro: str,
        *,
        iterations: int = 500,
        timeout_s: int = 1200,
        save_result_interval: int | None = None,
    ) -> JobRecord:
        path = _absolute_spro(source_spro)
        info = self.platform.inspect_spro(path)
        if not info["mesh_ready"]:
            raise SimericsRunError(
                f"sim_run requires a GUI-saved mesh-ready SPRO "
                f"(current state={info['mesh_state']}); build the first mesh manually in the "
                "SimericsMP+ GUI from a sim_prepare_case snapshot, then call sim_adopt_gui_mesh"
            )
        binding = _require_mesh_binding(self.platform, path, info)
        provenance = _provenance_from_binding(binding)
        if not 1 <= iterations <= 100000:
            raise SimericsRunError("iterations must be between 1 and 100000")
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
        self.jobs.store.recover_stale_jobs(job_id=parent_job_id)
        parent = self.jobs.store.require_job(parent_job_id)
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
        if total_iterations > 100000:
            raise SimericsRunError("total_iterations must not exceed 100000")
        if save_result_interval is not None and not 1 <= save_result_interval <= 100000:
            raise SimericsRunError("save_result_interval must be between 1 and 100000")
        source = Path(str(parent.result.get("run_spro") or ""))
        if not source.is_file():
            raise SimericsRunError(f"parent run_spro is missing: {source}")
        info = self.platform.inspect_spro(source)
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

    def set_operating_point(
        self,
        source_spro: str,
        *,
        flow_rate_m3s: float | None = None,
        flow_rate_m3h: float | None = None,
        inlet_total_pressure_pa: float | None = None,
        rotational_speed_rpm: float | None = None,
    ) -> dict[str, Any]:
        path = _absolute_spro(source_spro)
        self.prune_expired_derived()
        derived_id = f"case_{time.time_ns()}_{secrets.token_hex(4)}"
        target_dir = self.config.state_dir / "derived" / derived_id
        return self.derive_operating_point(
            path,
            target_dir,
            flow_rate_m3s=flow_rate_m3s,
            flow_rate_m3h=flow_rate_m3h,
            inlet_total_pressure_pa=inlet_total_pressure_pa,
            rotational_speed_rpm=rotational_speed_rpm,
        )

    def prepare_case(self, source_spro: str) -> dict[str, Any]:
        """Create an immutable working snapshot and report the next valid operation."""
        path = _absolute_spro(source_spro)
        info = self.platform.inspect_spro(path)
        case_id = f"case_{time.time_ns()}_{secrets.token_hex(4)}"
        target_dir = self.config.state_dir / "cases" / case_id
        target_dir.mkdir(parents=True, exist_ok=False)
        try:
            if info["mesh_ready"]:
                target_spro = self.platform.copy_mesh_case(path, info, target_dir)
                after = self.platform.inspect_spro(target_spro)
                if not after["mesh_ready"]:
                    raise SimericsRunError("prepared case is unexpectedly not mesh-ready")
                sgrd = self.platform.contained_path(target_dir, str(self.platform.sole_sgrd_include(after)["name"]))
                return {
                    "case_id": case_id,
                    "source_spro": str(path),
                    "case_dir": str(target_dir),
                    "case_spro": str(target_spro),
                    "mesh_state": after["mesh_state"],
                    "mesh_ready": True,
                    "mesh_sgrd": str(sgrd),
                    "sgrd_sha256": self.platform.sha256_file(sgrd),
                    "case_spro_sha256": after["sha256"],
                    "mesh_bound": after["mesh_binding"]["bound"],
                    "design_id": after["mesh_binding"].get("design_id"),
                    "export_job_id": after["mesh_binding"].get("export_job_id"),
                }
            if info["mesh_state"] == "needs_gui_first_mesh":
                if info["missing_stls"] or info["invalid_references"]:
                    raise SimericsMeshError("export has missing or unsafe STL references")
                target_spro = target_dir / path.name
                shutil.copyfile(path, target_spro)
                stls = []
                for name in info["stl_files"]:
                    source_file = self.platform.contained_path(path.parent, name)
                    target_file = self.platform.contained_path(target_dir, name)
                    shutil.copyfile(source_file, target_file)
                    stls.append(target_file)
                optional = path.with_suffix(".sdsp")
                if optional.is_file():
                    shutil.copyfile(optional, target_dir / optional.name)
                source_provenance = self.platform.spro_provenance_path(path)
                if source_provenance.is_file():
                    shutil.copyfile(
                        source_provenance,
                        self.platform.spro_provenance_path(target_spro),
                    )
                after = self.platform.inspect_spro(target_spro)
                baseline = self.platform.write_mesh_source_baseline(target_spro, after)
                return {
                    "case_id": case_id,
                    "source_spro": str(path),
                    "case_dir": str(target_dir),
                    "case_spro": str(target_spro),
                    "mesh_state": after["mesh_state"],
                    "mesh_ready": False,
                    "stl_count": len(stls),
                    "geometry_sha256": self.platform.geometry_digest(stls),
                    "mesh_source_baseline": {
                        "export_spro_sha256": baseline["source_spro_sha256"],
                        "geometry_sha256": baseline["geometry_sha256"],
                        "stl_count": baseline["stl_count"],
                    },
                    "design_origin": baseline.get("design_origin"),
                }
            raise SimericsRunError(f"cannot prepare a case in state {info['mesh_state']}")
        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise

    def set_solver(
        self,
        source_spro: str,
        *,
        flow_relaxation_velocity: float | None = None,
        flow_relaxation_pressure: float | None = None,
        flow_numeric_velocity: str | None = None,
        flow_numeric_pressure: str | None = None,
        cavitation_model: str | None = None,
    ) -> dict[str, Any]:
        path = _absolute_spro(source_spro)
        info = self.platform.inspect_spro(path)
        if not info["mesh_ready"]:
            raise SimericsRunError(
                f"sim_set_solver requires a GUI-saved mesh-ready SPRO; current state={info['mesh_state']}"
            )
        _require_mesh_binding(self.platform, path, info)
        updates = {
            "flow_relaxation_velocity": flow_relaxation_velocity,
            "flow_relaxation_pressure": flow_relaxation_pressure,
            "flow_numeric_velocity": flow_numeric_velocity,
            "flow_numeric_pressure": flow_numeric_pressure,
            "cavitation_model": cavitation_model,
        }
        updates = {key: value for key, value in updates.items() if value is not None}
        if not updates:
            raise SimericsRunError("sim_set_solver requires at least one setting to change")
        self.prune_expired_derived()
        derived_id = f"case_{time.time_ns()}_{secrets.token_hex(4)}"
        target_dir = self.config.state_dir / "derived" / derived_id
        try:
            target_spro = self.platform.copy_mesh_case(path, info, target_dir)
            _require_mesh_binding(self.platform, target_spro, self.platform.inspect_spro(target_spro))
            text = target_spro.read_text(encoding="utf-8")
            try:
                updated, settings_after = self.platform.apply_solver_updates(text, updates)
            except ValueError as exc:
                raise SimericsRunError(str(exc)) from exc
            target_spro.write_text(updated, encoding="utf-8", newline="\n")
            after = self.platform.inspect_spro(target_spro)
            if not after["mesh_ready"]:
                raise SimericsRunError("solver-derived case unexpectedly lost mesh readiness")
            refreshed = self.platform.refresh_mesh_manifest_spro_hash(target_spro) or {}
            sgrd = self.platform.contained_path(target_dir, str(self.platform.sole_sgrd_include(after)["name"]))
            design_id = refreshed.get("design_id")
            if isinstance(design_id, str):
                self.designs.record_link(
                    design_id,
                    "solver_case",
                    artifact_sha256=after["sha256"],
                    details={
                        "derived_id": derived_id,
                        "case_spro": str(target_spro),
                        "case_spro_sha256": after["sha256"],
                        "source_spro": str(path),
                        "mesh_sgrd_sha256": self.platform.sha256_file(sgrd),
                        "export_job_id": refreshed.get("export_job_id"),
                        "solver_settings_after": settings_after,
                    },
                )
            return {
                "derived_id": derived_id,
                "source_spro": str(path),
                "case_spro": str(target_spro),
                "case_sgrd": str(sgrd),
                "requested_solver_changes": updates,
                "solver_settings_after": settings_after,
                "mesh_reused": True,
                "mesh_sgrd_sha256": self.platform.sha256_file(sgrd),
                "case_spro_sha256": after["sha256"],
                "design_id": design_id if isinstance(design_id, str) else None,
                "export_job_id": refreshed.get("export_job_id"),
            }
        except Exception:
            shutil.rmtree(target_dir, ignore_errors=True)
            raise

    def prune_expired_derived(self) -> None:
        """Best-effort TTL cleanup for standalone derived cases.

        Curve points live inside their job directory and are not governed by
        this TTL.  Set ``CFTURBO_MCP_DERIVED_RETENTION_DAYS=0`` to disable.
        """
        days = self.config.derived_retention_days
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
                if child.is_dir() and not child.is_symlink() and child.stat().st_mtime < cutoff:
                    shutil.rmtree(resolved, ignore_errors=True)
            except (OSError, ValueError):
                continue

    def derive_operating_point(
        self,
        source: Path,
        target_dir: Path,
        *,
        flow_rate_m3s: float | None = None,
        flow_rate_m3h: float | None = None,
        inlet_total_pressure_pa: float | None = None,
        rotational_speed_rpm: float | None = None,
    ) -> dict[str, Any]:
        """Create a validated derived case in a fresh target directory.

        All callers (standalone tool and curve points) go through this method,
        so expression/alias validation, include containment and post-write
        verification cannot drift between entry points.
        """
        source = source.resolve()
        info = self.platform.inspect_spro(source)
        if not info["mesh_ready"]:
            raise SimericsRunError(
                f"sim_set_operating_point requires a GUI-saved mesh-ready SPRO; current state={info['mesh_state']}"
            )
        _require_mesh_binding(self.platform, source, info)
        try:
            expression_updates, requested = self.platform.normalize_operating_point(
                {
                    "flow_rate_m3s": flow_rate_m3s,
                    "flow_rate_m3h": flow_rate_m3h,
                    "inlet_total_pressure_pa": inlet_total_pressure_pa,
                    "rotational_speed_rpm": rotational_speed_rpm,
                }
            )
        except ValueError as exc:
            raise SimericsRunError(str(exc)) from exc
        sgrd_name = str(self.platform.sole_sgrd_include(info)["name"])
        created = not target_dir.exists()
        try:
            target_spro = self.platform.copy_mesh_case(source, info, target_dir)
            _require_mesh_binding(self.platform, target_spro, self.platform.inspect_spro(target_spro))
            text = target_spro.read_text(encoding="utf-8")
            try:
                updated, changed = self.platform.apply_expression_updates(text, expression_updates)
            except ValueError as exc:
                raise SimericsRunError(str(exc)) from exc
            target_spro.write_text(updated, encoding="utf-8", newline="\n")
            after = self.platform.inspect_spro(target_spro)
            if not after["mesh_ready"]:
                raise SimericsRunError("derived operating-point case is unexpectedly not mesh-ready")
            refreshed = self.platform.refresh_mesh_manifest_spro_hash(target_spro) or {}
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
        target_sgrd = self.platform.contained_path(target_dir, sgrd_name)
        design_id = refreshed.get("design_id")
        if isinstance(design_id, str):
            self.designs.record_link(
                design_id,
                "operating_point_case",
                artifact_sha256=after["sha256"],
                details={
                    "derived_id": target_dir.name,
                    "case_spro": str(target_spro),
                    "case_spro_sha256": after["sha256"],
                    "source_spro": str(source),
                    "mesh_sgrd_sha256": self.platform.sha256_file(target_sgrd),
                    "export_job_id": refreshed.get("export_job_id"),
                    "expression_updates": expression_updates,
                    "expressions_changed": changed,
                },
            )
        return {
            "derived_id": target_dir.name,
            "source_spro": str(source),
            "case_spro": str(target_spro),
            "case_sgrd": str(target_sgrd),
            "requested": requested,
            "expression_updates": expression_updates,
            "expressions_changed": changed,
            "expressions_after": {name: after["design_expressions"].get(name) for name in expression_updates},
            "mesh_reused": True,
            "mesh_sgrd_sha256": self.platform.sha256_file(target_sgrd),
            "case_spro_sha256": after["sha256"],
            "design_id": design_id if isinstance(design_id, str) else None,
            "export_job_id": refreshed.get("export_job_id"),
            "note": (
                "Derived from GUI-saved SPRO+SGrd; no remesh needed for an operating-point-only "
                "change. Source is unchanged."
            ),
        }

    def analyze_run(
        self,
        job_id: str,
        *,
        recent_window: int = 20,
        history_job_ids: list[str] | None = None,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        self.jobs.store.recover_stale_jobs(job_id=job_id)
        job = self.jobs.store.require_job(job_id)
        if job.operation not in {"sim_run", "sim_continue"}:
            raise SimericsRunError(f"sim_analyze requires a sim_run/sim_continue job, got {job.operation}")
        if job.state.value != "succeeded" or not isinstance(job.result, dict):
            raise SimericsRunError(f"sim_run job {job_id} is not succeeded; state={job.state.value}")
        chain: list[JobRecord] = []
        if history_job_ids is None:
            chain = [job]
        else:
            if not history_job_ids:
                raise SimericsRunError("history_job_ids must be non-empty when supplied")
            if history_job_ids[-1] != job_id:
                raise SimericsRunError("history_job_ids is ordered root-to-latest and must end with job_id")
            if len(history_job_ids) > 256 or len(set(history_job_ids)) != len(history_job_ids):
                raise SimericsRunError("history_job_ids must contain at most 256 distinct job ids")
            previous: JobRecord | None = None
            for history_id in history_job_ids:
                stage = self.jobs.store.require_job(history_id)
                if stage.operation not in {"sim_run", "sim_continue"}:
                    raise SimericsRunError(f"history stage {history_id} is not a sim_run/sim_continue job")
                if stage.state.value != "succeeded" or not isinstance(stage.result, dict):
                    raise SimericsRunError(f"history stage {history_id} is not a succeeded simulation")
                if previous is None:
                    if stage.operation != "sim_run":
                        raise SimericsRunError("history_job_ids must begin with the root sim_run job")
                else:
                    if stage.operation != "sim_continue":
                        raise SimericsRunError(f"history stage {history_id} must be a sim_continue job")
                    if stage.parent_job_id != previous.id:
                        raise SimericsRunError(f"history stage {history_id} does not continue {previous.id}")
                    if stage.payload.get("parent_job_id") not in {None, previous.id}:
                        raise SimericsRunError(f"history stage {history_id} payload has a different parent")
                    if not isinstance(previous.result, dict):
                        raise SimericsRunError(f"history stage {previous.id} has no result mapping")
                    previous_last = previous.result.get("last_iteration")
                    if previous_last is not None and stage.result.get("restart_from_iteration") != previous_last:
                        raise SimericsRunError(
                            f"history stage {history_id} does not restart from iteration {previous_last}"
                        )
                chain.append(stage)
                previous = stage
        stage_results: list[dict[str, Any]] = []
        for stage in chain:
            assert isinstance(stage.result, dict)
            stage_results.append(
                {
                    **stage.result,
                    "job_id": stage.id,
                    "operation": stage.operation,
                }
            )
        report = self.platform.analyze_history_chain(stage_results, recent_window=recent_window)
        report["job_id"] = job_id
        report["history_job_ids"] = [stage.id for stage in chain]
        report["history_selection"] = "explicit" if history_job_ids is not None else "single_job_only"
        report["provenance"] = job.result.get("provenance")
        try:
            report["series"] = self.platform.build_bounded_history(
                stage_results,
                first_n=first_n,
                last_n=last_n,
                iteration_start=iteration_start,
                iteration_end=iteration_end,
                max_rows=max_rows,
            )
        except ValueError as exc:
            report["series"] = {"available": False, "reason": str(exc), "rows": [], "sources": []}
        return report

    def get_results(
        self,
        job_id: str,
        *,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        self.jobs.store.recover_stale_jobs(job_id=job_id)
        job = self.jobs.store.require_job(job_id)
        if job.operation not in {"sim_mesh", "sim_run", "sim_continue", "pump_curve_run", "pump_npsh_run"}:
            raise SimericsRunError(f"job {job_id} is not a Simerics mesh/run/experiment job")
        data: dict[str, Any] = {
            "job_id": job.id,
            "operation": job.operation,
            "state": job.state.value,
            "available": job.state.value == "succeeded" and job.result is not None,
        }
        if job.result is not None:
            data.update(job.result)
        if job.error_code:
            data.update({"error_code": job.error_code, "error_message": job.error_message})
        requested_slice = bool(first_n or last_n or iteration_start is not None or iteration_end is not None)
        if requested_slice:
            if job.operation not in {"sim_run", "sim_continue"} or not isinstance(job.result, dict):
                data["series"] = {
                    "available": False,
                    "reason": "series slices are available for succeeded sim_run/sim_continue jobs only",
                    "rows": [],
                    "sources": [],
                }
            else:
                try:
                    data["series"] = self.platform.build_bounded_history(
                        [{**job.result, "job_id": job.id}],
                        first_n=first_n,
                        last_n=last_n,
                        iteration_start=iteration_start,
                        iteration_end=iteration_end,
                        max_rows=max_rows,
                    )
                except ValueError as exc:
                    data["series"] = {
                        "available": False,
                        "reason": str(exc),
                        "rows": [],
                        "sources": [],
                    }
        return data

    def inspect_results(
        self,
        result_path: str,
        *,
        integrals_path: str | None = None,
        stderr_path: str | None = None,
        requested_iterations: int | None = None,
        recent_window: int = 20,
        first_n: int = 0,
        last_n: int = 0,
        iteration_start: int | None = None,
        iteration_end: int | None = None,
        max_rows: int = 100,
    ) -> dict[str, Any]:
        """Inspect existing Simerics outputs by path; no job or mutation required."""
        out_path = _absolute_result_file(result_path, "result_path")
        if out_path.suffix.lower() != ".out":
            raise SimericsRunError("result_path must point to a Simerics .out file")
        if integrals_path is not None:
            integrals_file: Path | None = _absolute_result_file(integrals_path, "integrals_path")
        else:
            candidate = out_path.with_name(f"{out_path.stem}_integrals.txt")
            integrals_file = candidate if candidate.is_file() else None
        if stderr_path is not None:
            stderr_file: Path | None = _absolute_result_file(stderr_path, "stderr_path")
        else:
            stderr_file = None
            for candidate in (
                out_path.parent / "sim.stderr.log",
                out_path.with_name(out_path.stem + ".stderr.log"),
            ):
                if candidate.is_file():
                    stderr_file = candidate.resolve()
                    break
        report = self.platform.inspect_result_files(
            out_path,
            integrals_path=integrals_file,
            stderr_path=stderr_file,
            requested_iterations=requested_iterations,
            recent_window=recent_window,
        )
        sres_path = out_path.with_suffix(".sres")
        report["companion_files"] = {
            "sres": {
                "path": str(sres_path),
                "exists": sres_path.is_file(),
                "bytes": sres_path.stat().st_size if sres_path.is_file() else None,
            }
        }
        if integrals_file is None:
            report["series"] = {
                "available": False,
                "reason": "series require the integrals table",
                "rows": [],
                "sources": [],
            }
        else:
            try:
                report["series"] = self.platform.build_bounded_history(
                    [
                        {
                            "source_id": "path",
                            "outputs": {
                                "out": str(out_path),
                                "integrals": str(integrals_file),
                                "stderr": str(stderr_file) if stderr_file is not None else None,
                            },
                        }
                    ],
                    first_n=first_n,
                    last_n=last_n,
                    iteration_start=iteration_start,
                    iteration_end=iteration_end,
                    max_rows=max_rows,
                )
            except ValueError as exc:
                report["series"] = {
                    "available": False,
                    "reason": str(exc),
                    "rows": [],
                    "sources": [],
                }
        return report

    def _attach(self, job_id: str, path: Path, role: str) -> None:
        if path.is_file() and path.stat().st_size > 0:
            self.jobs.store.attach_artifact(job_id, self.artifacts.put_file(path, role))

    def execute_mesh(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsMeshError("SimericsMP+.exe is not configured or missing")
        source = Path(job.payload["source_spro"])
        timeout_s = float(job.payload.get("timeout_s", 900))
        pins = job.payload.get("input_pins")
        if not isinstance(pins, dict) or not pins:
            raise SimericsMeshError("mesh job has no pinned input snapshot")
        work = self.config.jobs_dir / job_id / "work"
        with self.resource_guard(job_id):
            work.mkdir(parents=True, exist_ok=True)
            dest_spro = work / source.name
            try:
                self.platform.copy_pinned_files(source.parent, work, pins)
            except (OSError, ValueError) as exc:
                raise SimericsMeshError(f"cannot create pinned mesh input: {exc}") from exc
            source_info = self.platform.inspect_spro(dest_spro)
            if source_info["mesh_state"] != "needs_gui_first_mesh":
                raise SimericsMeshError(f"pinned mesh input state is {source_info['mesh_state']}")
            if source_info["missing_stls"] or source_info["invalid_references"]:
                raise SimericsMeshError("pinned mesh input has missing or unsafe geometry references")
            stls = [self.platform.contained_path(work, name) for name in source_info["stl_files"]]
            geo_digest = self.platform.geometry_digest(stls)
            export_spro_sha = source_info["sha256"]
            self._attach(job_id, dest_spro, "export.source.spro")
            self.jobs.store.update_job(
                job_id,
                stage="gui_meshing",
                progress=0.05,
                progress_message="SimericsMP+ GUI is importing geometry and building first mesh",
                solver_pid=None,
                next_poll_ms=2000,
            )
            try:
                result = self.platform.build_mesh(
                    dest_spro,
                    timeout_s=timeout_s,
                    should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                )
            finally:
                self._attach(job_id, work / "sim-gui.stdout.log", "mesh.gui.stdout.log")
                self._attach(job_id, work / "sim-gui.stderr.log", "mesh.gui.stderr.log")
            saved = self.platform.inspect_spro(dest_spro)
            if not saved["mesh_ready"]:
                raise SimericsMeshError("GUI returned but saved SPRO is not an SGrd include case")
            sgrd = self.platform.contained_path(work, str(self.platform.sole_sgrd_include(saved)["name"]))
            if not sgrd.is_file() or sgrd.stat().st_size <= 1_000_000:
                raise SimericsMeshError("GUI-built SGrd is missing or implausibly small")
            self.jobs.store.update_job(
                job_id,
                stage="validating_mesh",
                progress=0.9,
                progress_message="Verifying rewritten include-SPRO and SGrd",
            )
            self._attach(job_id, dest_spro, "mesh.case.spro")
            self._attach(job_id, sgrd, "mesh.sgrd")
            sgrd_sha = self.platform.sha256_file(sgrd)
            manifest = self.platform.write_mesh_manifest(
                dest_spro,
                export_spro_sha256=export_spro_sha,
                geometry_sha256=geo_digest,
                stl_count=len(stls),
            )
            self._attach(job_id, dest_spro.with_name(dest_spro.name + ".mesh-manifest.json"), "mesh.manifest.json")
            gui_stderr_path = work / "sim-gui.stderr.log"
            gui_stderr_text = (
                gui_stderr_path.read_text(encoding="utf-8", errors="replace") if gui_stderr_path.is_file() else ""
            )
            gui_diagnostics = [line.strip() for line in gui_stderr_text.splitlines() if line.strip()]
            return {
                "source_spro": str(source),
                "case_dir": str(work),
                "case_spro": str(dest_spro),
                "mesh_sgrd": str(sgrd),
                "sgrd_bytes": sgrd.stat().st_size,
                "sgrd_sha256": sgrd_sha,
                "case_spro_sha256": saved["sha256"],
                "export_spro_sha256": export_spro_sha,
                "geometry_sha256": geo_digest,
                "stl_count": len(stls),
                "stl_bytes": sum(item.stat().st_size for item in stls),
                "mesh_state": saved["mesh_state"],
                "mesh_manifest": manifest,
                "gui": result,
                "gui_diagnostics": {"lines": gui_diagnostics, "line_count": len(gui_diagnostics)},
            }

    def execute_run(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.store.require_job(job_id)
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
            info = self.platform.inspect_spro(dest)
            if not info["mesh_ready"]:
                raise SimericsRunError(f"pinned run input is not mesh-ready: {info['mesh_state']}")
            _require_mesh_binding(self.platform, dest, info)
            sgrd_name = str(self.platform.sole_sgrd_include(info)["name"])
            sgrd_target = self.platform.contained_path(work, sgrd_name)
            mesh_sgrd_sha = self.platform.sha256_file(sgrd_target)
            input_spro_sha = info["sha256"]
            self._attach(job_id, dest, "run.input.case.spro")
            self._attach(job_id, sgrd_target, "run.input.sgrd")
            self.jobs.store.update_job(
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
                self.jobs.store.update_job(
                    job_id,
                    progress=progress,
                    progress_message=f"Solving: {seen}/{iterations} iterations, elapsed {elapsed:.0f}s",
                    next_poll_ms=2000,
                )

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
                    on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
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
            self.jobs.store.update_job(
                job_id,
                stage="parsing_results",
                progress=0.96,
                progress_message="Parsing .out, residuals and integrals table",
            )
            if not out_path.is_file() or not integrals_path.is_file():
                raise SimericsRunError(
                    "Simerics returned but expected result files are missing: "
                    f"out={out_path.is_file()} integrals={integrals_path.is_file()}"
                )
            assessment = self.platform.assess_run(out_path, integrals_path, stderr_path, iterations)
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
        job = self.jobs.store.require_job(job_id)
        if self.config.simerics_plus_exe is None or not self.config.simerics_plus_exe.is_file():
            raise SimericsRunError("SimericsMP+.exe is not configured or missing")
        parent_id = str(job.payload["parent_job_id"])
        parent = self.jobs.store.require_job(parent_id)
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
            info = self.platform.inspect_spro(dest)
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
            self.jobs.store.update_job(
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
                self.jobs.store.update_job(
                    job_id,
                    progress=progress,
                    progress_message=(
                        f"Continuing: {from_iteration + seen}/{total_iterations} total iterations, "
                        f"elapsed {elapsed:.0f}s"
                    ),
                    next_poll_ms=2000,
                )

            run_info: dict[str, Any] | None = None
            run_error: BaseException | None = None
            # On a .sres restart Simerics' share iteration attribute is the
            # number of ADDITIONAL iterations for this stage, not an absolute
            # limit.  The API's total_iterations remains the final iteration
            # number the caller wants to reach.
            additional_iterations = total_iterations - from_iteration
            try:
                run_info = self.platform.run_solver(
                    dest,
                    iterations=additional_iterations,
                    timeout_s=timeout_s,
                    save_result_interval=int(save_interval) if save_interval is not None else None,
                    stdout_path=stdout_path,
                    stderr_path=stderr_path,
                    on_tick=on_tick,
                    should_cancel=lambda: self.jobs.cancellation_requested(job_id),
                    on_start=lambda pid: self.jobs.store.update_job(job_id, solver_pid=pid),
                    restart_from=sres_dest,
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
            run_info["stage_added_iteration_limit"] = additional_iterations
            run_info["total_iterations_requested"] = total_iterations
            self.jobs.store.update_job(
                job_id,
                stage="parsing_results",
                progress=0.96,
                progress_message="Parsing continuation .out, residuals and integrals",
            )
            if not out_path.is_file() or not integrals_path.is_file():
                raise SimericsRunError("Simerics continuation returned but expected result files are missing")
            assessment = self.platform.assess_run(out_path, integrals_path, stderr_path, total_iterations)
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
