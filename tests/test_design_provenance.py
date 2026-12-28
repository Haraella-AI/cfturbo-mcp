from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.jobs.models import JobState
from cfturbo_mcp.shared.errors import ParameterError
from cfturbo_mcp.worker import run_job

ROOT = Path(__file__).resolve().parents[1]
SMOKE = ROOT / "validation" / "evidence" / "milestone4-simerics"

DESIGN_CFT = """<?xml version="1.0" encoding="UTF-8"?>
<CFturboFile Version="2026.2.0.0"><CFturboProject><Title>provenance fixture</Title>
<ProjectType>Pump</ProjectType><CurrentDesignIndex>0</CurrentDesignIndex>
<DesignPoint_Pump><nRot>59.6666666666667</nRot><QFlow>0.145</QFlow><Head>152</Head>
<EnergyMode>Head</EnergyMode><FlowMode>Volume flow (total)</FlowMode><ptInlet>200000</ptInlet>
</DesignPoint_Pump>
<PolyList_CFturboDesign><CFturboDesign_RadialImpeller Name="Impeller" Index="1">
<MainDimensions><MainDimensionsElement><AutoUpdate>False</AutoUpdate>
<d2>0.311</d2><b2>0.023</b2><dS>0.1636</dS><dH>0.089</dH></MainDimensionsElement></MainDimensions>
<BladeProperties><nBl>7</nBl></BladeProperties>
</CFturboDesign_RadialImpeller></PolyList_CFturboDesign>
</CFturboProject></CFturboFile>"""


class FakeCftTerminal:
    def execute(self, kind, payload, *, timeout_s, should_cancel=None):
        assert kind == "cfturbo.export"
        work = Path(payload["working_dir"])
        (work / "input_Co1_A.stl").write_bytes(b"solid test\nendsolid test\n")
        (work / "input.spro").write_text(
            '<simulation program="SimericsMP" version="6.1.2">'
            '<surface file="input_Co1_A.stl"/><build operation="general mesh"/>'
            "</simulation>",
            encoding="utf-8",
        )
        (work / "input.sdsp").write_text("<views/>", encoding="utf-8")
        (work / payload["log_file"]).write_text("Export completed successfully!\n", encoding="utf-8")
        return {"status": "process_returned", "returncode": 0, "duration_ms": 1}


def _manual_gui_save(spro: Path) -> None:
    spro.write_text(
        '<simulation program="Simerics MP+" version="6.1.2">'
        "<expressions>\nvflow_out = 0.15\npt_in = 200000\nOmega2 = 3580\n</expressions>\n"
        '<include file="input.sgrd"/>\n'
        '<module type="share" iteration="10" save_result_interval="10"/>'
        '<module type="flow" relaxation="0 0" numeric_scheme="upwind upwind"/>'
        '<module type="cavitation" model="const_gas_mass_frac"/>'
        "</simulation>",
        encoding="utf-8",
    )
    (spro.parent / "input.sgrd").write_bytes(b"M" * 1_000_001)


def _runtime(tmp_path: Path):
    return build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))


def _fake_run_solver(
    spro_path,
    *,
    iterations,
    timeout_s,
    stdout_path,
    stderr_path,
    on_tick=None,
    should_cancel=None,
    on_start=None,
    save_result_interval=None,
    restart_from=None,
):
    offset = 0
    if restart_from is not None:
        offset = int(Path(restart_from).read_text(encoding="utf-8").split("=")[1])
    out_text = (SMOKE / "run-input.out").read_text(encoding="utf-8")
    if offset:
        out_text = re.sub(
            r"=== Iteration #(\d+)",
            lambda match: f"=== Iteration #{int(match.group(1)) + offset}",
            out_text,
        )
    work = spro_path.parent
    (work / f"{spro_path.stem}.out").write_text(out_text, encoding="utf-8")
    shutil.copyfile(
        SMOKE / "run-input_integrals.txt",
        work / f"{spro_path.stem}_integrals.txt",
    )
    spro_path.with_suffix(".sres").write_text(f"restart={offset + 10}", encoding="utf-8")
    stderr_path.write_text("", encoding="utf-8")
    stdout_path.write_text("", encoding="utf-8")
    return {"duration_ms": 1}


def test_design_export_adopt_derive_run_continue_chain_records_success_links(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    source = tmp_path / "design.cft"
    source.write_text(DESIGN_CFT, encoding="utf-8")
    design = runtime.designs.register(str(source), label="trace design")
    design_id = design["design_id"]
    runtime.cfturbo.terminal = FakeCftTerminal()

    def create_job(operation, resource, payload=None, *, parent_job_id=None):
        return runtime.job_store.create_job(operation, resource, payload, parent_job_id=parent_job_id)

    monkeypatch.setattr(runtime.launcher, "submit", create_job)

    export_job = runtime.cfturbo.submit_export(design_id=design_id)
    assert export_job.payload["design_id"] == design_id
    assert run_job(runtime, export_job.id) == 0
    exported = runtime.job_store.require_job(export_job.id)
    assert exported.state == JobState.SUCCEEDED
    assert exported.result["design_id"] == design_id
    assert exported.result["export_job_id"] == export_job.id
    assert exported.result["design_origin"]["design_id"] == design_id
    provenance_file = Path(exported.result["provenance_file"])
    assert provenance_file.is_file()
    assert runtime.simerics.platform.read_spro_provenance(Path(exported.result["spro"]))["design_id"] == design_id

    linked = runtime.designs.inspect(design_id=design_id)
    assert len(linked["related"]["exports"]) == 1
    export_link = linked["related"]["exports"][0]
    assert export_link["job_id"] == export_job.id
    assert export_link["artifact_sha256"] == exported.result["design_origin"]["export_spro_sha256"]
    assert export_link["details"]["export_dir"] == exported.result["export_dir"]
    assert "stability_ok" not in export_link and "best" not in export_link["details"]

    prepared = runtime.simerics.prepare_case(exported.result["spro"])
    assert prepared["design_origin"]["design_id"] == design_id
    assert prepared["design_origin"]["export_job_id"] == export_job.id
    prepared_spro = Path(prepared["case_spro"])
    assert runtime.simerics.platform.read_spro_provenance(prepared_spro)["design_id"] == design_id
    _manual_gui_save(prepared_spro)
    adopted = runtime.simerics.adopt_gui_mesh(str(prepared_spro))
    assert adopted["design_id"] == design_id
    assert adopted["export_job_id"] == export_job.id
    assert adopted["mesh_manifest"]["design_id"] == design_id
    assert adopted["mesh_manifest"]["export_job_id"] == export_job.id
    adopted_id = Path(adopted["case_spro"])
    assert runtime.simerics.platform.inspect_spro(adopted_id)["mesh_binding"]["design_id"] == design_id

    linked = runtime.designs.inspect(design_id=design_id)
    assert len(linked["related"]["meshes"]) == 1
    assert linked["related"]["meshes"][0]["details"]["export_job_id"] == export_job.id
    assert linked["related"]["meshes"][0]["details"]["mesh_manifest"].endswith(".mesh-manifest.json")

    derived = runtime.simerics.set_operating_point(str(adopted_id), flow_rate_m3s=0.16)
    assert derived["design_id"] == design_id
    assert derived["export_job_id"] == export_job.id
    derived_spro = Path(derived["case_spro"])
    assert "vflow_out = 0.16" in derived_spro.read_text(encoding="utf-8")
    assert runtime.simerics.platform.inspect_spro(derived_spro)["mesh_binding"]["design_id"] == design_id

    solver_case = runtime.simerics.set_solver(str(adopted_id), flow_numeric_velocity="2ndorderupwind")
    assert solver_case["design_id"] == design_id
    linked = runtime.designs.inspect(design_id=design_id)
    assert {item["kind"] for item in linked["related"]["derived_cases"]} == {
        "operating_point_case",
        "solver_case",
    }

    monkeypatch.setattr(runtime.simerics.platform, "run_solver", _fake_run_solver)
    first_run = runtime.simerics.submit_run(str(derived_spro), iterations=10)
    assert first_run.payload["provenance"] == {
        "design_id": design_id,
        "export_job_id": export_job.id,
    }
    assert run_job(runtime, first_run.id) == 0
    done_run = runtime.job_store.require_job(first_run.id)
    assert done_run.state == JobState.SUCCEEDED
    assert done_run.result["provenance"]["design_id"] == design_id
    assert done_run.result["last_iteration"] == 10

    continued = runtime.simerics.submit_continue(first_run.id, total_iterations=20)
    assert continued.payload["provenance"]["design_id"] == design_id
    assert run_job(runtime, continued.id) == 0
    done_continue = runtime.job_store.require_job(continued.id)
    assert done_continue.state == JobState.SUCCEEDED
    assert done_continue.result["first_iteration"] == 11
    assert done_continue.result["last_iteration"] == 20
    assert done_continue.result["provenance"] == done_run.result["provenance"]

    linked = runtime.designs.inspect(design_id=design_id)
    simulations = linked["related"]["simulations"]
    assert [(item["kind"], item["job_id"]) for item in simulations] == [
        ("simulation_run", first_run.id),
        ("simulation_continue", continued.id),
    ]
    assert simulations[1]["details"]["parent_job_id"] == first_run.id
    assert runtime.simerics.get_results(first_run.id)["provenance"]["design_id"] == design_id
    analysis = runtime.simerics.analyze_run(continued.id, history_job_ids=[first_run.id, continued.id])
    assert analysis["provenance"]["design_id"] == design_id
    assert len(runtime.designs.inspect(design_id=design_id)["related"]["exports"]) == 1
    from datetime import timedelta

    from cfturbo_mcp.modules.jobs.models import utc_now

    protected = {job.id for job in runtime.job_store.terminal_jobs_before(utc_now() + timedelta(days=1))}
    assert export_job.id not in protected
    assert first_run.id not in protected
    assert continued.id not in protected

    # A late failed job must not leave a false successful simulation association.
    bad_run = runtime.simerics.submit_run(str(adopted_id), iterations=10)
    original_execute = runtime.simerics.execute_run

    def fail_after_link(job_id):
        original_execute(job_id)
        raise RuntimeError("simulated failure after result link")

    monkeypatch.setattr(runtime.simerics, "execute_run", fail_after_link)
    assert run_job(runtime, bad_run.id) == 1
    linked_after_failure = runtime.designs.inspect(design_id=design_id)
    assert all(item["job_id"] != bad_run.id for item in linked_after_failure["related"]["simulations"])


def test_export_design_id_rejects_mismatched_source_and_untracked_export_has_no_link(tmp_path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "design.cft"
    source.write_text(DESIGN_CFT, encoding="utf-8")
    design = runtime.designs.register(str(source))
    other = tmp_path / "other.cft"
    other.write_text(DESIGN_CFT.replace("<Title>provenance fixture</Title>", "<Title>other</Title>"), encoding="utf-8")
    with pytest.raises(ParameterError, match="does not match"):
        runtime.cfturbo.submit_export(str(other), design_id=design["design_id"])

    runtime.cfturbo.terminal = FakeCftTerminal()
    job = runtime.cfturbo.submit_export(str(source))
    assert job.payload["design_id"] is None
    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.result["design_id"] is None
    assert done.result["provenance_file"] is None
    linked = runtime.designs.inspect(design_id=design["design_id"])
    assert linked["related"]["exports"] == []
