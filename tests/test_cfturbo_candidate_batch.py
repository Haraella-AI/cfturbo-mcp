from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.jobs.models import JobState
from cfturbo_mcp.shared.errors import JobCancelled, ParameterError
from cfturbo_mcp.worker import run_job

BATCH_CFT = """<?xml version="1.0" encoding="UTF-8"?>
<CFturboFile Version="2026.2"><CFturboProject><Title>batch fixture</Title>
<ProjectType>Pump</ProjectType><CurrentDesignIndex>0</CurrentDesignIndex>
<DesignPoint_Pump><QFlow>0.0138888888888889</QFlow><Head>30</Head><nRot>48.3333333333333</nRot>
<ptInlet>100000</ptInlet><EnergyMode>Head</EnergyMode><FlowMode>Volume flow (total)</FlowMode>
<FluidLiquid><FluidRho>998.2</FluidRho></FluidLiquid></DesignPoint_Pump>
<PolyList_CFturboDesign><CFturboDesign_RadialImpeller Type="Object" Name="[Impeller_1]" Index="0">
<MainDimensions><MainDimensionsElement><AutoUpdate>False</AutoUpdate>
<d2Type>Psi</d2Type><b2Type>b2d2</b2Type><dsType>Eps</dsType>
<Psi>0.985</Psi><b2_d2>0.081</b2_d2><Eps>0.123</Eps>
<d2>0.161</d2><b2>0.013</b2><dS>0.0811</dS><dH>0.0188</dH>
</MainDimensionsElement></MainDimensions>
<BladeProperties><nBl>6</nBl><AutoUpdate1>True</AutoUpdate1><AutoUpdate2>True</AutoUpdate2>
<BladePropsArray><BladePropsML Name="Main blade" Index="0">
<Beta1 Count="5"><Value Index="0">0.314159265358979</Value><Value Index="4">0.314159265358979</Value></Beta1>
<Beta2 Count="5"><Value Index="0">0.359537825910832</Value><Value Index="4">0.359537825910832</Value></Beta2>
</BladePropsML></BladePropsArray></BladeProperties>
</CFturboDesign_RadialImpeller></PolyList_CFturboDesign>
</CFturboProject></CFturboFile>"""


class CandidateTerminal:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.on_call = None

    def execute(self, kind, payload, *, timeout_s, should_cancel=None):
        assert kind == "cfturbo.batch_update"
        if should_cancel is not None and should_cancel():
            raise JobCancelled("test cancellation")
        work = Path(payload["working_dir"])
        self.calls.append(dict(payload))
        batch = ET.parse(work / "update.cft-batch").getroot()
        component = batch.find(
            ".//Updates/CFturboProject/PolyList_CFturboDesign/CFturboDesign_RadialImpeller"
        )
        assert component is not None
        assert component.attrib["Name"] == "[Impeller_1]"
        requested: dict[str, str] = {}
        for leaf in component.iter():
            if len(leaf) == 0 and leaf.tag in {"d2", "b2", "dS", "dH", "nBl"} and (leaf.text or "").strip():
                requested[leaf.tag] = leaf.text.strip()
        tree = ET.parse(work / "input.cft")
        project = tree.getroot().find("CFturboProject")
        assert project is not None
        main = project.find(".//MainDimensionsElement")
        blades = project.find(".//BladeProperties")
        assert main is not None and blades is not None
        for tag in ("d2", "b2", "dS", "dH"):
            if tag in requested:
                main.find(tag).text = requested[tag]
        if "nBl" in requested:
            blades.find("nBl").text = requested["nBl"]
        tree.write(work / "updated.cft", encoding="utf-8", xml_declaration=True)

        new_d2 = float(main.findtext("d2") or "0.161")
        failure = abs(new_d2 - 0.199) < 1e-9
        if failure:
            result = (
                '<?xml version="1.0" encoding="UTF-8"?><CFturboFile Version="2026.2"><CFturboBatchProject>'
                '<Updates/><BatchAction Type="Object" Name="Save"><OutputFile>updated.cft</OutputFile>'
                '<State Type="Enum">success</State></BatchAction><Output/></CFturboBatchProject></CFturboFile>'
            )
            (work / "input.cft-res").write_text(result, encoding="utf-8")
            (work / "update.log").write_text(
                "2026-12-29 10:23:35 [INFO]    BatchMode - Hints available:\n"
                "2026-12-29 10:23:35 [INFO]    BatchMode - Blade properties: 1: [Impeller_1]: "
                "Automated blade angles (βB1, βB2) are active.\n"
                "2026-12-29 10:23:35 [INFO]    BatchMode - Save output file: updated.cft\n",
                encoding="utf-8",
            )
            (work / payload["log_file"]).write_text("Batch mode terminated.\n", encoding="utf-8")
            return {"status": "process_returned", "returncode": 0, "duration_ms": 1}

        main_leaves = "".join(
            f"<{tag}>{requested[tag]}</{tag}>" for tag in ("d2", "b2", "dS", "dH") if tag in requested
        )
        blade_leaves = f"<nBl>{requested['nBl']}</nBl>" if "nBl" in requested else ""
        output_body = "<Output/>"
        if batch.find(".//Output//MaxSphereRadius") is not None:
            output_body = (
                "<Output><CFturboProject><PolyList_CFturboDesign><CFturboDesign_RadialImpeller>"
                "<SkeletonLines><Info_RotSym>"
                "<MaxSphereRadius>0.00667413916542251</MaxSphereRadius>"
                "<B2BDistance_LE>0.0223942539396915</B2BDistance_LE>"
                "<B2BDistance_TE>0.0292896026403733</B2BDistance_TE>"
                "<H2SDistance_TE>0.013348278330845</H2SDistance_TE>"
                "</Info_RotSym></SkeletonLines></CFturboDesign_RadialImpeller>"
                "</PolyList_CFturboDesign></CFturboProject></Output>"
            )
        result = (
            '<?xml version="1.0" encoding="UTF-8"?><CFturboFile Version="2026.2"><CFturboBatchProject>'
            "<Updates><CFturboProject><PolyList_CFturboDesign><CFturboDesign_RadialImpeller>"
            f"<MainDimensions><MainDimensionsElement>{main_leaves}</MainDimensionsElement></MainDimensions>"
            f"<BladeProperties>{blade_leaves}</BladeProperties>"
            "</CFturboDesign_RadialImpeller></PolyList_CFturboDesign></CFturboProject></Updates>"
            '<BatchAction Type="Object" Name="Save"><OutputFile>updated.cft</OutputFile>'
            '<State Type="Enum">success</State></BatchAction>'
            + output_body
            + "</CFturboBatchProject></CFturboFile>"
        )
        (work / "input.cft-res").write_text(result, encoding="utf-8")

        export_action = batch.find(".//BatchAction[@Name='Export']")
        if export_action is not None:
            design_point = project.find("DesignPoint_Pump")
            q_m3s = float(design_point.findtext("QFlow") or "0")
            rho = float(project.find(".//FluidLiquid").findtext("FluidRho") or "998.2")
            mass_flow = q_m3s * rho
            eta = 70.0 + new_d2 * 50.0
            dpt = 2.935315049050271
            xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<CFturboPerformancePredictionFile Version="2026.2"><Version>2026.2.2</Version><Characteristic>
<Curve Type="Object" Name="Δpt - ṁ" Desc="Total pressure diff. versus Mass flow"><Points Count="2">
<Value Type="Vector2" Index="0"><x>{mass_flow - 1.0!r}</x><y>{dpt!r}</y></Value>
<Value Type="Vector2" Index="1"><x>{mass_flow + 1.0!r}</x><y>{dpt!r}</y></Value>
</Points></Curve>
<Curve Type="Object" Name="η - ṁ" Desc="Efficiency versus Mass flow"><Points Count="2">
<Value Type="Vector2" Index="0"><x>{mass_flow - 1.0!r}</x><y>{eta!r}</y></Value>
<Value Type="Vector2" Index="1"><x>{mass_flow + 1.0!r}</x><y>{eta!r}</y></Value>
</Points></Curve></Characteristic></CFturboPerformancePredictionFile>"""
            base_name = export_action.findtext("BaseFileName") or "performance"
            (work / f"{base_name}.cft-pp").write_text(xml, encoding="utf-8")
        (work / "update.log").write_text(
            "2026-12-29 10:23:35 [INFO]    BatchMode - Hints available:\n"
            "2026-12-29 10:23:35 [INFO]    BatchMode - Blade properties: 1: [Impeller_1]: "
            "Automated blade angles (βB1, βB2) are active.\n"
            "2026-12-29 10:23:35 [INFO]    BatchMode - Save output file: updated.cft\n",
            encoding="utf-8",
        )
        (work / payload["log_file"]).write_text("Batch mode terminated.\n", encoding="utf-8")
        callback = self.on_call
        self.on_call = None
        if callback is not None:
            callback()
        return {"status": "process_returned", "returncode": 0, "duration_ms": 1234}


def _runtime(tmp_path: Path):
    return build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))


def _registered(tmp_path: Path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "batch.cft"
    source.write_text(BATCH_CFT, encoding="utf-8")
    root = runtime.designs.register(str(source), label="batch baseline")
    return runtime, root


def _candidates():
    return [
        {"label": "d2_155", "updates": {"impeller.outlet_diameter_m": 0.155}},
        {"label": "d2_156", "updates": {"impeller.outlet_diameter_m": 0.156}},
        {"label": "expected_failure", "updates": {"impeller.outlet_diameter_m": 0.199}},
    ]


def test_candidate_batch_records_rows_summary_and_child_designs(tmp_path):
    runtime, root = _registered(tmp_path)
    fake = CandidateTerminal()
    runtime.cfturbo.terminal = fake
    job = runtime.cfturbo.submit_evaluate_candidates(_candidates(), parent_design_id=root["design_id"])
    assert job.operation == "cft_evaluate_candidates"
    assert job.payload["per_candidate_timeout_s"] == 120
    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.state == JobState.SUCCEEDED
    result = done.result
    assert result["evidence_level"] == "1D"
    assert result["candidate_count"] == 3
    assert result["completed_count"] == 3
    assert result["succeeded_count"] == 2
    assert result["failed_count"] == 1
    assert result["partial"] is False
    assert [row["status"] for row in result["results"]] == ["ok", "ok", "failed"]
    assert result["results"][0]["error"] is None
    assert result["results"][0]["performance_1d"]["design_point"]["efficiency_pct"] == pytest.approx(77.75)
    assert result["results"][1]["performance_1d"]["design_point"]["efficiency_pct"] == pytest.approx(77.8)
    assert result["results"][0]["performance_1d"]["design_point"]["head_m"] == pytest.approx(29.985858001549428)
    assert result["results"][0]["geometry_constraints"]["max_sphere_radius_m"] == pytest.approx(
        0.00667413916542251
    )
    assert "Automated blade angles" in result["results"][0]["cf_turbo_hints"][0]
    assert "omitted realized values" in result["results"][2]["error"]
    assert len(result["design_ids"]) == 2
    assert result["results"][2]["design_id"] is None

    assert [call["drain_grace_s"] for call in fake.calls] == [60.0, 60.0, 0.0]
    point_dirs = {Path(str(call["working_dir"])).name for call in fake.calls}
    assert point_dirs == {"001", "002", "003"}

    summary_json = Path(result["summary_json"])
    summary_csv = Path(result["summary_csv"])
    checkpoint = Path(result["checkpoint_file"])
    assert summary_json.is_file() and summary_csv.is_file() and checkpoint.is_file()
    document = json.loads(summary_json.read_text(encoding="utf-8"))
    assert document["complete"] is True and document["succeeded_count"] == 2
    rows = list(csv.DictReader(summary_csv.open(encoding="utf-8-sig")))
    assert [row["status"] for row in rows] == ["ok", "ok", "failed"]
    assert float(rows[0]["eta_pct"]) == pytest.approx(77.75)
    assert rows[2]["design_id"] == ""
    assert "omitted realized values" in rows[2]["error"]

    roles = {item.role for item in runtime.job_store.artifacts(job.id)}
    assert {
        "batch.summary.json",
        "batch.summary.csv",
        "batch.checkpoint.json",
        "candidate.001.design.updated.cft",
        "candidate.001.design.performance.cft-pp",
        "candidate.001.design.result.cft-res",
        "candidate.003.log.update.log",
    } <= roles

    child = runtime.designs.inspect(design_id=result["results"][0]["design_id"])
    assert child["parent_design_id"] == root["design_id"]
    assert child["origin"] == "update"
    assert child["lineage"]["ancestors"][0]["design_id"] == root["design_id"]
    assert child["changes"]["candidate_index"] == 1
    assert child["changes"]["candidate_label"] == "d2_155"
    assert child["changes"]["evidence_level"] == "1D"
    assert child["changes"]["performance_1d_summary"]["design_point"]["efficiency_pct"] == pytest.approx(77.75)
    assert child["changes"]["geometry_diff"]["outlet_diameter_m"]["after"] == pytest.approx(0.155)
    children = runtime.designs.inspect(design_id=root["design_id"])["lineage"]["children"]
    assert {item["design_id"] for item in children} == set(result["design_ids"])


def test_candidate_batch_cancel_keeps_partial_checkpoint_and_no_active_children(tmp_path):
    runtime, root = _registered(tmp_path)
    fake = CandidateTerminal()
    runtime.cfturbo.terminal = fake
    job = runtime.cfturbo.submit_evaluate_candidates(
        _candidates(), parent_design_id=root["design_id"], per_candidate_timeout_s=60
    )
    fake.on_call = lambda: runtime.job_store.cancel(job.id)
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.CANCELLED
    work = runtime.config.jobs_dir / job.id / "work"
    document = json.loads((work / "candidates_checkpoint.json").read_text(encoding="utf-8"))
    assert document["complete"] is False
    assert document["completed_count"] == 1
    assert document["succeeded_count"] == 1
    assert document["failed_count"] == 0
    assert document["results"][0]["label"] == "d2_155"
    assert runtime.design_store.count() == 1  # the provisional child was rolled back on cancellation
    roles = {item.role for item in runtime.job_store.artifacts(job.id)}
    assert "batch.checkpoint.json" in roles


def test_candidate_batch_validates_candidates_before_job_creation(tmp_path):
    runtime, root = _registered(tmp_path)
    with pytest.raises(ParameterError, match="non-empty"):
        runtime.cfturbo.submit_evaluate_candidates([], parent_design_id=root["design_id"])
    with pytest.raises(ParameterError, match="duplicate"):
        runtime.cfturbo.submit_evaluate_candidates(
            [
                {"label": "same", "updates": {"impeller.outlet_diameter_m": 0.15}},
                {"label": "same", "updates": {"impeller.outlet_diameter_m": 0.16}},
            ],
            parent_design_id=root["design_id"],
        )
    with pytest.raises(ParameterError, match="unknown parameter"):
        runtime.cfturbo.submit_evaluate_candidates(
            [{"updates": {"made.up": 1}}], parent_design_id=root["design_id"]
        )
    assert runtime.job_store.count_jobs() == 0
