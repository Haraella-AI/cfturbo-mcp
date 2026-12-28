"""Read-only inspection of CFturbo-exported and Simerics GUI-saved SPRO files."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from cfturbo_mcp.modules.simerics.models import MeshBindingStatus, SproInfo

MANIFEST_SCHEMA_VERSION = 1
MESH_MANIFEST_SUFFIX = ".mesh-manifest.json"
MESH_SOURCE_SCHEMA_VERSION = 1
MESH_SOURCE_SUFFIX = ".mesh-source.json"
PROVENANCE_SCHEMA_VERSION = 1
PROVENANCE_SUFFIX = ".provenance.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_sdsp(path: Path) -> None:
    """Validate exported Simerics metadata XML without exposing XML to application code."""
    try:
        ET.parse(path)
    except (ET.ParseError, OSError) as exc:
        raise ValueError(f"exported .sdsp is not valid XML: {exc}") from exc


def contained_path(base: Path, name: str) -> Path:
    """Resolve a project-relative reference without allowing it to escape *base*.

    CFturbo normally emits plain basenames.  Supporting safe nested relative
    paths is harmless, but absolute paths, drive-qualified names, alternate
    data streams and any ``..`` component are rejected outright.  The final
    resolved path must also stay below the resolved base (so a symlink cannot
    redirect a copy outside the job directory).
    """
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("project reference must be a non-empty relative path")
    raw = Path(name)
    if raw.is_absolute() or raw.drive or name.startswith(("/", "\\")):
        raise ValueError(f"project reference must be relative: {name}")
    if any(part in {"", ".", ".."} or ":" in part for part in raw.parts):
        raise ValueError(f"unsafe project reference: {name}")
    base_resolved = base.resolve()
    candidate = (base_resolved / raw).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(f"project reference escapes its base directory: {name}") from exc
    return candidate


def sole_sgrd_include(info: Mapping[str, Any]) -> dict[str, Any]:
    grids = [item for item in info.get("grid_includes", []) if str(item.get("name", "")).lower().endswith(".sgrd")]
    if len(grids) != 1:
        raise ValueError(f"mesh-ready SPRO must contain exactly one .sgrd include, found {len(grids)}")
    return cast(dict[str, Any], grids[0])


def copy_mesh_case(source_spro: Path, info: Mapping[str, Any], target_dir: Path) -> Path:
    """Copy an SPRO and all validated includes into *target_dir* safely."""
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / source_spro.name
    shutil.copyfile(source_spro, destination)
    source_manifest = manifest_path_for(source_spro)
    if source_manifest.is_file():
        shutil.copyfile(source_manifest, manifest_path_for(destination))
    source_provenance = provenance_path_for(source_spro)
    if source_provenance.is_file():
        shutil.copyfile(source_provenance, provenance_path_for(destination))
    for item in info.get("grid_includes", []):
        name = str(item["name"])
        source_file = contained_path(source_spro.parent, name)
        if not source_file.is_file():
            raise ValueError(f"mesh include is missing: {name}")
        target_file = contained_path(target_dir, name)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, target_file)
    return destination


def manifest_path_for(spro_path: Path) -> Path:
    return spro_path.with_name(spro_path.name + MESH_MANIFEST_SUFFIX)


def mesh_source_baseline_path_for(spro_path: Path) -> Path:
    return spro_path.with_name(spro_path.name + MESH_SOURCE_SUFFIX)


def provenance_path_for(spro_path: Path) -> Path:
    return spro_path.with_name(spro_path.name + PROVENANCE_SUFFIX)


def _normalize_design_origin(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("design origin must be an object")
    design_id = value.get("design_id")
    export_job_id = value.get("export_job_id")
    if not isinstance(design_id, str) or not re.fullmatch(r"dsg_[0-9a-f]{16}", design_id):
        raise ValueError("design origin has no valid design_id")
    if not isinstance(export_job_id, str) or not re.fullmatch(r"job_[0-9a-f]{16}", export_job_id):
        raise ValueError("design origin has no valid export_job_id")
    result: dict[str, Any] = {"design_id": design_id, "export_job_id": export_job_id}
    for field in ("design_sha256", "export_spro_sha256", "geometry_sha256"):
        raw = value.get(field)
        if isinstance(raw, str) and re.fullmatch(r"[0-9a-f]{64}", raw):
            result[field] = raw
    stl_count = value.get("stl_count")
    if isinstance(stl_count, int) and stl_count >= 0:
        result["stl_count"] = stl_count
    return result


def write_spro_provenance(spro_path: Path, provenance: dict[str, Any]) -> dict[str, Any]:
    """Persist explicit design/export provenance beside an exported fresh SPRO."""
    normalized = _normalize_design_origin(provenance)
    if normalized is None:
        raise ValueError("provenance requires design_id and export_job_id")
    record = {"schema_version": PROVENANCE_SCHEMA_VERSION, **normalized}
    _write_json_atomic(provenance_path_for(Path(spro_path).resolve()), record)
    return record


def read_spro_provenance(spro_path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(provenance_path_for(Path(spro_path)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("schema_version") != PROVENANCE_SCHEMA_VERSION:
        return None
    try:
        normalized = _normalize_design_origin(value)
    except ValueError:
        return None
    return {"schema_version": PROVENANCE_SCHEMA_VERSION, **normalized} if normalized is not None else None


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + f".{secrets.token_hex(4)}.tmp")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_mesh_manifest(spro_path: Path) -> dict[str, Any] | None:
    path = manifest_path_for(Path(spro_path))
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_mesh_source_baseline(spro_path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(mesh_source_baseline_path_for(Path(spro_path)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _geometry_entries(base_dir: Path, names: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for name in sorted(set(names), key=lambda value: (value.lower(), value)):
        path = contained_path(base_dir, name)
        if not path.is_file():
            raise ValueError(f"geometry file is missing: {name}")
        entries.append(
            {
                "name": name,
                "sha256": sha256_file(path),
                "size_bytes": path.stat().st_size,
            }
        )
    return entries


def _geometry_digest_from_entries(entries: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: str(item["name"]).lower()):
        digest.update(str(entry["name"]).encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(entry["sha256"]).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def write_mesh_source_baseline(spro_path: Path, info: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Record the pristine export geometry beside a prepared fresh-export copy."""
    spro_path = Path(spro_path).resolve()
    info = info if info is not None else inspect_spro(spro_path)
    if info["mesh_state"] != "needs_gui_first_mesh":
        raise ValueError("mesh source baseline requires a fresh export awaiting GUI first mesh")
    if info["missing_stls"] or info["invalid_references"] or info["stl_count"] < 1:
        raise ValueError("fresh export must have complete, safe STL references")
    entries = _geometry_entries(spro_path.parent, [str(name) for name in info["stl_files"]])
    baseline = {
        "schema_version": MESH_SOURCE_SCHEMA_VERSION,
        "source_spro_sha256": info["sha256"],
        "geometry_sha256": _geometry_digest_from_entries(entries),
        "stl_count": len(entries),
        "stl_files": entries,
    }
    origin = read_spro_provenance(spro_path)
    baseline["design_origin"] = (
        {key: value for key, value in origin.items() if key != "schema_version"} if origin is not None else None
    )
    _write_json_atomic(mesh_source_baseline_path_for(spro_path), baseline)
    return baseline


def _validate_source_baseline(baseline: Any, saved_spro: Path) -> dict[str, Any]:
    if not isinstance(baseline, dict):
        raise ValueError("mesh source baseline is missing or unreadable")
    if baseline.get("schema_version") != MESH_SOURCE_SCHEMA_VERSION:
        raise ValueError("mesh source baseline has an unsupported schema version")
    entries = baseline.get("stl_files")
    if not isinstance(entries, list) or not entries:
        raise ValueError("mesh source baseline has no geometry file inventory")
    normalized: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("mesh source baseline contains an invalid geometry entry")
        name = entry.get("name")
        digest = entry.get("sha256")
        size = entry.get("size_bytes")
        if not isinstance(name, str) or not isinstance(digest, str) or not isinstance(size, int):
            raise ValueError("mesh source baseline geometry entry is incomplete")
        normalized.append({"name": name, "sha256": digest, "size_bytes": size})
    if len(normalized) != baseline.get("stl_count"):
        raise ValueError("mesh source baseline STL count does not match its inventory")
    for entry in normalized:
        path = contained_path(saved_spro.parent, str(entry["name"]))
        if not path.is_file():
            raise ValueError(
                f"prepared geometry file is missing beside saved_spro: {entry['name']}; "
                "keep the prepared case directory intact"
            )
        if path.stat().st_size != entry["size_bytes"] or sha256_file(path) != entry["sha256"]:
            raise ValueError(f"prepared geometry file changed after preparation: {entry['name']}")
    if baseline.get("geometry_sha256") != _geometry_digest_from_entries(normalized):
        raise ValueError("mesh source baseline geometry digest is inconsistent")
    source_sha = baseline.get("source_spro_sha256")
    if not isinstance(source_sha, str) or len(source_sha) != 64:
        raise ValueError("mesh source baseline has no valid original export SPRO digest")
    if "design_origin" in baseline:
        try:
            baseline["design_origin"] = _normalize_design_origin(baseline.get("design_origin"))
        except ValueError as exc:
            raise ValueError(f"mesh source baseline has invalid design provenance: {exc}") from exc
    return baseline


def resolve_mesh_source_provenance(
    saved_spro: Path,
    saved_info: Mapping[str, Any],
    reference_spro: Path | None = None,
) -> dict[str, Any]:
    """Validate a manually GUI-saved mesh against its declared original export.

    The original export is either a separate pristine ``reference_spro`` or
    the baseline written by ``sim_prepare_case`` beside the prepared copy.
    Geometry files must still be present and unchanged beside the saved SPRO.
    """
    saved_spro = Path(saved_spro).resolve()
    if not saved_info.get("mesh_ready"):
        raise ValueError("adopt requires a GUI-saved SPRO with one existing SGrd include")
    baseline = read_mesh_source_baseline(saved_spro)
    validated_baseline = _validate_source_baseline(baseline, saved_spro) if baseline is not None else None
    provenance = "prepared_case_baseline" if validated_baseline is not None else None
    if reference_spro is not None:
        reference = Path(reference_spro).resolve()
        if reference == saved_spro:
            raise ValueError("reference_spro must be a pristine exported SPRO, not the GUI-saved file itself")
        reference_info = inspect_spro(reference)
        if reference_info["mesh_state"] != "needs_gui_first_mesh":
            raise ValueError("reference_spro must be a pristine fresh export in needs_gui_first_mesh state")
        if reference_info["missing_stls"] or reference_info["invalid_references"] or reference_info["stl_count"] < 1:
            raise ValueError("reference_spro must have complete, safe STL references")
        entries = _geometry_entries(reference.parent, [str(name) for name in reference_info["stl_files"]])
        reference_baseline = {
            "schema_version": MESH_SOURCE_SCHEMA_VERSION,
            "source_spro_sha256": reference_info["sha256"],
            "geometry_sha256": _geometry_digest_from_entries(entries),
            "stl_count": len(entries),
            "stl_files": entries,
        }
        reference_origin = read_spro_provenance(reference)
        reference_baseline["design_origin"] = (
            {key: value for key, value in reference_origin.items() if key != "schema_version"}
            if reference_origin is not None
            else None
        )
        if validated_baseline is not None:
            if (
                validated_baseline["source_spro_sha256"] != reference_baseline["source_spro_sha256"]
                or validated_baseline["geometry_sha256"] != reference_baseline["geometry_sha256"]
                or validated_baseline["stl_files"] != reference_baseline["stl_files"]
                or validated_baseline.get("design_origin") != reference_baseline.get("design_origin")
            ):
                raise ValueError("prepared mesh source baseline does not match reference_spro")
        else:
            _validate_source_baseline(reference_baseline, saved_spro)
            validated_baseline = reference_baseline
            provenance = "pristine_reference_spro"
        if provenance is None:
            provenance = "matched_baseline_and_reference"
    if validated_baseline is None or provenance is None:
        raise ValueError(
            "no mesh source provenance is available: prepare the fresh export with "
            "sim_prepare_case (keeping its baseline and STL files beside the saved SPRO), "
            "or supply reference_spro pointing to a pristine fresh export"
        )
    return {
        "provenance": provenance,
        "export_spro_sha256": validated_baseline["source_spro_sha256"],
        "geometry_sha256": validated_baseline["geometry_sha256"],
        "stl_count": validated_baseline["stl_count"],
        "source_baseline_path": (
            str(mesh_source_baseline_path_for(saved_spro))
            if mesh_source_baseline_path_for(saved_spro).is_file()
            else None
        ),
        "design_origin": validated_baseline.get("design_origin"),
    }


def write_mesh_manifest(
    spro_path: Path,
    *,
    export_spro_sha256: str,
    geometry_sha256: str | None,
    stl_count: int,
    design_id: str | None = None,
    export_job_id: str | None = None,
) -> dict[str, Any]:
    """Persist the mesh/SPRO/SGrd binding created by a successful GUI mesh."""
    spro_path = Path(spro_path).resolve()
    info = inspect_spro(spro_path)
    if not info["mesh_ready"]:
        raise ValueError("mesh binding requires a mesh-ready GUI-saved SPRO")
    grid = sole_sgrd_include(info)
    sgrd_path = contained_path(spro_path.parent, str(grid["name"]))
    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "mesh_state": info["mesh_state"],
        "spro_name": spro_path.name,
        "spro_sha256": info["sha256"],
        "export_spro_sha256": export_spro_sha256,
        "geometry_sha256": geometry_sha256,
        "stl_count": int(stl_count),
        "sgrd": {
            "name": str(grid["name"]),
            "sha256": sha256_file(sgrd_path),
            "size_bytes": sgrd_path.stat().st_size,
        },
    }
    if design_id is not None:
        manifest["design_id"] = design_id
    if export_job_id is not None:
        manifest["export_job_id"] = export_job_id
    _write_json_atomic(manifest_path_for(spro_path), manifest)
    return manifest


def verify_mesh_binding(
    spro_path: Path,
    info: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate that *spro_path* and its SGrd still match its mesh manifest."""
    spro_path = Path(spro_path).resolve()
    info = info if info is not None else inspect_spro(spro_path)
    if not info["mesh_ready"]:
        raise ValueError("mesh binding requires a mesh-ready SPRO")
    manifest = read_mesh_manifest(spro_path)
    if manifest is None:
        raise ValueError("mesh binding manifest is missing or unreadable")
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ValueError("mesh binding manifest has an unsupported schema version")
    if manifest.get("spro_sha256") != info["sha256"]:
        raise ValueError("SPRO changed after its mesh was bound")
    grid = sole_sgrd_include(info)
    sgrd = manifest.get("sgrd")
    if not isinstance(sgrd, dict) or sgrd.get("name") != str(grid["name"]):
        raise ValueError("mesh binding names a different SGrd include")
    sgrd_path = contained_path(spro_path.parent, str(grid["name"]))
    if not sgrd_path.is_file():
        raise ValueError("bound SGrd file is missing")
    if sgrd.get("size_bytes") != sgrd_path.stat().st_size:
        raise ValueError("SGrd size differs from its mesh binding")
    if sgrd.get("sha256") != sha256_file(sgrd_path):
        raise ValueError("SGrd content differs from its mesh binding")
    return manifest


def refresh_mesh_manifest_spro_hash(spro_path: Path) -> dict[str, Any] | None:
    """Update only the SPRO digest after a whitelisted, in-place case edit."""
    spro_path = Path(spro_path).resolve()
    manifest = read_mesh_manifest(spro_path)
    if manifest is None:
        return None
    info = inspect_spro(spro_path)
    if not info["mesh_ready"]:
        raise ValueError("cannot refresh a mesh binding for a non-mesh-ready SPRO")
    manifest["spro_sha256"] = info["sha256"]
    _write_json_atomic(manifest_path_for(spro_path), manifest)
    return manifest


def _mesh_binding_status(spro_path: Path, info: Mapping[str, Any]) -> MeshBindingStatus:
    try:
        manifest = verify_mesh_binding(spro_path, info)
    except ValueError as exc:
        return {"bound": False, "reason": str(exc)}
    return {
        "bound": True,
        "reason": None,
        "export_spro_sha256": manifest.get("export_spro_sha256"),
        "geometry_sha256": manifest.get("geometry_sha256"),
        "design_id": manifest.get("design_id"),
        "export_job_id": manifest.get("export_job_id"),
    }


def pin_input_files(spro_path: Path, info: Mapping[str, Any] | None = None) -> dict[str, str]:
    """Hash every file needed to reproduce a submitted Simerics case."""
    spro_path = Path(spro_path).resolve()
    info = info if info is not None else inspect_spro(spro_path)
    names = [spro_path.name]
    names.extend(str(item["name"]) for item in info.get("grid_includes", []))
    names.extend(str(name) for name in info.get("stl_files", []))
    if info["mesh_ready"]:
        manifest = manifest_path_for(spro_path)
        if manifest.is_file():
            names.append(manifest.name)
    else:
        sdsp = spro_path.with_suffix(".sdsp")
        if sdsp.is_file():
            names.append(sdsp.name)
    pins: dict[str, str] = {}
    for name in dict.fromkeys(names):
        path = contained_path(spro_path.parent, name)
        if not path.is_file():
            raise ValueError(f"case input is missing: {name}")
        pins[name] = sha256_file(path)
    return pins


def copy_pinned_files(
    source_dir: Path,
    target_dir: Path,
    pins: dict[str, str],
) -> None:
    """Copy exactly the submitted file set and verify the copied bytes."""
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in pins:
        source = contained_path(source_dir, name)
        target = contained_path(target_dir, name)
        if not source.is_file():
            raise ValueError(f"submitted case input disappeared: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    verify_pinned_files(target_dir, pins)


def verify_pinned_files(base_dir: Path, pins: dict[str, str]) -> None:
    """Reject a snapshot when any submitted byte changed before it was copied."""
    for name, expected in pins.items():
        path = contained_path(base_dir, name)
        if not path.is_file():
            raise ValueError(f"pinned input file is missing: {name}")
        if sha256_file(path) != expected:
            raise ValueError(f"input changed after submission: {name}")


def inspect_spro(path: Path) -> SproInfo:
    path = path.resolve()
    if not path.is_file() or path.suffix.lower() != ".spro":
        raise ValueError("a Simerics .spro file is required")
    text = path.read_text(encoding="utf-8", errors="replace")
    root = re.search(r"<simulation\b([^>]*)>", text, re.S)
    attributes = root.group(1) if root else ""

    def attr(name: str) -> str | None:
        match = re.search(rf'{name}\s*=\s*"([^"]*)"', attributes)
        return match.group(1) if match else None

    expressions: dict[str, float] = {}
    for name, raw in re.findall(
        r"(?m)^\s*([A-Za-z_]\w*)\s*=\s*([-+]?[0-9]+(?:\.[0-9]*)?(?:[Ee][-+]?[0-9]+)?)\s*$", text
    ):
        value = float(raw)
        if math.isfinite(value):
            expressions[name] = value
    include_names = re.findall(r'<include\s+file\s*=\s*"([^"]+)"', text)
    surface_file_names = re.findall(r'<surface\b[^>]*\bfile\s*=\s*"([^"]+)"', text)
    stl_files = sorted(set(name for name in surface_file_names if name.lower().endswith(".stl")))
    general_mesh_builds = len(re.findall(r'<build\b[^>]*operation\s*=\s*"general mesh"', text))
    modules = sorted(set(re.findall(r'<module\b[^>]*\btype\s*=\s*"([^"]+)"', text)))
    share_tag = re.search(r'<module\b[^>]*\btype\s*=\s*"share"[^>]*>', text)
    iteration = save_interval = None
    if share_tag:
        it = re.search(r'\biteration\s*=\s*"(\d+)"', share_tag.group(0))
        sv = re.search(r'\bsave_result_interval\s*=\s*"(\d+)"', share_tag.group(0))
        iteration = int(it.group(1)) if it else None
        save_interval = int(sv.group(1)) if sv else None
    includes = []
    invalid_references: list[str] = []
    for name in include_names:
        try:
            candidate = contained_path(path.parent, name)
        except ValueError:
            invalid_references.append(name)
            includes.append({"name": name, "exists": False, "bytes": None, "safe": False})
            continue
        exists = candidate.is_file()
        includes.append(
            {
                "name": name,
                "exists": exists,
                "bytes": candidate.stat().st_size if exists else None,
                "safe": True,
            }
        )
    missing_stls = []
    for name in stl_files:
        try:
            stl_path = contained_path(path.parent, name)
        except ValueError:
            invalid_references.append(name)
            missing_stls.append(name)
            continue
        if not stl_path.is_file():
            missing_stls.append(name)
    has_general_mesh = general_mesh_builds > 0 and bool(stl_files)
    sgrd_names = [name for name in include_names if name.lower().endswith(".sgrd")]
    mesh_ready = (
        bool(include_names)
        and not invalid_references
        and all(item["exists"] for item in includes)
        and len(sgrd_names) == 1
    )
    if mesh_ready:
        mesh_state = "mesh_ready_gui_saved"
    elif has_general_mesh and not invalid_references:
        mesh_state = "needs_gui_first_mesh"
    else:
        mesh_state = "incomplete_or_unknown"
    from cfturbo_mcp.integrations.simerics.solver_controls import inspect_solver_settings

    result: SproInfo = {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "program": attr("program"),
        "version": attr("version"),
        "mesh_state": mesh_state,
        "needs_gui_first_mesh": mesh_state == "needs_gui_first_mesh",
        "mesh_ready": mesh_ready,
        "grid_includes": includes,
        "invalid_references": invalid_references,
        "sgrd_include": sgrd_names[0] if len(sgrd_names) == 1 else None,
        "general_mesh_builds": general_mesh_builds,
        "stl_count": len(stl_files),
        "missing_stls": missing_stls,
        "stl_files": stl_files,
        "modules": modules,
        "iteration": iteration,
        "save_result_interval": save_interval,
        "has_mgi": "MGI" in text,
        "expression_count": len(expressions),
        "design_expressions": {
            key: expressions[key]
            for key in ("vflow_out", "pt_in", "rho", "mu", "g", "gas_mf", "p_vap", "Omega2")
            if key in expressions
        },
        "solver_settings": inspect_solver_settings(text),
    }
    result["mesh_binding"] = _mesh_binding_status(path, result)
    return result


def geometry_digest(files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda item: item.name.lower()):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256_file(path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()
