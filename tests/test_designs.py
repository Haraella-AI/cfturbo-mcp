from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.jobs.models import JobState
from cfturbo_mcp.shared.errors import DesignNotFoundError, ParameterError
from cfturbo_mcp.worker import run_job

PROJECT = """<?xml version="1.0" encoding="UTF-8"?>
<CFturboFile Version="2026.2.0.0"><CFturboProject><Title>fixture pump</Title>
<ProjectType>Pump</ProjectType><CurrentDesignIndex>0</CurrentDesignIndex>
<DesignPoint_Pump><nRot>59.6666666666667</nRot><QFlow>0.145</QFlow><Head>152</Head></DesignPoint_Pump>
<PolyList_CFturboDesign><CFturboDesign_RadialImpeller Name="Impeller" Index="1">
<MainDimensions><MainDimensionsElement><Psi>0.95</Psi><b2_d2>0.092</b2_d2><Eps>0.142</Eps>
<EtaH>0.926</EtaH><EtaV>0.972</EtaV><EtaM>0.992</EtaM>
<d2>0.311</d2><b2>0.023</b2><dS>0.1636</dS><dH>0.089</dH></MainDimensionsElement></MainDimensions>
<BladeProperties><nBl>7</nBl></BladeProperties>
</CFturboDesign_RadialImpeller></PolyList_CFturboDesign>
</CFturboProject></CFturboFile>"""


def _runtime(tmp_path):
    apps = tmp_path / "apps"
    apps.mkdir()
    cft = apps / "CFturbo.exe"
    cft.write_bytes(b"MZ" + b"0" * 32)
    plus = apps / "SimericsMP+.exe"
    plus.write_bytes(b"MZ" + b"0" * 32)
    config = ServerConfig.from_values(
        state_dir=tmp_path / "state",
        cfturbo_exe=cft,
        simerics_plus_exe=plus,
        simerics_mp_exe=apps / "SimericsMP.exe",
    )
    return build_runtime(config)


class FakeTerminal:
    def __init__(self) -> None:
        self.calls = []

    def execute(self, kind, payload, *, timeout_s, should_cancel=None):
        assert kind == "cfturbo.batch_update"
        work = Path(payload["working_dir"])
        batch = ET.parse(work / payload["batch_file"]).getroot()
        values = []
        for leaf in batch.findall(".//DesignPoint_Pump/*"):
            value = float(leaf.text) * (1.002 if leaf.tag == "Head" else 1.0)
            values.append(f'<{leaf.tag} Type="Float">{value:.17g}</{leaf.tag}>')
        result = (
            '<CFturboFile Version="2026.2"><CFturboBatchProject InputFile=".\\input.cft"><Updates>'
            '<CFturboProject Type="Object" Version="2026.2"><DesignPoint_Pump Type="Object">'
            + "".join(values)
            + '</DesignPoint_Pump></CFturboProject></Updates><BatchAction Name="Save">'
            "<OutputFile>updated.cft</OutputFile><State>success</State></BatchAction>"
            "<Output/></CFturboBatchProject></CFturboFile>"
        )
        (work / "input.cft-res").write_text(result, encoding="utf-8")
        project = (
            '<CFturboFile Version="2026.2"><CFturboProject><DesignPoint_Pump>'
            + "".join(values)
            + "</DesignPoint_Pump></CFturboProject></CFturboFile>"
        )
        (work / "updated.cft").write_text(project, encoding="utf-8")
        (work / payload["log_file"]).write_text("test process returned\n", encoding="utf-8")
        self.calls.append(payload)
        return {"status": "process_returned", "returncode": 0, "duration_ms": 5}


def test_register_snapshot_inspect_and_source_immutability(tmp_path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "existing pump.cft"
    source.write_text(PROJECT, encoding="utf-8")
    original_sha = hashlib.sha256(source.read_bytes()).hexdigest()

    registered = runtime.designs.register(str(source), label="CP baseline", note="imported fixture")
    design_id = registered["design_id"]
    assert design_id.startswith("dsg_") and len(design_id) == 20
    assert registered["registered"] is True
    assert registered["parent_design_id"] is None
    assert registered["origin"] == "register"
    assert registered["label"] == "CP baseline"
    assert registered["note"] == "imported fixture"
    assert registered["project"]["sha256"] == original_sha
    assert Path(registered["project"]["path"]).is_file()
    assert registered["parameters"]["design.flow_rate_m3s"]["value"] == pytest.approx(0.145)
    assert registered["parameters"]["design.speed_rpm"]["value"] == pytest.approx(3580.0)
    assert registered["parameters"]["impeller.outlet_diameter_m"]["value"] == 0.311
    assert registered["parameters"]["impeller.outlet_width_m"]["value"] == 0.023
    assert registered["parameters"]["impeller.suction_diameter_m"]["value"] == 0.1636
    assert registered["parameters"]["impeller.hub_diameter_m"]["value"] == 0.089
    assert registered["parameters"]["impeller.blade_count"]["value"] == 7
    assert registered["geometry"]["outlet_diameter_m"] == 0.311
    assert registered["lineage"] == {"ancestors": [], "children": []}
    assert registered["observed"]["impeller"]["work_coefficient"] == 0.95
    assert registered["observed"]["impeller"]["main_dimensions_auto_update"] is None
    available_ids = {item["id"] for item in registered["batch_inputs"]["available"]}
    assert available_ids == {
        "design.speed_rpm",
        "design.speed_rps",
        "impeller.blade_count",
    }
    unavailable = {item["id"]: item for item in registered["batch_inputs"]["unavailable"]}
    assert unavailable["impeller.outlet_diameter_m"]["reason"] == "main_dimensions_auto_update_mode_unknown"

    source.write_text(PROJECT.replace("<QFlow>0.145</QFlow>", "<QFlow>0.2</QFlow>"), encoding="utf-8")
    again = runtime.designs.inspect(design_id=design_id)
    assert again["parameters"]["design.flow_rate_m3s"]["value"] == pytest.approx(0.145)
    assert again["project"]["sha256"] == original_sha
    raw = runtime.designs.inspect(source_cft=str(source))
    assert raw["registered"] is False and raw["design_id"] is None
    assert raw["parameters"]["design.flow_rate_m3s"]["value"] == pytest.approx(0.2)
    assert runtime.design_store.count() == 1

    with pytest.raises(ParameterError, match="exactly one"):
        runtime.designs.inspect()
    with pytest.raises(DesignNotFoundError):
        runtime.designs.inspect(design_id="dsg_0000000000000000")


def test_fork_shares_immutable_snapshot_and_records_parent_child_lineage(tmp_path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "fixture.cft"
    source.write_text(PROJECT, encoding="utf-8")
    root = runtime.designs.register(str(source))

    candidate = runtime.designs.fork(root["design_id"], label="candidate for head increase", note="try 160 m")
    assert candidate["parent_design_id"] == root["design_id"]
    assert candidate["origin"] == "fork"
    assert candidate["label"] == "candidate for head increase"
    assert candidate["project"]["sha256"] == root["project"]["sha256"]
    assert candidate["project"]["path"] == root["project"]["path"]
    assert candidate["changes"] == {"operation": "fork"}
    assert candidate["lineage"]["ancestors"][0]["design_id"] == root["design_id"]
    assert candidate["lineage"]["children"] == []
    root_again = runtime.designs.inspect(design_id=root["design_id"])
    assert [item["design_id"] for item in root_again["lineage"]["children"]] == [candidate["design_id"]]
    assert runtime.design_store.count() == 2
    relative = Path(root["project"]["path"]).relative_to(tmp_path / "state").as_posix()
    assert runtime.design_store.referenced_artifact_paths() == {relative}


def test_explicit_update_from_parent_records_realized_child_design(tmp_path):
    runtime = _runtime(tmp_path)
    fake = FakeTerminal()
    runtime.cfturbo.terminal = fake
    source = tmp_path / "fixture.cft"
    source.write_text(PROJECT, encoding="utf-8")
    root = runtime.designs.register(str(source))
    fork = runtime.designs.fork(root["design_id"], label="head candidate")

    job = runtime.cfturbo.submit_update(
        {"design.head_m": 160.0, "design.flow_rate_m3h": 522.0},
        parent_design_id=fork["design_id"],
        label="head 160 m",
    )
    assert job.payload["source_cft"] == root["project"]["path"]
    assert job.payload["parent_design_id"] == fork["design_id"]
    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.state == JobState.SUCCEEDED
    design_id = done.result["design_id"]
    assert design_id is not None
    child = runtime.designs.inspect(design_id=design_id)
    assert child["parent_design_id"] == fork["design_id"]
    assert child["origin"] == "update"
    assert child["label"] == "head 160 m"
    assert child["created_by_job_id"] == job.id
    assert child["project"]["sha256"] != root["project"]["sha256"]
    assert child["parameters"]["design.flow_rate_m3s"]["value"] == pytest.approx(0.145)
    assert child["parameters"]["design.flow_rate_m3h"]["value"] == pytest.approx(522.0)
    assert child["changes"]["requested"]["design.head_m"] == 160.0
    assert child["changes"]["realized"]["design.head_m"] == pytest.approx(160.32)
    assert child["changes"]["adjusted"]["design.head_m"]["requested"] == 160.0
    assert child["changes"]["requested"]["design.flow_rate_m3h"] == 522.0
    assert done.result["cf_turbo_warning_lines"] == []
    assert [item["design_id"] for item in child["lineage"]["ancestors"]] == [
        root["design_id"],
        fork["design_id"],
    ]
    assert child["geometry"]["outlet_diameter_m"] is None
    assert runtime.design_store.count() == 3

    source.write_text(PROJECT.replace("<Head>152</Head>", "<Head>153</Head>"), encoding="utf-8")
    with pytest.raises(ParameterError, match="does not match"):
        runtime.cfturbo.submit_update(
            {"design.head_m": 161.0},
            source_cft=str(source),
            parent_design_id=fork["design_id"],
        )


def test_provisional_child_is_rolled_back_when_creating_job_fails_after_record(tmp_path):
    runtime = _runtime(tmp_path)
    fake = FakeTerminal()
    runtime.cfturbo.terminal = fake
    source = tmp_path / "fixture.cft"
    source.write_text(PROJECT, encoding="utf-8")
    root = runtime.designs.register(str(source))
    job = runtime.cfturbo.submit_update({"design.head_m": 160.0}, parent_design_id=root["design_id"])
    original = runtime.cfturbo.execute_update

    def fail_after_record(job_id):
        original(job_id)
        raise RuntimeError("simulated late worker failure")

    runtime.cfturbo.execute_update = fail_after_record
    assert run_job(runtime, job.id) == 1
    assert runtime.job_store.require_job(job.id).state == JobState.FAILED
    assert runtime.design_store.get_by_job(job.id) is None
    assert runtime.design_store.count() == 1
    assert runtime.designs.inspect(design_id=root["design_id"])["lineage"]["children"] == []


def test_provisional_design_and_link_stay_hidden_through_crash_recovery(tmp_path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "fixture.cft"
    source.write_text(PROJECT, encoding="utf-8")
    root = runtime.designs.register(str(source))
    job = runtime.job_store.create_job("cft_apply_updates", "cfturbo", {})
    assert runtime.job_store.claim(job.id, "dead-worker", lease_seconds=-1) is not None

    runtime.designs.record_update(
        parent_design_id=root["design_id"],
        output_cft=source,
        job_id=job.id,
        requested={},
        realized={},
        adjusted={},
    )
    runtime.designs.record_link(
        root["design_id"],
        "simulation_run",
        job_id=job.id,
        artifact_sha256="a" * 64,
        details={},
    )
    assert runtime.design_store.get_by_job(job.id) is None
    assert runtime.design_store.links(root["design_id"]) == []
    assert runtime.design_store.count() == 1

    assert runtime.job_store.recover_stale_jobs(job_id=job.id) == [job.id]
    assert runtime.job_store.require_job(job.id).state == JobState.INTERRUPTED
    assert runtime.design_store.get_by_job(job.id) is None
    assert runtime.design_store.links(root["design_id"]) == []
    assert runtime.design_store.count() == 1


def test_one_sweep_job_can_record_multiple_distinct_derived_case_links(tmp_path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "fixture.cft"
    source.write_text(PROJECT, encoding="utf-8")
    root = runtime.designs.register(str(source))
    job = runtime.job_store.create_job("pump_curve_run", "experiments", {})
    for digest in ("a" * 64, "b" * 64):
        runtime.designs.record_link(
            root["design_id"],
            "operating_point_case",
            job_id=job.id,
            artifact_sha256=digest,
            details={"digest": digest},
        )
    assert runtime.design_store.links(root["design_id"]) == []
    runtime.job_store.transition(job.id, JobState.RUNNING, "solving")
    runtime.job_store.transition(job.id, JobState.SUCCEEDED, "verified")
    assert {link.artifact_sha256 for link in runtime.design_store.links(root["design_id"])} == {
        "a" * 64,
        "b" * 64,
    }
