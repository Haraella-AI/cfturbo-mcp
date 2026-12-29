from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.jobs.models import JobState
from cfturbo_mcp.worker import run_job

GEOMETRY_CFT = """<?xml version="1.0" encoding="UTF-8"?>
<CFturboFile Version="2026.2">
<CFturboProject>
<Title>renamed impeller fixture</Title><ProjectType>Pump</ProjectType><CurrentDesignIndex>0</CurrentDesignIndex>
<DesignPoint_Pump><QFlow>0.0138888888888889</QFlow><Head>30</Head><nRot>48.3333333333333</nRot>
<ptInlet>100000</ptInlet><EnergyMode>Head</EnergyMode><FlowMode>Volume flow (total)</FlowMode>
<FluidLiquid><FluidRho>998.2</FluidRho></FluidLiquid></DesignPoint_Pump>
<PolyList_CFturboDesign>
<CFturboDesign_RadialImpeller Type="Object" Name="[Impeller_1]" Index="0">
<MainDimensions><MainDimensionsElement><AutoUpdate>False</AutoUpdate>
<d2Type>Psi</d2Type><b2Type>b2d2</b2Type><dsType>Eps</dsType>
<Psi>0.985</Psi><b2_d2>0.081</b2_d2><Eps>0.123</Eps>
<d2>0.161</d2><b2>0.013</b2><dS>0.0811</dS><dH>0.0188</dH>
</MainDimensionsElement></MainDimensions>
<BladeProperties><nBl Type="Integer">6</nBl>
<AutoUpdate1 Type="Boolean">True</AutoUpdate1><AutoUpdate2 Type="Boolean">True</AutoUpdate2>
<BladePropsArray Type="Object" Name="BladeValues"><BladePropsML Type="Object" Name="Main blade" Index="0">
<Beta1 Count="5" Type="Array1" Unit="rad"><Value Type="Float" Index="0">0.314159265358979</Value>
<Value Type="Float" Index="4">0.314159265358979</Value></Beta1>
<Beta2 Count="5" Type="Array1" Unit="rad"><Value Type="Float" Index="0">0.359537825910832</Value>
<Value Type="Float" Index="4">0.359537825910832</Value></Beta2>
</BladePropsML></BladePropsArray>
</BladeProperties>
</CFturboDesign_RadialImpeller>
</PolyList_CFturboDesign>
</CFturboProject>
</CFturboFile>
"""

GOLDEN_GEOMETRY_CONSTRAINTS = {
    "max_sphere_radius_m": 0.00667413916542251,
    "blade_to_blade_distance_le_m": 0.0223942539396915,
    "blade_to_blade_distance_te_m": 0.0292896026403733,
    "hub_to_shroud_distance_te_m": 0.013348278330845,
}


def performance_export_xml(
    *,
    pressure_at_design: float = 2.93451894742715,
    efficiency_at_design: float = 78.6889081218302,
) -> str:
    """Two-point slices of the real baseline .cft-pp bracketing 50 m3/h at rho=998.2."""
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<CFturboPerformancePredictionFile Version="2026.2"><Version>2026.2.2</Version>
<Characteristic>
<Curve Type="Object" Name="Δpt - ṁ" Desc="Total pressure diff. versus Mass flow">
<Points Count="2" Type="Array1">
<Value Type="Vector2" Index="0"><x Type="Float">13.6118181818182</x><y Type="Float">2.96239439678686</y></Value>
<Value Type="Vector2" Index="1"><x Type="Float">13.8638888888889</x><y Type="Float">{pressure_at_design!r}</y></Value>
</Points></Curve>
<Curve Type="Object" Name="η - ṁ" Desc="Efficiency versus Mass flow">
<Points Count="2" Type="Array1">
<Value Type="Vector2" Index="0"><x Type="Float">13.6118181818182</x><y Type="Float">78.7896713911426</y></Value>
<Value Type="Vector2" Index="1"><x Type="Float">13.8638888888889</x><y Type="Float">{efficiency_at_design!r}</y></Value>
</Points></Curve>
</Characteristic></CFturboPerformancePredictionFile>"""


class GeometryTerminal:
    """Simulate CFturbo at the batch boundary, including renamed components and hints."""

    def __init__(
        self, *, empty_realized: bool = False, performance_xml: str | None = None
    ) -> None:
        self.empty_realized = empty_realized
        self.performance_xml = performance_xml or performance_export_xml()
        self.calls: list[tuple[str, dict[str, object]]] = []

    def execute(self, kind, payload, *, timeout_s, should_cancel=None):
        assert kind == "cfturbo.batch_update"
        self.calls.append((kind, payload))
        work = Path(payload["working_dir"])
        batch = ET.parse(work / payload["batch_file"]).getroot()
        component = batch.find(
            ".//Updates/CFturboProject/PolyList_CFturboDesign/CFturboDesign_RadialImpeller"
        )
        assert component is not None
        assert component.attrib["Name"] == "[Impeller_1]"
        assert component.attrib["Index"] == "1"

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
            # CFturbo may auto-adapt blade angles while AutoUpdate1/2 is true.
            trailing = blades.find(".//Beta2")
            assert trailing is not None
            for value in trailing.findall("Value"):
                value.text = repr(math.radians(26.0))
        tree.write(work / "updated.cft", encoding="utf-8", xml_declaration=True)

        export_action = batch.find(".//BatchAction[@Name='Export']")
        if export_action is not None:
            assert export_action.findtext("ExportInterface") == "PerformanceData"
            base_name = export_action.findtext("BaseFileName") or "performance"
            (work / f"{base_name}.cft-pp").write_text(self.performance_xml, encoding="utf-8")

        if batch.find(".//Output//MaxSphereRadius") is not None:
            output_body = (
                "<Output><CFturboProject><PolyList_CFturboDesign>"
                '<CFturboDesign_RadialImpeller Type="Object" Name="[Impeller_1]" Index="0">'
                '<SkeletonLines Type="Object"><Info_RotSym Type="Object" Name="Info_Blade_Passage">'
                + "".join(
                    f"<{tag}>{value!r}</{tag}>"
                    for tag, value in zip(
                        ("MaxSphereRadius", "B2BDistance_LE", "B2BDistance_TE", "H2SDistance_TE"),
                        GOLDEN_GEOMETRY_CONSTRAINTS.values(),
                        strict=True,
                    )
                )
                + "</Info_RotSym></SkeletonLines></CFturboDesign_RadialImpeller>"
                "</PolyList_CFturboDesign></CFturboProject></Output>"
            )
        else:
            output_body = "<Output/>"

        if self.empty_realized:
            updates_xml = ""
        else:
            main_leaves = "".join(
                f"<{tag}>{requested[tag]}</{tag}>" for tag in ("d2", "b2", "dS", "dH") if tag in requested
            )
            blade_leaves = f"<nBl>{requested['nBl']}</nBl>" if "nBl" in requested else ""
            updates_xml = (
                "<CFturboProject><PolyList_CFturboDesign><CFturboDesign_RadialImpeller>"
                f"<MainDimensions><MainDimensionsElement>{main_leaves}</MainDimensionsElement></MainDimensions>"
                f"<BladeProperties>{blade_leaves}</BladeProperties>"
                "</CFturboDesign_RadialImpeller></PolyList_CFturboDesign></CFturboProject>"
            )
        result = (
            '<?xml version="1.0" encoding="UTF-8"?><CFturboFile Version="2026.2"><CFturboBatchProject>'
            f"<Updates>{updates_xml}</Updates>"
            '<BatchAction Type="Object" Name="Save"><OutputFile>updated.cft</OutputFile>'
            '<State Type="Enum">success</State></BatchAction>'
            + output_body
            + "</CFturboBatchProject></CFturboFile>"
        )
        (work / "input.cft-res").write_text(result, encoding="utf-8")
        (work / "update.log").write_text(
            "2026-12-29 10:23:35 [INFO]    BatchMode - Hints available:\n"
            "2026-12-29 10:23:35 [INFO]    BatchMode - Blade properties: 1: [Impeller_1]: "
            "Automated blade angles (βB1, βB2) are active. Values may adapt to changing input parameters.\n"
            "2026-12-29 10:23:35 [INFO]    BatchMode - Save output file: updated.cft\n",
            encoding="utf-8",
        )
        (work / payload["log_file"]).write_text("Batch mode terminated.\n", encoding="utf-8")
        return {"status": "process_returned", "returncode": 0, "duration_ms": 1234}


def _runtime(tmp_path: Path):
    return build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state"))


def _registered_fixture(tmp_path: Path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "11.cft"
    source.write_text(GEOMETRY_CFT, encoding="utf-8")
    root = runtime.designs.register(str(source), label="renamed baseline")
    return runtime, root, source


def test_geometry_update_uses_saved_component_name_and_reports_auto_changes(tmp_path):
    runtime, root, _source = _registered_fixture(tmp_path)
    available_ids = {item["id"] for item in root["batch_inputs"]["available"]}
    assert len(available_ids) == 11
    assert root["batch_inputs"]["target_component"] == {
        "tag": "CFturboDesign_RadialImpeller",
        "name": "[Impeller_1]",
        "index": 0,
    }
    runtime.cfturbo.terminal = GeometryTerminal()

    job = runtime.cfturbo.submit_update(
        {"impeller.outlet_diameter_m": 0.15445, "impeller.blade_count": 5},
        parent_design_id=root["design_id"],
        label="renamed geometry update",
    )
    assert run_job(runtime, job.id) == 0
    done = runtime.job_store.require_job(job.id)
    assert done.state == JobState.SUCCEEDED
    result = done.result
    assert result["component_target"]["name"] == "[Impeller_1]"
    assert result["component_target"]["index"] == 0
    assert result["realized"]["impeller.outlet_diameter_m"] == pytest.approx(0.15445)
    assert result["realized"]["impeller.blade_count"] == 5

    diff = result["geometry_diff"]
    assert diff["outlet_diameter_m"] == {"before": 0.161, "after": pytest.approx(0.15445)}
    assert diff["blade_count"] == {"before": 6, "after": 5}
    assert "blade_angle_trailing_edge_deg" in diff

    assert result["cf_turbo_warning_lines"] == []
    assert any("Automated blade angles" in item for item in result["cf_turbo_hints"])
    assert result["mode_consistency"]["main_dimensions_auto_update"] is False
    assert result["mode_consistency"]["warnings"]
    retained = result["mode_consistency"]["retained_derived_inputs"]
    assert retained["work_coefficient"]["selection_mode"] == "Psi"
    assert retained["outlet_width_ratio"]["selection_mode"] == "b2d2"
    assert retained["intake_coefficient"]["selection_mode"] == "Eps"

    child = runtime.designs.inspect(design_id=result["design_id"])
    assert child["geometry"]["outlet_diameter_m"] == pytest.approx(0.15445)
    assert child["geometry"]["blade_count"] == 5
    trailing = child["observed"]["impeller"]["blade_angle_trailing_edge_deg"]
    assert trailing["0"] == pytest.approx(26.0)
    assert trailing["4"] == pytest.approx(26.0)
    assert child["changes"]["geometry_diff"] == diff
    assert child["changes"]["cf_turbo_hints"] == result["cf_turbo_hints"]
    assert child["changes"]["mode_consistency"]["warnings"] == result["mode_consistency"]["warnings"]


def test_missing_realized_error_names_batch_target_and_carries_hints(tmp_path):
    runtime, root, _source = _registered_fixture(tmp_path)
    runtime.cfturbo.terminal = GeometryTerminal(empty_realized=True)
    job = runtime.cfturbo.submit_update(
        {"impeller.outlet_diameter_m": 0.15445, "impeller.blade_count": 5},
        parent_design_id=root["design_id"],
    )
    assert run_job(runtime, job.id) == 1
    failed = runtime.job_store.require_job(job.id)
    assert failed.state == JobState.FAILED
    assert "batch target" in failed.error_message
    assert "[Impeller_1]" in failed.error_message
    assert "Automated blade angles" in failed.error_message
    assert runtime.design_store.count() == 1


def test_update_options_report_1d_performance_geometry_constraints_and_evidence(tmp_path):
    runtime, root, _source = _registered_fixture(tmp_path)
    runtime.cfturbo.terminal = GeometryTerminal()
    job = runtime.cfturbo.submit_update(
        {"impeller.outlet_diameter_m": 0.15445},
        parent_design_id=root["design_id"],
        include_performance_1d=True,
        include_geometry_constraints=True,
    )
    assert job.payload["include_performance_1d"] is True
    assert job.payload["include_geometry_constraints"] is True
    assert run_job(runtime, job.id) == 0
    result = runtime.job_store.require_job(job.id).result
    assert result["evidence_level"] == "1D"

    performance = result["performance_1d"]
    assert performance["evidence_level"] == "1D"
    design_point = performance["design_point"]
    assert design_point["mass_flow_kg_s"] == pytest.approx(13.863888888888889, rel=1e-9)
    assert design_point["density_kg_m3"] == pytest.approx(998.2)
    assert design_point["efficiency_pct"] == pytest.approx(78.6889081218302, rel=1e-9)
    assert design_point["total_pressure_diff_bar"] == pytest.approx(2.93451894742715, rel=1e-9)
    assert design_point["head_m"] == pytest.approx(29.977725385517825, rel=1e-9)
    assert design_point["within_exported_curve_range"] is True
    curves = {item["semantic"]: item for item in performance["curves"]}
    assert curves["efficiency_pct"]["y_unit"] == "%"
    assert curves["total_pressure_diff_bar"]["y_unit"] == "bar"
    assert curves["efficiency_pct"]["x_unit"] == "kg/s"

    constraints = result["geometry_constraints"]
    assert constraints["evidence_level"] == "1D"
    assert constraints["units"] == {key: "m" for key in GOLDEN_GEOMETRY_CONSTRAINTS}
    for key, value in GOLDEN_GEOMETRY_CONSTRAINTS.items():
        assert constraints[key] == pytest.approx(value)

    roles = {item.role for item in runtime.job_store.artifacts(job.id)}
    assert "design.performance.cft-pp" in roles
    child = runtime.designs.inspect(design_id=result["design_id"])
    assert child["changes"]["evidence_level"] == "1D"
    assert child["changes"]["geometry_constraints"] == constraints
    summary = child["changes"]["performance_1d_summary"]
    assert summary["evidence_level"] == "1D"
    assert summary["design_point"]["efficiency_pct"] == pytest.approx(78.6889081218302, rel=1e-9)
    assert "curves" not in summary


def test_1d_golden_optimized_values(tmp_path):
    runtime, root, _source = _registered_fixture(tmp_path)
    runtime.cfturbo.terminal = GeometryTerminal(
        performance_xml=performance_export_xml(
            pressure_at_design=2.935315049050271,
            efficiency_at_design=78.8313407376897,
        )
    )
    job = runtime.cfturbo.submit_update(
        {"impeller.outlet_diameter_m": 0.15445},
        parent_design_id=root["design_id"],
        include_performance_1d=True,
    )
    assert run_job(runtime, job.id) == 0
    result = runtime.job_store.require_job(job.id).result
    design_point = result["performance_1d"]["design_point"]
    assert design_point["efficiency_pct"] == pytest.approx(78.8313407376897, rel=1e-9)
    assert design_point["total_pressure_diff_bar"] == pytest.approx(2.935315049050271, rel=1e-9)
    assert design_point["head_m"] == pytest.approx(29.985858001549428, rel=1e-9)
    assert "geometry_constraints" not in result


def test_1d_design_point_is_not_evaluated_for_non_volume_flow_mode(tmp_path):
    runtime = _runtime(tmp_path)
    source = tmp_path / "mass-flow.cft"
    source.write_text(
        GEOMETRY_CFT.replace(
            "<FlowMode>Volume flow (total)</FlowMode>",
            "<FlowMode>Mass flow</FlowMode>",
        ),
        encoding="utf-8",
    )
    root = runtime.designs.register(str(source), label="mass-flow baseline")
    runtime.cfturbo.terminal = GeometryTerminal()
    job = runtime.cfturbo.submit_update(
        {"impeller.outlet_diameter_m": 0.15445},
        parent_design_id=root["design_id"],
        include_performance_1d=True,
    )
    assert run_job(runtime, job.id) == 0
    performance = runtime.job_store.require_job(job.id).result["performance_1d"]
    design_point = performance["design_point"]
    assert design_point["flow_mode"] == "Mass flow"
    assert design_point["mass_flow_kg_s"] is None
    assert design_point["flow_m3s"] is None
    assert design_point["efficiency_pct"] is None
    assert design_point["total_pressure_diff_bar"] is None
    assert design_point["head_m"] is None
    assert design_point["within_exported_curve_range"] is False
    assert any("unsupported FlowMode" in note for note in design_point["notes"])
