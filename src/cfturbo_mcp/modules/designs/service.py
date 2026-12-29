"""Design snapshot registration, inspection and immutable candidate lineage."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cfturbo_mcp.modules.designs.models import DesignLinkKind, DesignLinkRecord, DesignRecord
from cfturbo_mcp.modules.designs.ports import DesignRepository
from cfturbo_mcp.modules.jobs.models import utc_now
from cfturbo_mcp.shared.artifacts import ArtifactRef
from cfturbo_mcp.shared.errors import (
    DesignArtifactError,
    ParameterError,
    SourceProjectError,
)
from cfturbo_mcp.shared.parameters import (
    Number,
    assess_project_batch_parameters,
    describe_project_values,
)
from cfturbo_mcp.shared.ports import ArtifactStorePort, CfturboCodecPort, FileHashingPort


def _project_path(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SourceProjectError("source_cft must be an absolute path to a CFturbo .cft project")
    if path.suffix.lower() != ".cft":
        raise SourceProjectError("source_cft must have the .cft suffix")
    if not path.is_file():
        raise SourceProjectError(f"CFturbo source project does not exist: {path}")
    return path.resolve()


def _label(value: str | None, fallback: str) -> str:
    label = (value or "").strip() or fallback
    if len(label) > 160:
        raise ParameterError("label must be at most 160 characters")
    return label


def _note(value: str | None) -> str | None:
    if value is None:
        return None
    note = value.strip()
    if len(note) > 2000:
        raise ParameterError("note must be at most 2000 characters")
    return note or None


class DesignService:
    def __init__(
        self,
        store: DesignRepository,
        artifacts: ArtifactStorePort,
        codec: CfturboCodecPort,
        platform: FileHashingPort,
    ) -> None:
        self.store = store
        self.artifacts = artifacts
        self.codec = codec
        self.platform = platform

    def register(self, source_cft: str, *, label: str | None = None, note: str | None = None) -> dict[str, Any]:
        path = _project_path(source_cft)
        reference = self.artifacts.put_file(path, "design.cft")
        if not self.artifacts.verify(reference):
            raise DesignArtifactError("registered CFturbo snapshot failed hash verification")
        project_version = self._read_version(reference)
        record = DesignRecord(
            id=self.store.new_id(),
            parent_design_id=None,
            label=_label(label, path.stem),
            note=_note(note),
            origin="register",
            artifact=reference,
            version=project_version,
            created_at=utc_now(),
        )
        self.store.insert(record)
        return self._inspect_record(record)

    def fork(self, parent_design_id: str, *, label: str | None = None, note: str | None = None) -> dict[str, Any]:
        parent = self.store.require(parent_design_id)
        self._verify_artifact(parent.artifact)
        record = DesignRecord(
            id=self.store.new_id(),
            parent_design_id=parent.id,
            label=_label(label, f"{parent.label} candidate"),
            note=_note(note),
            origin="fork",
            artifact=parent.artifact,
            version=parent.version,
            created_at=utc_now(),
            changes={"operation": "fork"},
        )
        self.store.insert(record)
        return self._inspect_record(record)

    def register_manualized(
        self,
        source_cft: Path,
        *,
        label: str | None = None,
        note: str | None = None,
        parent_design_id: str | None = None,
        changes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        path = _project_path(str(source_cft))
        parent = None
        if parent_design_id is not None:
            parent = self.store.require(parent_design_id)
            self._verify_artifact(parent.artifact)
        fallback = f"{parent.label} · manual"[:160] if parent is not None else path.stem
        reference = self.artifacts.put_file(path, "design.cft")
        if not self.artifacts.verify(reference):
            raise DesignArtifactError("manualized CFturbo snapshot failed hash verification")
        record = DesignRecord(
            id=self.store.new_id(),
            parent_design_id=parent.id if parent is not None else None,
            label=_label(label, fallback),
            note=_note(note),
            origin="manualize",
            artifact=reference,
            version=self._read_version(reference),
            created_at=utc_now(),
            changes={"manualization": changes or {}},
        )
        self.store.insert(record)
        return self._inspect_record(record)

    def record_update(
        self,
        *,
        parent_design_id: str,
        output_cft: Path,
        job_id: str,
        requested: dict[str, Number],
        realized: dict[str, Number],
        adjusted: dict[str, Any],
        label: str | None = None,
        geometry_diff: dict[str, Any] | None = None,
        mode_consistency: dict[str, Any] | None = None,
        cf_turbo_hints: list[str] | None = None,
        performance_1d: dict[str, Any] | None = None,
        geometry_constraints: dict[str, Any] | None = None,
        manual_unlock: dict[str, Any] | None = None,
    ) -> DesignRecord:
        existing = self.store.get_by_job(job_id)
        if existing is not None:
            return existing
        changes = self._update_changes(
            requested=requested,
            realized=realized,
            adjusted=adjusted,
            geometry_diff=geometry_diff,
            mode_consistency=mode_consistency,
            cf_turbo_hints=cf_turbo_hints,
            performance_1d=performance_1d,
            geometry_constraints=geometry_constraints,
            manual_unlock=manual_unlock,
        )
        return self._record_update_record(
            parent_design_id=parent_design_id,
            output_cft=output_cft,
            job_id=job_id,
            label=label,
            fallback_suffix=f"update {job_id[-8:]}",
            changes=changes,
        )

    def record_candidate(
        self,
        *,
        parent_design_id: str,
        output_cft: Path,
        job_id: str,
        candidate_index: int,
        candidate_label: str | None = None,
        requested: dict[str, Number],
        realized: dict[str, Number],
        adjusted: dict[str, Any],
        geometry_diff: dict[str, Any] | None = None,
        mode_consistency: dict[str, Any] | None = None,
        cf_turbo_hints: list[str] | None = None,
        performance_1d: dict[str, Any] | None = None,
        geometry_constraints: dict[str, Any] | None = None,
        manual_unlock: dict[str, Any] | None = None,
    ) -> DesignRecord:
        parent = self.store.require(parent_design_id)
        changes = self._update_changes(
            requested=requested,
            realized=realized,
            adjusted=adjusted,
            geometry_diff=geometry_diff,
            mode_consistency=mode_consistency,
            cf_turbo_hints=cf_turbo_hints,
            performance_1d=performance_1d,
            geometry_constraints=geometry_constraints,
            manual_unlock=manual_unlock,
        )
        changes["candidate_index"] = candidate_index
        if candidate_label is not None:
            changes["candidate_label"] = candidate_label
        label = f"{parent.label} · {candidate_label}"[:160] if candidate_label else None
        return self._record_update_record(
            parent_design_id=parent_design_id,
            output_cft=output_cft,
            job_id=job_id,
            label=label,
            fallback_suffix=f"candidate {candidate_index:03d}",
            changes=changes,
        )

    @staticmethod
    def _update_changes(
        *,
        requested: dict[str, Number],
        realized: dict[str, Number],
        adjusted: dict[str, Any],
        geometry_diff: dict[str, Any] | None,
        mode_consistency: dict[str, Any] | None,
        cf_turbo_hints: list[str] | None,
        performance_1d: dict[str, Any] | None,
        geometry_constraints: dict[str, Any] | None,
        manual_unlock: dict[str, Any] | None,
    ) -> dict[str, Any]:
        changes: dict[str, Any] = {
            "requested": requested,
            "realized": realized,
            "adjusted": adjusted,
        }
        if geometry_diff:
            changes["geometry_diff"] = geometry_diff
        if mode_consistency is not None:
            changes["mode_consistency"] = mode_consistency
        if cf_turbo_hints:
            changes["cf_turbo_hints"] = cf_turbo_hints
        if performance_1d is not None:
            changes["performance_1d_summary"] = {
                key: performance_1d[key]
                for key in ("evidence_level", "source", "units", "design_point", "interpolation")
                if key in performance_1d
            }
        if geometry_constraints is not None:
            changes["geometry_constraints"] = geometry_constraints
        if manual_unlock is not None:
            changes["manual_unlock"] = manual_unlock
        if performance_1d is not None or geometry_constraints is not None:
            changes["evidence_level"] = "1D"
        return changes

    def _record_update_record(
        self,
        *,
        parent_design_id: str,
        output_cft: Path,
        job_id: str,
        label: str | None,
        fallback_suffix: str,
        changes: dict[str, Any],
    ) -> DesignRecord:
        parent = self.store.require(parent_design_id)
        self._verify_artifact(parent.artifact)
        reference = self.artifacts.put_file(output_cft, "design.cft")
        if not self.artifacts.verify(reference):
            raise DesignArtifactError("updated CFturbo snapshot failed hash verification")
        record = DesignRecord(
            id=self.store.new_id(),
            parent_design_id=parent.id,
            label=_label(label, f"{parent.label} · {fallback_suffix}"),
            origin="update",
            artifact=reference,
            version=self._read_version(reference),
            created_at=utc_now(),
            created_by_job_id=job_id,
            changes=changes,
        )
        # Visible only after the creating job succeeds in the same SQLite
        # transaction; a crash cannot expose a successful-looking candidate.
        self.store.insert(record, active=False)
        return record

    def require(self, design_id: str) -> DesignRecord:
        return self.store.require(design_id)

    def record_link(
        self,
        design_id: str,
        kind: DesignLinkKind,
        *,
        job_id: str | None = None,
        artifact_sha256: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record a successful export/case/simulation association explicitly."""
        self.store.require(design_id)
        record = DesignLinkRecord(
            link_id=0,
            design_id=design_id,
            kind=kind,
            job_id=job_id,
            artifact_sha256=artifact_sha256,
            created_at=utc_now(),
            details=details or {},
        )
        return self.store.insert_link(record, active=job_id is None).model_dump(mode="json")

    def links(self, design_id: str) -> list[dict[str, Any]]:
        self.store.require(design_id)
        return [item.model_dump(mode="json") for item in self.store.links(design_id)]

    def immutable_path(self, design_id: str) -> Path:
        record = self.store.require(design_id)
        self._verify_artifact(record.artifact)
        return self.artifacts.full_path(record.artifact)

    def _verify_artifact(self, reference: ArtifactRef) -> None:
        if not self.artifacts.verify(reference):
            raise DesignArtifactError(f"design artifact failed verification: {reference.path} ({reference.sha256})")

    def _read_version(self, reference: ArtifactRef) -> str:
        try:
            return self.codec.read_version(self.artifacts.full_path(reference))
        except ValueError as exc:
            raise DesignArtifactError(str(exc)) from exc

    def inspect(self, *, design_id: str | None = None, source_cft: str | None = None) -> dict[str, Any]:
        if (design_id is None) == (source_cft is None):
            raise ParameterError("provide exactly one of design_id or source_cft")
        if design_id is not None:
            return self._inspect_record(self.store.require(design_id))
        path = _project_path(source_cft or "")
        try:
            parsed = self.codec.parse_project_values(path)
        except ValueError as exc:
            raise DesignArtifactError(str(exc)) from exc
        return self._project_view(
            path=path,
            parsed=parsed,
            sha256=self.platform.sha256_file(path),
            design_id=None,
            registered=False,
        )

    def _inspect_record(self, record: DesignRecord) -> dict[str, Any]:
        self._verify_artifact(record.artifact)
        path = self.artifacts.full_path(record.artifact)
        try:
            parsed = self.codec.parse_project_values(path)
        except ValueError as exc:
            raise DesignArtifactError(str(exc)) from exc
        result = self._project_view(
            path=path,
            parsed=parsed,
            sha256=record.artifact.sha256,
            design_id=record.id,
            registered=True,
        )
        result.update(
            {
                "parent_design_id": record.parent_design_id,
                "label": record.label,
                "note": record.note,
                "origin": record.origin,
                "created_at": record.created_at.isoformat(),
                "created_by_job_id": record.created_by_job_id,
                "changes": record.changes,
                "lineage": {
                    "ancestors": [
                        {
                            "design_id": item.id,
                            "parent_design_id": item.parent_design_id,
                            "label": item.label,
                            "origin": item.origin,
                            "created_at": item.created_at.isoformat(),
                        }
                        for item in self.store.ancestors(record)
                    ],
                    "children": [
                        {
                            "design_id": item.id,
                            "label": item.label,
                            "origin": item.origin,
                            "created_at": item.created_at.isoformat(),
                            "created_by_job_id": item.created_by_job_id,
                        }
                        for item in self.store.children(record.id)
                    ],
                },
            }
        )
        links = [item.model_dump(mode="json") for item in self.store.links(record.id)]
        result["related"] = {
            "exports": [item for item in links if item["kind"] == "export"],
            "meshes": [item for item in links if item["kind"] == "manual_mesh_adoption"],
            "derived_cases": [item for item in links if item["kind"] in {"operating_point_case", "solver_case"}],
            "simulations": [item for item in links if item["kind"] in {"simulation_run", "simulation_continue"}],
        }
        return result

    def _project_view(
        self,
        *,
        path: Path,
        parsed: dict[str, object],
        sha256: str,
        design_id: str | None,
        registered: bool,
    ) -> dict[str, Any]:
        raw_values = parsed.get("values")
        values: dict[str, Number] = raw_values if isinstance(raw_values, dict) else {}
        summary = parsed.get("summary")
        summary_dict = summary if isinstance(summary, dict) else {}
        observed_raw = summary_dict.get("observed")
        observed: dict[str, object] = observed_raw if isinstance(observed_raw, dict) else {}
        components_raw = summary_dict.get("components")
        components = components_raw if isinstance(components_raw, list) else []
        return {
            "design_id": design_id,
            "registered": registered,
            "project": {
                "path": str(path),
                "sha256": sha256,
                "version": parsed.get("version"),
                "title": summary_dict.get("title"),
                "project_type": summary_dict.get("project_type"),
                "current_design_index": summary_dict.get("current_design_index"),
                "components": components,
            },
            "parameters": describe_project_values(values),
            "geometry": summary_dict.get("geometry"),
            "observed": observed,
            "batch_inputs": assess_project_batch_parameters(values, observed),
        }
