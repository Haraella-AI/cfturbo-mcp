"""Simerics case inspection, manual-mesh adoption and immutable derived cases."""

from __future__ import annotations

import math
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.designs.service import DesignService
from cfturbo_mcp.modules.jobs.ports import JobRuntimePort, JobSubmitterPort
from cfturbo_mcp.modules.simerics.common import (
    _absolute_spro,
    _inspect_spro,
    _mesh_manual_guidance,
    _require_mesh_binding,
)
from cfturbo_mcp.modules.simerics.ports import SimericsCasePlatformPort
from cfturbo_mcp.shared.errors import SimericsMeshError, SimericsRunError
from cfturbo_mcp.shared.ports import ArtifactStorePort


class SimericsCaseService:
    def __init__(
        self,
        config: ServerConfig,
        jobs: JobRuntimePort,
        artifacts: ArtifactStorePort,
        launcher: JobSubmitterPort,
        platform: SimericsCasePlatformPort,
        designs: DesignService,
    ) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.launcher = launcher
        self.platform = platform
        self.designs = designs

    def inspect_case(self, source_spro: str) -> dict[str, Any]:
        try:
            info = _inspect_spro(self.platform, _absolute_spro(source_spro))
        except ValueError as exc:
            raise SimericsRunError(str(exc)) from exc
        result: dict[str, Any] = dict(info)
        result["manual_guidance"] = _mesh_manual_guidance(info)
        return result

    def adopt_gui_mesh(
        self,
        saved_spro: str,
        *,
        reference_spro: str | None = None,
    ) -> dict[str, Any]:
        """Validate and register a user-built GUI mesh without controlling the GUI."""
        saved = _absolute_spro(saved_spro)
        reference = _absolute_spro(reference_spro) if reference_spro is not None else None
        info = _inspect_spro(self.platform, saved)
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
            after = _inspect_spro(self.platform, target_spro)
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
        info = _inspect_spro(self.platform, path)
        case_id = f"case_{time.time_ns()}_{secrets.token_hex(4)}"
        target_dir = self.config.state_dir / "cases" / case_id
        target_dir.mkdir(parents=True, exist_ok=False)
        try:
            if info["mesh_ready"]:
                target_spro = self.platform.copy_mesh_case(path, info, target_dir)
                after = _inspect_spro(self.platform, target_spro)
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
                    "manual_guidance": _mesh_manual_guidance(after),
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
                after = _inspect_spro(self.platform, target_spro)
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
                    "manual_guidance": _mesh_manual_guidance(after),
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
        info = _inspect_spro(self.platform, path)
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
            _require_mesh_binding(self.platform, target_spro, _inspect_spro(self.platform, target_spro))
            text = target_spro.read_text(encoding="utf-8")
            try:
                updated, settings_after = self.platform.apply_solver_updates(text, updates)
            except ValueError as exc:
                raise SimericsRunError(str(exc)) from exc
            target_spro.write_text(updated, encoding="utf-8", newline="\n")
            after = _inspect_spro(self.platform, target_spro)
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
        job_id: str | None = None,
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
        info = _inspect_spro(self.platform, source)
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
            _require_mesh_binding(self.platform, target_spro, _inspect_spro(self.platform, target_spro))
            text = target_spro.read_text(encoding="utf-8")
            try:
                updated, changed = self.platform.apply_expression_updates(text, expression_updates)
            except ValueError as exc:
                raise SimericsRunError(str(exc)) from exc
            target_spro.write_text(updated, encoding="utf-8", newline="\n")
            after = _inspect_spro(self.platform, target_spro)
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
                job_id=job_id,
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
