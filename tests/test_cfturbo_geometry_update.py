from __future__ import annotations

import hashlib
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.cfturbo.codec import CfturboCodec
from cfturbo_mcp.modules.jobs.models import JobState
from cfturbo_mcp.shared.errors import ParameterError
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
<MainDimensions><MainDimensionsElement><AutoUpdate>False</AutoUpdate><ParaEffAutoUpdate>False</ParaEffAutoUpdate>
<d2Type>Psi</d2Type><b2Type>b2d2</b2Type><dsType>Eps</dsType>
<Psi>0.985</Psi><b2_d2>0.081</b2_d2><Eps>0.123</Eps>
<d2>0.161</d2><b2>0.013</b2><dS>0.0811</dS><dH>0.0188</dH>
</MainDimensionsElement></MainDimensions>
<BladeProperties><nBl Type="Integer">6</nBl>
<AutoUpdate1 Type="Boolean">True</AutoUpdate1><AutoUpdate2 Type="Boolean">True</AutoUpdate2>
<Geometry>RuledSurface</Geometry>
<BetaModeLE Type="Enum">Linear</BetaModeLE><BetaModeTE Type="Enum">Linear</BetaModeTE>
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
        requested_angles: dict[str, dict[str, str]] = {}
        for tag in ("Beta1", "Beta2"):
            node = component.find(f".//BladePropsArray/BladePropsML/{tag}")
            if node is None:
                continue
            values = {
                value.attrib["Index"]: value.text.strip()
                for value in node.findall("Value")
                if value.attrib.get("Index") is not None and (value.text or "").strip()
            }
            if values:
                requested_angles[tag] = values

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
        for tag, values in requested_angles.items():
            destination = blades.find(f".//{tag}")
            if destination is None:
                continue
            for child in list(destination):
                destination.remove(child)
            for index, value in values.items():
                element = ET.SubElement(destination, "Value", {"Type": "Float", "Index": index})
                element.text = value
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
            angle_leaves = ""
            if requested_angles:
                arrays = "".join(
                    f'<{tag} Count="5" Type="Array1" Unit="rad">'
                    + "".join(
                        f'<Value Type="Float" Index="{index}">{value}</Value>'
                        for index, value in sorted(values.items())
                    )
                    + f"</{tag}>"
                    for tag, values in requested_angles.items()
                )
                angle_leaves = (
                    f'<BladePropsArray Type="Object" Name="BladeValues">'
                    f'<BladePropsML Type="Object" Name="Main blade" Index="0">{arrays}</BladePropsML>'
                    "</BladePropsArray>"
                )
            updates_xml = (
                "<CFturboProject><PolyList_CFturboDesign><CFturboDesign_RadialImpeller>"
                f"<MainDimensions><MainDimensionsElement>{main_leaves}</MainDimensionsElement></MainDimensions>"
                f"<BladeProperties>{blade_leaves}{angle_leaves}</BladeProperties>"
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
    assert len(available_ids) == 17
    angle_items = [
        item for item in root["batch_inputs"]["available"] if item["id"].startswith("impeller.blade_angle_")
    ]
    assert len(angle_items) == 6
    assert all(item["requires_unlock"] is True for item in angle_items)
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


def test_blade_angle_update_auto_unlocks_and_writes_independent_hub_shroud(tmp_path):
    runtime, root, source = _registered_fixture(tmp_path)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    runtime.cfturbo.terminal = GeometryTerminal()
    job = runtime.cfturbo.submit_update(
        {
            "impeller.blade_angle_le_hub_deg": 20.0,
            "impeller.blade_angle_le_shroud_deg": 18.0,
            "impeller.blade_angle_te_hub_deg": 24.0,
            "impeller.blade_angle_te_shroud_deg": 28.0,
        },
        parent_design_id=root["design_id"],
        label="blade angle distribution",
    )
    assert run_job(runtime, job.id) == 0
    result = runtime.job_store.require_job(job.id).result
    assert result["manual_unlock"] == {
        "AutoUpdate1": {"before": True, "after": False},
        "AutoUpdate2": {"before": True, "after": False},
        "BetaModeLE": {"before": "Linear", "after": "Linear"},
        "BetaModeTE": {"before": "Linear", "after": "Linear"},
    }
    realized = result["realized"]
    assert realized["impeller.blade_angle_le_hub_deg"] == pytest.approx(20.0)
    assert realized["impeller.blade_angle_le_shroud_deg"] == pytest.approx(18.0)
    assert realized["impeller.blade_angle_te_hub_deg"] == pytest.approx(24.0)
    assert realized["impeller.blade_angle_te_shroud_deg"] == pytest.approx(28.0)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash

    child = runtime.designs.inspect(design_id=result["design_id"])
    assert child["observed"]["impeller"]["blade_property_auto_update"] == {
        "AutoUpdate1": False,
        "AutoUpdate2": False,
    }
    leading = child["observed"]["impeller"]["blade_angle_leading_edge_deg"]
    trailing = child["observed"]["impeller"]["blade_angle_trailing_edge_deg"]
    assert leading["0"] == pytest.approx(20.0)
    assert leading["4"] == pytest.approx(18.0)
    assert trailing["0"] == pytest.approx(24.0)
    assert trailing["4"] == pytest.approx(28.0)
    assert child["changes"]["manual_unlock"]["AutoUpdate1"]["before"] is True
    assert child["changes"]["manual_unlock"]["AutoUpdate1"]["after"] is False


def test_prepare_manual_blade_angles_preserves_user_mode_and_keeps_linear(tmp_path):
    source = tmp_path / "linear.cft"
    source.write_text(
        GEOMETRY_CFT.replace(
            '<BetaModeTE Type="Enum">Linear</BetaModeTE>',
            '<BetaModeTE Type="Enum">User</BetaModeTE>',
        ),
        encoding="utf-8",
    )
    state = CfturboCodec().prepare_manual_blade_angles(source, linear_le=True, linear_te=True)
    assert state["AutoUpdate1"] == {"before": True, "after": False}
    assert state["AutoUpdate2"] == {"before": True, "after": False}
    assert state["BetaModeLE"] == {"before": "Linear", "after": "Linear"}
    assert state["BetaModeTE"] == {"before": "User", "after": "User"}
    root = ET.parse(source).getroot()
    blades = root.find(".//CFturboDesign_RadialImpeller/BladeProperties")
    assert blades is not None
    tags = [child.tag for child in blades]
    assert tags.index("BetaModeLE") < tags.index("BladePropsArray")
    assert blades.findtext("BetaModeLE") == "Linear"
    assert blades.findtext("BetaModeTE") == "User"
    assert blades.findtext("AutoUpdate1") == "False"
    assert blades.findtext("AutoUpdate2") == "False"
    beta1 = blades.find(".//BladePropsML/Beta1")
    assert beta1 is not None
    assert [value.attrib["Index"] for value in beta1.findall("Value")] == ["0", "4"]
    beta2 = blades.find(".//BladePropsML/Beta2")
    assert beta2 is not None
    assert [value.attrib["Index"] for value in beta2.findall("Value")] == ["0", "4"]


def test_prepare_manual_blade_angles_materializes_shroud_endpoint_for_uniform_source(tmp_path):
    source = tmp_path / "uniform.cft"
    text = GEOMETRY_CFT.replace(
        "<Geometry>RuledSurface</Geometry>\n",
        "",
    ).replace(
        '<BetaModeLE Type="Enum">Linear</BetaModeLE><BetaModeTE Type="Enum">Linear</BetaModeTE>\n',
        "",
    )
    text = text.replace(
        '<Value Type="Float" Index="4">0.314159265358979</Value>', ""
    ).replace('<Value Type="Float" Index="4">0.359537825910832</Value>', "")
    source.write_text(text, encoding="utf-8")
    state = CfturboCodec().prepare_manual_blade_angles(source, linear_le=True, linear_te=False)
    assert state["BetaModeLE"] == {"before": None, "after": "Linear"}
    assert "BetaModeTE" not in state
    root = ET.parse(source).getroot()
    blades = root.find(".//CFturboDesign_RadialImpeller/BladeProperties")
    assert blades is not None
    beta1 = blades.find(".//BladePropsML/Beta1")
    assert beta1 is not None
    values = {value.attrib["Index"]: float(value.text) for value in beta1.findall("Value")}
    assert set(values) == {"0", "4"}
    assert values["4"] == pytest.approx(values["0"])
    beta2 = blades.find(".//BladePropsML/Beta2")
    assert beta2 is not None
    assert [value.attrib["Index"] for value in beta2.findall("Value")] == ["0"]


def test_prepare_manual_design_creates_auditable_child_without_touching_source(tmp_path):
    runtime, root, source = _registered_fixture(tmp_path)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    original_parent = runtime.designs.inspect(design_id=root["design_id"])

    manual = runtime.cfturbo.prepare_manual_design(
        parent_design_id=root["design_id"],
        label="manualized candidate",
    )
    assert manual["origin"] == "manualize"
    assert manual["parent_design_id"] == root["design_id"]
    changes = manual["changes"]["manualization"]
    assert changes["main_dimensions_auto_update"] == {"before": False, "after": False}
    assert changes["diameter_selection_mode"] == {"before": "Psi", "after": "NONE"}
    assert changes["outlet_width_selection_mode"] == {"before": "b2d2", "after": "NONE"}
    assert changes["blade_angle_auto_update_1"] == {"before": True, "after": False}
    assert changes["blade_angle_auto_update_2"] == {"before": True, "after": False}
    assert changes["efficiency_auto_update"] == {"before": False, "after": False}

    observed = manual["observed"]["impeller"]
    assert observed["main_dimensions_auto_update"] is False
    assert observed["diameter_selection_mode"] == "NONE"
    assert observed["outlet_width_selection_mode"] == "NONE"
    assert observed["blade_property_auto_update"] == {"AutoUpdate1": False, "AutoUpdate2": False}
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash
    untouched = runtime.designs.inspect(design_id=root["design_id"])
    assert untouched["observed"] == original_parent["observed"]
    assert untouched["project"]["sha256"] == original_parent["project"]["sha256"]
    assert [item["design_id"] for item in untouched["lineage"]["children"]] == [manual["design_id"]]

    with pytest.raises(ParameterError, match="at least one"):
        runtime.cfturbo.prepare_manual_design(
            source_cft=str(source),
            manual_main_dimensions=False,
            manual_blade_angles=False,
            manual_efficiency=False,
        )


def test_prepare_manual_design_targets_impeller_in_multi_component_project(tmp_path):
    runtime = _runtime(tmp_path)
    stator = (
        '<CFturboDesign_Stator Type="Object" Name="[Stator_1]" Index="0">'
        "<MainDimensionsElement><AutoUpdate>True</AutoUpdate><d2>0.1</d2></MainDimensionsElement>"
        "</CFturboDesign_Stator>"
    )
    multi = GEOMETRY_CFT.replace(
        "<PolyList_CFturboDesign>\n<CFturboDesign_RadialImpeller",
        "<PolyList_CFturboDesign>\n" + stator + "\n<CFturboDesign_RadialImpeller",
    )
    assert "<CFturboDesign_Stator" in multi
    source = tmp_path / "multi.cft"
    source.write_text(multi, encoding="utf-8")
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()

    manual = runtime.cfturbo.prepare_manual_design(source_cft=str(source), label="multi manual")
    assert manual["origin"] == "manualize"
    assert [item["name"] for item in manual["project"]["components"]] == ["[Stator_1]", "[Impeller_1]"]
    changes = manual["changes"]["manualization"]
    assert changes["diameter_selection_mode"] == {"before": "Psi", "after": "NONE"}
    assert changes["outlet_width_selection_mode"] == {"before": "b2d2", "after": "NONE"}
    assert changes["blade_angle_auto_update_1"] == {"before": True, "after": False}
    assert changes["blade_angle_auto_update_2"] == {"before": True, "after": False}

    artifact = runtime.designs.immutable_path(manual["design_id"])
    root = ET.parse(artifact).getroot()
    stator_main = root.find(".//CFturboDesign_Stator/MainDimensionsElement")
    assert stator_main is not None
    assert stator_main.findtext("AutoUpdate") == "True"
    assert stator_main.findtext("d2") == "0.1"
    impeller_main = root.find(".//CFturboDesign_RadialImpeller/MainDimensions/MainDimensionsElement")
    assert impeller_main is not None
    assert impeller_main.findtext("AutoUpdate") == "False"
    assert impeller_main.findtext("d2Type") == "NONE"
    assert impeller_main.findtext("b2Type") == "NONE"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash


def test_spanwise_angle_params_are_rejected_for_cylindrical_blade_geometry(tmp_path):
    runtime = _runtime(tmp_path)
    cylindrical = GEOMETRY_CFT.replace(
        "<Geometry>RuledSurface</Geometry>", "<Geometry>Cylindrical</Geometry>"
    ).replace(
        '<BetaModeLE Type="Enum">Linear</BetaModeLE><BetaModeTE Type="Enum">Linear</BetaModeTE>',
        "",
    )
    source = tmp_path / "cylindrical.cft"
    source.write_text(cylindrical, encoding="utf-8")
    root = runtime.designs.register(str(source), label="cylindrical baseline")
    unavailable = {item["id"]: item for item in root["batch_inputs"]["unavailable"]}
    for key in (
        "impeller.blade_angle_le_hub_deg",
        "impeller.blade_angle_le_shroud_deg",
        "impeller.blade_angle_te_hub_deg",
        "impeller.blade_angle_te_shroud_deg",
    ):
        assert unavailable[key]["reason"] == "blade_geometry_mode_has_no_spanwise_distribution"
        assert unavailable[key]["observed_mode"] == "Cylindrical"
    available_ids = {item["id"] for item in root["batch_inputs"]["available"]}
    assert {"impeller.blade_angle_le_deg", "impeller.blade_angle_te_deg"} <= available_ids

    with pytest.raises(ParameterError, match="geometry mode 'Cylindrical'"):
        runtime.cfturbo.submit_update(
            {"impeller.blade_angle_le_shroud_deg": 15.0},
            parent_design_id=root["design_id"],
        )
    with pytest.raises(ParameterError, match="geometry mode 'Cylindrical'"):
        runtime.cfturbo.submit_evaluate_candidates(
            [{"label": "spanwise", "updates": {"impeller.blade_angle_te_hub_deg": 22.0}}],
            parent_design_id=root["design_id"],
        )
    uniform_job = runtime.cfturbo.submit_update(
        {"impeller.blade_angle_le_deg": 20.0},
        parent_design_id=root["design_id"],
        label="uniform angle remains available",
    )
    assert uniform_job.operation == "cft_apply_updates"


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


def test_wrap_angle_below_360_conflicts_with_diffuser_height_offset(tmp_path):
    runtime = _runtime(tmp_path)
    project = tmp_path / "volute.cft"
    project.write_text(
        '<CFturboFile Version="2026.2"><CFturboProject>'
        "<DesignPoint_Pump><QFlow>0.0138888888889</QFlow><Head>30</Head>"
        "<nRot>48.3333333333333</nRot></DesignPoint_Pump>"
        "<PolyList_CFturboDesign>"
        '<CFturboDesign_Stator Type="Object" Name="[Stator_1]" Index="0">'
        "<MainDimensionsElement><StatorLossType>Zeta</StatorLossType>"
        "<LossCoefficient>0</LossCoefficient></MainDimensionsElement>"
        "</CFturboDesign_Stator>"
        '<CFturboDesign_OutletVolute Type="Object" Name="[Volute_1]" Index="1">'
        "<SpiralCasing><Angle>6.28318530717959</Angle><AutoUpdate>False</AutoUpdate>"
        "<SwirlExp>1</SwirlExp></SpiralCasing>"
        "<SpiralCasingDiff><Diameter>0.0644</Diameter><GrowthRatio>0</GrowthRatio>"
        "<HeightOffset>0</HeightOffset></SpiralCasingDiff>"
        "<SpiralCasingCutwater><PhiT0>0.4869</PhiT0></SpiralCasingCutwater>"
        "</CFturboDesign_OutletVolute></PolyList_CFturboDesign>"
        "</CFturboProject></CFturboFile>",
        encoding="utf-8",
    )
    with pytest.raises(ParameterError, match="wrap angle"):
        runtime.cfturbo.submit_update(
            {
                "volute.wrap_angle_deg": 355.0,
                "volute.diffuser_height_offset_m": 0.001,
            },
            source_cft=str(project),
        )
    accepted = runtime.cfturbo.submit_update(
        {
            "volute.wrap_angle_deg": 360.0,
            "volute.diffuser_height_offset_m": 0.001,
        },
        source_cft=str(project),
    )
    assert accepted.operation == "cft_apply_updates"
