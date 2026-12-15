"""Read-only inspection of CFturbo-exported and Simerics GUI-saved SPRO files."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
    for name, raw in re.findall(r"(?m)^\s*([A-Za-z_]\w*)\s*=\s*([-+]?[0-9]+(?:\.[0-9]*)?(?:[Ee][-+]?[0-9]+)?)\s*$", text):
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
    for name in include_names:
        candidate = (path.parent / name).resolve()
        includes.append({"name": name, "exists": candidate.is_file(), "bytes": candidate.stat().st_size if candidate.is_file() else None})
    missing_stls = [name for name in stl_files if not (path.parent / name).is_file()]
    has_general_mesh = general_mesh_builds > 0 and bool(stl_files)
    mesh_ready = bool(include_names) and all(item["exists"] for item in includes) and any(name.lower().endswith(".sgrd") for name in include_names)
    if mesh_ready:
        mesh_state = "mesh_ready_gui_saved"
    elif has_general_mesh:
        mesh_state = "needs_gui_first_mesh"
    else:
        mesh_state = "incomplete_or_unknown"
    return {
        "path": str(path), "bytes": path.stat().st_size, "sha256": sha256_file(path),
        "program": attr("program"), "version": attr("version"),
        "mesh_state": mesh_state, "needs_gui_first_mesh": mesh_state == "needs_gui_first_mesh",
        "mesh_ready": mesh_ready, "grid_includes": includes,
        "general_mesh_builds": general_mesh_builds, "stl_count": len(stl_files),
        "missing_stls": missing_stls, "stl_files": stl_files,
        "modules": modules, "iteration": iteration, "save_result_interval": save_interval,
        "has_mgi": "MGI" in text, "expression_count": len(expressions),
        "design_expressions": {key: expressions[key] for key in ("vflow_out", "pt_in", "rho", "mu", "g", "gas_mf", "p_vap", "Omega2") if key in expressions},
    }


def geometry_digest(files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda item: item.name.lower()):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256_file(path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()
