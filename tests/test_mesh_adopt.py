from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.simerics.case import (
    inspect_spro,
    mesh_source_baseline_path_for,
    verify_mesh_binding,
)
from cfturbo_mcp.shared.errors import SimericsMeshError


def _runtime(tmp_path: Path):
    apps = tmp_path / "apps"
    apps.mkdir()
    for name in ("CFturbo.exe", "SimericsMP+.exe", "SimericsMP.exe"):
        (apps / name).write_bytes(b"MZ")
    return build_runtime(
        ServerConfig.from_values(
            state_dir=tmp_path / "state",
            cfturbo_exe=apps / "CFturbo.exe",
            simerics_plus_exe=apps / "SimericsMP+.exe",
            simerics_mp_exe=apps / "SimericsMP.exe",
        )
    )


def _fresh_export(directory: Path, *, stl_text: bytes = b"solid test\nendsolid test\n") -> Path:
    directory.mkdir(parents=True)
    (directory / "input_Co1_A.stl").write_bytes(stl_text)
    spro = directory / "input.spro"
    spro.write_text(
        '<simulation program="SimericsMP" version="6.1.2">'
        '<surface file="input_Co1_A.stl"/><build operation="general mesh"/>'
        "</simulation>",
        encoding="utf-8",
    )
    return spro


def _simulate_manual_gui_save(prepared_spro: Path, *, sgrd_bytes: int = 1_000_001) -> None:
    """Model only the persistent file result of a user mesh+save operation."""
    prepared_spro.write_text(
        '<simulation program="Simerics MP+" version="6.1.2">'
        "<expressions>vflow_out = 0.15\n</expressions>"
        '<include file="input.sgrd"/>'
        '<module type="share" iteration="10" save_result_interval="10"/>'
        "</simulation>",
        encoding="utf-8",
    )
    (prepared_spro.parent / "input.sgrd").write_bytes(b"M" * sgrd_bytes)


def test_adopt_prepared_manual_mesh_binds_hash_and_can_be_used_by_sim_run(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    fresh = _fresh_export(tmp_path / "fresh")
    fresh_bytes = fresh.read_bytes()
    prepared = runtime.simerics.prepare_case(str(fresh))
    prepared_spro = Path(prepared["case_spro"])
    baseline_path = mesh_source_baseline_path_for(prepared_spro)
    assert baseline_path.is_file()
    assert prepared["mesh_source_baseline"]["export_spro_sha256"] == hashlib.sha256(fresh_bytes).hexdigest()
    assert prepared["mesh_source_baseline"]["geometry_sha256"] == prepared["geometry_sha256"]
    assert prepared["mesh_source_baseline"]["stl_count"] == 1
    assert any("GUI-only" in line for line in prepared["manual_guidance"])
    assert any("sim_adopt_gui_mesh" in line for line in prepared["manual_guidance"])
    assert "next_step" not in prepared

    before_inspect = runtime.simerics.inspect_case(str(prepared_spro))
    assert before_inspect["mesh_state"] == "needs_gui_first_mesh"
    assert any("GUI-only" in line for line in before_inspect["manual_guidance"])
    assert any("sim_adopt_gui_mesh" in line for line in before_inspect["manual_guidance"])
    assert "next_step" not in before_inspect

    _simulate_manual_gui_save(prepared_spro)
    saved_bytes = prepared_spro.read_bytes()
    sgrd_bytes = (prepared_spro.parent / "input.sgrd").read_bytes()
    unbound_inspect = runtime.simerics.inspect_case(str(prepared_spro))
    assert unbound_inspect["mesh_ready"] is True
    assert unbound_inspect["mesh_binding"]["bound"] is False
    assert any("sim_adopt_gui_mesh" in line for line in unbound_inspect["manual_guidance"])

    result = runtime.simerics.adopt_gui_mesh(str(prepared_spro))
    adopted_spro = Path(result["case_spro"])
    adopted_sgrd = Path(result["mesh_sgrd"])
    assert result["provenance"] == "prepared_case_baseline"
    assert result["mesh_bound"] is True
    assert result["mesh_state"] == "mesh_ready_gui_saved"
    assert result["mesh_manifest"]["export_spro_sha256"] == hashlib.sha256(fresh_bytes).hexdigest()
    assert result["mesh_manifest"]["geometry_sha256"] == prepared["geometry_sha256"]
    assert result["mesh_manifest"]["stl_count"] == 1
    assert result["mesh_manifest"]["spro_sha256"] == hashlib.sha256(saved_bytes).hexdigest()
    assert result["sgrd_sha256"] == hashlib.sha256(sgrd_bytes).hexdigest()
    assert result["sgrd_bytes"] == len(sgrd_bytes)
    assert result["stl_count"] == 1
    assert result["source_baseline_path"] == str(baseline_path)
    assert adopted_spro.is_file() and adopted_sgrd.is_file()
    assert adopted_spro.parent != prepared_spro.parent
    assert verify_mesh_binding(adopted_spro)["spro_sha256"] == hashlib.sha256(saved_bytes).hexdigest()

    # Adoption duplicates into a new isolated case; it must not rewrite the saved input.
    assert prepared_spro.read_bytes() == saved_bytes
    assert (prepared_spro.parent / "input.sgrd").read_bytes() == sgrd_bytes
    assert not (prepared_spro.parent / "input.spro.mesh-manifest.json").exists()
    assert fresh.read_bytes() == fresh_bytes
    after_inspect = runtime.simerics.inspect_case(str(adopted_spro))
    assert after_inspect["mesh_binding"]["bound"] is True
    assert after_inspect["manual_guidance"] == []

    monkeypatch.setattr(
        runtime.simerics.launcher,
        "submit",
        lambda operation, resource, payload=None, *, parent_job_id=None: runtime.job_store.create_job(
            operation, resource, payload, parent_job_id=parent_job_id
        ),
    )
    job = runtime.simerics.submit_run(str(adopted_spro), iterations=1)
    assert job.operation == "sim_run"
    assert "input.spro.mesh-manifest.json" in job.payload["input_pins"]

    with pytest.raises(SimericsMeshError, match="already has a valid mesh binding"):
        runtime.simerics.adopt_gui_mesh(str(adopted_spro))


def test_adopt_accepts_pristine_reference_when_no_prepared_baseline_exists(tmp_path):
    runtime = _runtime(tmp_path)
    fresh = _fresh_export(tmp_path / "fresh")
    manual_dir = tmp_path / "manual"
    shutil.copytree(fresh.parent, manual_dir)
    manual_spro = manual_dir / fresh.name
    _simulate_manual_gui_save(manual_spro)
    assert not mesh_source_baseline_path_for(manual_spro).exists()

    with pytest.raises(SimericsMeshError, match="no mesh source provenance"):
        runtime.simerics.adopt_gui_mesh(str(manual_spro))

    result = runtime.simerics.adopt_gui_mesh(str(manual_spro), reference_spro=str(fresh))
    assert result["provenance"] == "pristine_reference_spro"
    assert result["source_baseline_path"] is None
    assert result["export_spro_sha256"] == hashlib.sha256(fresh.read_bytes()).hexdigest()
    assert result["stl_count"] == 1
    assert verify_mesh_binding(Path(result["case_spro"]))["export_spro_sha256"] == result["export_spro_sha256"]


def test_adopt_rejects_unfinished_case_small_sgrd_and_geometry_mismatch(tmp_path):
    runtime = _runtime(tmp_path)
    fresh = _fresh_export(tmp_path / "fresh")
    prepared = runtime.simerics.prepare_case(str(fresh))
    prepared_spro = Path(prepared["case_spro"])

    with pytest.raises(SimericsMeshError, match="still a fresh export awaiting the GUI-only first mesh"):
        runtime.simerics.adopt_gui_mesh(str(prepared_spro))

    _simulate_manual_gui_save(prepared_spro)
    (prepared_spro.parent / "input_Co1_A.stl").write_bytes(b"solid different\nendsolid different\n")
    with pytest.raises(SimericsMeshError, match="changed after preparation"):
        runtime.simerics.adopt_gui_mesh(str(prepared_spro))
    assert len(list((tmp_path / "state" / "cases").glob("case_*"))) == 1

    shutil.rmtree(prepared_spro.parent)
    fresh2 = _fresh_export(tmp_path / "fresh2")
    prepared2 = runtime.simerics.prepare_case(str(fresh2))
    spro2 = Path(prepared2["case_spro"])
    _simulate_manual_gui_save(spro2, sgrd_bytes=10)
    with pytest.raises(SimericsMeshError, match="implausibly small"):
        runtime.simerics.adopt_gui_mesh(str(spro2))

    _simulate_manual_gui_save(spro2)
    (spro2.parent / "input.sgrd").unlink()
    with pytest.raises(SimericsMeshError, match="not a GUI-saved mesh-ready SPRO"):
        runtime.simerics.adopt_gui_mesh(str(spro2))

    assert inspect_spro(spro2)["mesh_ready"] is False


def test_adopt_rejects_reference_geometry_that_differs_from_manual_case(tmp_path):
    runtime = _runtime(tmp_path)
    fresh_a = _fresh_export(tmp_path / "fresh-a", stl_text=b"solid A\nendsolid A\n")
    manual_dir = tmp_path / "manual"
    shutil.copytree(fresh_a.parent, manual_dir)
    manual_spro = manual_dir / fresh_a.name
    _simulate_manual_gui_save(manual_spro)
    fresh_b = _fresh_export(tmp_path / "fresh-b", stl_text=b"solid B\nendsolid B\n")

    with pytest.raises(SimericsMeshError, match="changed after preparation"):
        runtime.simerics.adopt_gui_mesh(str(manual_spro), reference_spro=str(fresh_b))

    # A prepared baseline for A also cannot be re-labelled as reference B.
    prepared = runtime.simerics.prepare_case(str(fresh_a))
    prepared_spro = Path(prepared["case_spro"])
    _simulate_manual_gui_save(prepared_spro)
    with pytest.raises(SimericsMeshError, match="does not match reference_spro"):
        runtime.simerics.adopt_gui_mesh(str(prepared_spro), reference_spro=str(fresh_b))
