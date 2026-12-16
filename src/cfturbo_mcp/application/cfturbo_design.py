"""First real engineering use cases: CFturbo design-point update and export."""

from __future__ import annotations

import math
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from cfturbo_mcp.application.designs import DesignService
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.domain.errors import (
    ParameterError,
    SourceProjectError,
    WorkflowValidationError,
)
from cfturbo_mcp.domain.jobs import JobRecord
from cfturbo_mcp.domain.parameters import (
    PARAMETERS,
    Number,
    canonicalize_updates,
    realize_requested,
)
from cfturbo_mcp.jobs.service import JobService
from cfturbo_mcp.ports.cfturbo import CfturboCodecPort
from cfturbo_mcp.ports.desktop import TerminalPort
from cfturbo_mcp.ports.jobs import JobSubmitterPort
from cfturbo_mcp.ports.simerics import SimericsPlatformPort
from cfturbo_mcp.ports.storage import ArtifactStorePort


def _source_path(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SourceProjectError("source_cft must be an absolute path to a CFturbo .cft project")
    if path.suffix.lower() != ".cft":
        raise SourceProjectError("source_cft must have the .cft suffix")
    if not path.is_file():
        raise SourceProjectError(f"CFturbo source project does not exist: {path}")
    return path.resolve()


class CfturboDesignService:
    def __init__(
        self,
        config: ServerConfig,
        jobs: JobService,
        artifacts: ArtifactStorePort,
        terminal: TerminalPort,
        launcher: JobSubmitterPort,
        codec: CfturboCodecPort,
        platform: SimericsPlatformPort,
        designs: DesignService,
    ) -> None:
        self.config = config
        self.jobs = jobs
        self.artifacts = artifacts
        self.terminal = terminal
        self.launcher = launcher
        self.codec = codec
        self.platform = platform
        self.designs = designs

    def parameters(self) -> dict[str, Any]:
        return {
            "parameters": [item.public_dict() for item in PARAMETERS],
            "notes": [
                "Only unit-explicit parameters validated against CFturbo 2026.2 are listed.",
                "Geometry inputs follow CFturbo design modes and constraints; CFturbo may auto-adjust "
                "inputs. Inspect realized values and observed geometry in the design.",
            ],
        }

    def submit_update(
        self,
        updates: dict[str, Number],
        *,
        source_cft: str | None = None,
        parent_design_id: str | None = None,
        label: str | None = None,
        timeout_s: int = 120,
    ) -> JobRecord:
        if source_cft is None and parent_design_id is None:
            raise SourceProjectError("provide source_cft or parent_design_id")
        try:
            canonicalize_updates(updates)
        except (TypeError, ValueError) as exc:
            raise ParameterError(str(exc)) from exc
        if parent_design_id is not None:
            parent = self.designs.require(parent_design_id)
            source = self.designs.immutable_path(parent.id)
            if source_cft is not None:
                supplied = _source_path(source_cft)
                if self.platform.sha256_file(supplied) != parent.artifact.sha256:
                    raise ParameterError("source_cft does not match the immutable project of parent_design_id")
        else:
            if source_cft is None:
                raise SourceProjectError("source_cft is required without parent_design_id")
            source = _source_path(source_cft)
        clean_label = None if label is None else label.strip() or None
        if clean_label is not None and len(clean_label) > 160:
            raise ParameterError("label must be at most 160 characters")
        payload = {
            "source_cft": str(source),
            "updates": dict(updates),
            "timeout_s": int(timeout_s),
            "source_cft_sha256": self.platform.sha256_file(source),
            "parent_design_id": parent_design_id,
            "label": clean_label,
        }
        return self.launcher.submit("cft_apply_updates", "cfturbo", payload)

    def submit_export(
        self,
        source_cft: str | None = None,
        *,
        design_id: str | None = None,
        timeout_s: int = 240,
    ) -> JobRecord:
        if source_cft is None and design_id is None:
            raise SourceProjectError("provide source_cft or design_id")
        if design_id is not None:
            design = self.designs.require(design_id)
            source = self.designs.immutable_path(design.id)
            if source_cft is not None:
                supplied = _source_path(source_cft)
                if self.platform.sha256_file(supplied) != design.artifact.sha256:
                    raise ParameterError("source_cft does not match the immutable project of design_id")
        else:
            if source_cft is None:
                raise SourceProjectError("source_cft is required without design_id")
            source = _source_path(source_cft)
        payload = {
            "source_cft": str(source),
            "timeout_s": int(timeout_s),
            "source_cft_sha256": self.platform.sha256_file(source),
            "design_id": design_id,
        }
        return self.launcher.submit("cft_export_simerics", "cfturbo", payload)

    def _work_dir(self, job_id: str) -> Path:
        path = self.config.jobs_dir / job_id / "work"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def execute_update(self, job_id: str) -> dict[str, Any]:
        job = self.job_store().require_job(job_id)
        payload = job.payload
        source = Path(payload["source_cft"])
        updates: dict[str, Number] = payload["updates"]
        timeout_s = float(payload.get("timeout_s", 120))
        try:
            canonical, requested_keys = canonicalize_updates(updates)
        except (TypeError, ValueError) as exc:
            raise ParameterError(str(exc)) from exc
        work = self._work_dir(job_id)
        input_copy = work / "input.cft"
        shutil.copyfile(source, input_copy)
        expected_source = payload.get("source_cft_sha256")
        if expected_source is not None and self.platform.sha256_file(input_copy) != expected_source:
            raise WorkflowValidationError("source .cft changed after this job was submitted")
        version = self.codec.read_version(input_copy)
        output_name = "updated.cft"
        batch_text = self.codec.render_update_batch(
            input_file="input.cft",
            output_file=output_name,
            updates_internal=canonical,
            version=version,
        )
        (work / "update.cft-batch").write_text(batch_text, encoding="utf-8", newline="\n")
        source_artifact = self.artifacts.put_file(input_copy, "input.source.cft")
        self.job_store().attach_artifact(job_id, source_artifact)
        self.job_store().update_job(
            job_id,
            stage="dispatching_cfturbo",
            progress=0.1,
            progress_message="Waiting for interactive Windows Terminal worker",
            next_poll_ms=1000,
        )
        response = self.terminal.execute(
            "cfturbo.batch_update",
            {
                "working_dir": str(work),
                "batch_file": "update.cft-batch",
                "log_file": "cf-turbo-cli.log",
                "stdout_file": "cf-turbo.stdout.log",
                "stderr_file": "cf-turbo.stderr.log",
            },
            timeout_s=timeout_s,
            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
        )
        if response.get("status") == "timeout":
            raise WorkflowValidationError(str(response.get("error") or "CFturbo update timed out"))
        self.job_store().update_job(
            job_id,
            stage="validating_result",
            progress=0.75,
            progress_message="Parsing .cft-res and validating artifacts",
        )
        result_file = work / "input.cft-res"
        output_file = work / output_name
        if not result_file.is_file():
            raise WorkflowValidationError("CFturbo did not produce the expected .cft-res file")
        try:
            parsed = self.codec.parse_result(result_file)
        except Exception as exc:
            raise WorkflowValidationError(f"cannot parse .cft-res: {exc}") from exc
        if parsed["state"] != "success":
            raise WorkflowValidationError(f"CFturbo Save action state is {parsed['state']!r}, not 'success'")
        if not output_file.is_file() or output_file.stat().st_size == 0:
            raise WorkflowValidationError("CFturbo did not write a non-empty updated .cft file")
        raw_values = parsed.get("values")
        if not isinstance(raw_values, dict):
            raise WorkflowValidationError("CFturbo .cft-res has no realized-value mapping")
        realized_internal: dict[str, Number] = {
            str(key): (int(value) if isinstance(value, int) else float(value)) for key, value in raw_values.items()
        }
        try:
            project = self.codec.parse_project_values(output_file)
        except ValueError as exc:
            raise WorkflowValidationError(f"cannot parse saved CFturbo project: {exc}") from exc
        project_version = str(project.get("version") or "")
        if project_version.split(".")[:2] != version.split(".")[:2]:
            raise WorkflowValidationError(
                f"saved CFturbo project version {project_version!r} does not match input {version!r}"
            )
        project_values = project.get("values", {})
        assert isinstance(project_values, dict)
        for element_id, expected_value in realized_internal.items():
            actual_value = project_values.get(element_id)
            if actual_value is None or not math.isclose(
                float(actual_value),
                float(expected_value),
                rel_tol=1e-9,
                abs_tol=1e-12,
            ):
                raise WorkflowValidationError(
                    f"saved project value for {element_id} ({actual_value!r}) does not match "
                    f"the realized .cft-res value ({expected_value!r})"
                )
        realized = realize_requested(requested_keys, realized_internal)
        missing_realized = [key for key in requested_keys if key not in realized]
        if missing_realized:
            raise WorkflowValidationError("CFturbo result omitted realized values for: " + ", ".join(missing_realized))
        adjusted = {}
        for key in requested_keys:
            requested_value = float(updates[key])
            diff = realized[key] - requested_value
            if abs(diff) > max(abs(requested_value) * 1e-9, 1e-10):
                adjusted[key] = {"requested": requested_value, "realized": realized[key]}

        attached = []
        attached.append(self.artifacts.put_file(output_file, "design.updated.cft"))
        attached.append(self.artifacts.put_file(result_file, "design.result.cft-res"))
        for name in ("cf-turbo-cli.log", "cf-turbo.stdout.log", "cf-turbo.stderr.log", "update.log"):
            candidate = work / name
            if candidate.is_file():
                attached.append(self.artifacts.put_file(candidate, "log." + name))
        for artifact in attached:
            self.job_store().attach_artifact(job_id, artifact)
        warning_lines: list[str] = []
        update_log = work / "update.log"
        if update_log.is_file():
            warning_lines = [
                line.strip()
                for line in update_log.read_text(encoding="utf-8", errors="replace").splitlines()
                if "[WARN]" in line or "[ERROR]" in line
            ][:100]
        recorded_design_id = None
        parent_design_id = payload.get("parent_design_id")
        if parent_design_id is not None:
            design_record = self.designs.record_update(
                parent_design_id=parent_design_id,
                output_cft=output_file,
                job_id=job_id,
                requested={key: updates[key] for key in requested_keys},
                realized=realized,
                adjusted=adjusted,
                label=payload.get("label"),
            )
            recorded_design_id = design_record.id
        return {
            "source_cft": str(source),
            "output_cft": str(output_file),
            "result_file": str(result_file),
            "requested": {key: float(updates[key]) for key in requested_keys},
            "realized": realized,
            "adjusted": adjusted,
            "cf_fturbo_batch_state": parsed["state"],
            "terminal_duration_ms": response.get("duration_ms"),
            "process_exit_code_is_diagnostic_only": response.get("returncode"),
            "design_id": recorded_design_id,
            "parent_design_id": parent_design_id,
            "cf_turbo_warning_lines": warning_lines,
        }

    def execute_export(self, job_id: str) -> dict[str, Any]:
        job = self.job_store().require_job(job_id)
        source = Path(job.payload["source_cft"])
        timeout_s = float(job.payload.get("timeout_s", 240))
        work = self._work_dir(job_id)
        input_copy = work / "input.cft"
        shutil.copyfile(source, input_copy)
        expected_source = job.payload.get("source_cft_sha256")
        if expected_source is not None and self.platform.sha256_file(input_copy) != expected_source:
            raise WorkflowValidationError("source .cft changed after this export was submitted")
        source_artifact = self.artifacts.put_file(input_copy, "input.source.cft")
        self.job_store().attach_artifact(job_id, source_artifact)
        self.job_store().update_job(
            job_id,
            stage="dispatching_cfturbo",
            progress=0.05,
            progress_message="Waiting for interactive Windows Terminal worker",
            next_poll_ms=1000,
        )
        response = self.terminal.execute(
            "cfturbo.export",
            {
                "working_dir": str(work),
                "project_file": "input.cft",
                "log_file": "cf-turbo-export-cli.log",
                "stdout_file": "cf-turbo-export.stdout.log",
                "stderr_file": "cf-turbo-export.stderr.log",
            },
            timeout_s=timeout_s,
            should_cancel=lambda: self.jobs.cancellation_requested(job_id),
        )
        if response.get("status") == "timeout":
            raise WorkflowValidationError(str(response.get("error") or "CFturbo export timed out"))
        self.job_store().update_job(
            job_id,
            stage="validating_export",
            progress=0.85,
            progress_message="Checking export success marker and generated files",
        )
        spro = work / "input.spro"
        sdsp = work / "input.sdsp"
        stl_files = sorted(work.glob("input_*.stl"))
        success_marker = False
        for name in ("cf-turbo-export-cli.log", "cf-turbo-export.stdout.log", "input.log"):
            candidate = work / name
            if candidate.is_file():
                text = candidate.read_text(encoding="utf-8", errors="replace")
                if "Export completed successfully!" in text:
                    success_marker = True
                    break
        if not success_marker:
            raise WorkflowValidationError("CFturbo export success marker not found in logs")
        if not spro.is_file() or spro.stat().st_size == 0:
            raise WorkflowValidationError("Simerics .spro was not exported")
        if not sdsp.is_file() or sdsp.stat().st_size == 0 or not stl_files:
            raise WorkflowValidationError("CFturbo export is incomplete: .sdsp or STL files are missing")
        try:
            ET.parse(sdsp)
        except (ET.ParseError, OSError) as exc:
            raise WorkflowValidationError(f"exported .sdsp is not valid XML: {exc}") from exc
        if any(stl.stat().st_size == 0 for stl in stl_files):
            raise WorkflowValidationError("CFturbo export contains an empty STL file")
        try:
            exported = self.platform.inspect_spro(spro)
        except ValueError as exc:
            raise WorkflowValidationError(f"exported .spro cannot be inspected: {exc}") from exc
        if (
            exported["mesh_state"] != "needs_gui_first_mesh"
            or exported["missing_stls"]
            or exported["invalid_references"]
            or exported["stl_count"] < 1
        ):
            raise WorkflowValidationError("exported .spro is not a complete fresh GUI-mesh-ready export")
        artifacts = [self.artifacts.put_file(spro, "simerics.spro"), self.artifacts.put_file(sdsp, "simerics.sdsp")]
        for index, stl in enumerate(stl_files, 1):
            artifacts.append(self.artifacts.put_file(stl, f"simerics.stl.{index:02d}"))
        for artifact in artifacts:
            self.job_store().attach_artifact(job_id, artifact)
        design_id = job.payload.get("design_id")
        design_origin: dict[str, Any] | None = None
        provenance_file: str | None = None
        if design_id is not None:
            design = self.designs.require(design_id)
            geometry_sha = self.platform.geometry_digest(stl_files)
            design_origin = self.platform.write_spro_provenance(
                spro,
                {
                    "design_id": design.id,
                    "export_job_id": job_id,
                    "design_sha256": design.artifact.sha256,
                    "export_spro_sha256": exported["sha256"],
                    "geometry_sha256": geometry_sha,
                    "stl_count": len(stl_files),
                },
            )
            provenance_path = self.platform.spro_provenance_path(spro)
            provenance_file = str(provenance_path)
            self.job_store().attach_artifact(
                job_id,
                self.artifacts.put_file(provenance_path, "export.provenance.json"),
            )
            self.designs.record_link(
                design.id,
                "export",
                job_id=job_id,
                artifact_sha256=str(exported["sha256"]),
                details={
                    "export_job_id": job_id,
                    "export_dir": str(work),
                    "spro": str(spro),
                    "sdsp": str(sdsp),
                    "stl_count": len(stl_files),
                    "geometry_sha256": geometry_sha,
                    "design_origin": {key: value for key, value in design_origin.items() if key != "schema_version"},
                },
            )
        return {
            "source_cft": str(source),
            "export_dir": str(work),
            "spro": str(spro),
            "sdsp": str(sdsp),
            "stl_count": len(stl_files),
            "stl_bytes": sum(item.stat().st_size for item in stl_files),
            "spro_bytes": spro.stat().st_size,
            "export_completed_marker": True,
            "terminal_duration_ms": response.get("duration_ms"),
            "process_exit_code_is_diagnostic_only": response.get("returncode"),
            "design_id": design_id,
            "export_job_id": job_id,
            "design_origin": design_origin,
            "provenance_file": provenance_file,
        }

    def job_store(self):
        # Kept as a method so this service is easy to construct in tests.
        return self.jobs.store
