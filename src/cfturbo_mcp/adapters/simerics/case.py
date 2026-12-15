"""Read-only inspection of CFturbo-exported and Simerics GUI-saved SPRO files."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA_VERSION = 1
MESH_MANIFEST_SUFFIX = ".mesh-manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def sole_sgrd_include(info: dict[str, Any]) -> dict[str, Any]:
    grids = [item for item in info.get("grid_includes", []) if str(item.get("name", "")).lower().endswith(".sgrd")]
    if len(grids) != 1:
        raise ValueError(f"mesh-ready SPRO must contain exactly one .sgrd include, found {len(grids)}")
    return grids[0]


def copy_mesh_case(source_spro: Path, info: dict[str, Any], target_dir: Path) -> Path:
    """Copy an SPRO and all validated includes into *target_dir* safely."""
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / source_spro.name
    shutil.copyfile(source_spro, destination)
    source_manifest = manifest_path_for(source_spro)
    if source_manifest.is_file():
        shutil.copyfile(source_manifest, manifest_path_for(destination))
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


def write_mesh_manifest(
    spro_path: Path,
    *,
    export_spro_sha256: str,
    geometry_sha256: str | None,
    stl_count: int,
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
    _write_json_atomic(manifest_path_for(spro_path), manifest)
    return manifest


def verify_mesh_binding(
    spro_path: Path,
    info: dict[str, Any] | None = None,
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


def _mesh_binding_status(spro_path: Path, info: dict[str, Any]) -> dict[str, Any]:
    try:
        manifest = verify_mesh_binding(spro_path, info)
    except ValueError as exc:
        return {"bound": False, "reason": str(exc)}
    return {
        "bound": True,
        "reason": None,
        "export_spro_sha256": manifest.get("export_spro_sha256"),
        "geometry_sha256": manifest.get("geometry_sha256"),
    }


def pin_input_files(spro_path: Path, info: dict[str, Any] | None = None) -> dict[str, str]:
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


def inspect_spro(path: Path) -> dict[str, Any]:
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
    from cfturbo_mcp.adapters.simerics.solver_controls import inspect_solver_settings

    result = {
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
