import xml.etree.ElementTree as ET

import pytest

from cfturbo_mcp.integrations.cfturbo.batch import (
    parse_project_values,
    parse_result,
    read_version,
    render_update_batch,
)
from cfturbo_mcp.shared.parameters import (
    PARAMETERS,
    assess_project_batch_parameters,
    canonicalize_updates,
    describe_project_values,
    realize_requested,
)


def test_unit_explicit_parameter_catalog_includes_design_and_impeller_parameters():
    by_id = {item.id: item for item in PARAMETERS}
    assert by_id["design.flow_rate_m3s"].unit == "m³/s"
    assert by_id["design.flow_rate_m3h"].unit == "m³/h"
    assert by_id["design.head_m"].unit == "m"
    assert by_id["design.speed_rpm"].unit == "rpm"
    assert by_id["design.speed_rps"].unit == "/s"
    assert by_id["design.inlet_total_pressure_pa"].unit == "Pa"
    assert by_id["impeller.blade_count"].xml_type == "Integer"
    assert by_id["impeller.blade_count"].group == "impeller_blades"
    assert by_id["impeller.outlet_diameter_m"].unit == "m"
    assert by_id["impeller.outlet_width_m"].group == "impeller_main_dimensions"
    assert by_id["impeller.suction_diameter_m"].unit == "m"
    assert by_id["impeller.hub_diameter_m"].unit == "m"
    assert len({item.key for item in PARAMETERS}) == 9


def test_convert_flow_speed_and_reject_alias_conflict_unknown_and_bad_ranges():
    canonical, keys = canonicalize_updates({"design.flow_rate_m3h": 522.0})
    assert keys == ["design.flow_rate_m3h"]
    assert canonical[(("DesignPoint_Pump",), "QFlow")] == pytest.approx(0.145, rel=1e-15)
    realized = realize_requested(keys, {"DesignPoint_Pump/QFlow": 0.145})
    assert realized["design.flow_rate_m3h"] == pytest.approx(522.0)

    speed, _ = canonicalize_updates({"design.speed_rpm": 3580.0})
    assert speed[(("DesignPoint_Pump",), "nRot")] == pytest.approx(3580.0 / 60.0)
    realized = realize_requested(["design.speed_rpm"], {"DesignPoint_Pump/nRot": 3580.0 / 60.0})
    assert realized["design.speed_rpm"] == pytest.approx(3580.0)

    blades, _ = canonicalize_updates({"impeller.blade_count": 8})
    blade_key = (
        (
            "PolyList_CFturboDesign",
            "CFturboDesign_RadialImpeller",
            "BladeProperties",
        ),
        "nBl",
    )
    assert blades[blade_key] == 8
    with pytest.raises(ValueError, match="conflicts"):
        canonicalize_updates({"design.flow_rate_m3h": 522.0, "design.flow_rate_m3s": 0.145})
    with pytest.raises(ValueError, match="unknown"):
        canonicalize_updates({"design.made_up": 1})
    with pytest.raises(ValueError, match="greater than zero"):
        canonicalize_updates({"design.head_m": 0})
    with pytest.raises(ValueError, match="integer"):
        canonicalize_updates({"impeller.blade_count": 7.5})


def test_render_batch_matches_cfturbo_template_metadata_and_nested_paths(tmp_path):
    canonical, _ = canonicalize_updates(
        {
            "design.flow_rate_m3h": 540.0,
            "design.head_m": 162.5,
            "design.speed_rpm": 3580.0,
            "impeller.outlet_diameter_m": 0.315,
            "impeller.blade_count": 8,
        }
    )
    text = render_update_batch(
        input_file="input.cft",
        output_file="updated.cft",
        updates_internal=canonical,
        version="2026.2",
    )
    root = ET.fromstring(text)
    assert root.tag == "CFturboFile" and root.attrib["Version"] == "2026.2"
    project = root.find("CFturboBatchProject")
    assert project.attrib["InputFile"] == ".\\input.cft"
    flow = project.find("Updates/CFturboProject/DesignPoint_Pump/QFlow")
    assert flow is not None
    assert float(flow.text) == pytest.approx(0.15, rel=1e-15)
    assert flow.attrib["Unit"] == "m³/s"
    speed = project.find("Updates/CFturboProject/DesignPoint_Pump/nRot")
    assert speed is not None and float(speed.text) == pytest.approx(3580.0 / 60.0)
    assert speed.attrib["Caption"] == "Revolutions"
    assert speed.attrib["Unit"] == "/s"
    diameter = project.find(
        "Updates/CFturboProject/PolyList_CFturboDesign/CFturboDesign_RadialImpeller/"
        "MainDimensions/MainDimensionsElement/d2"
    )
    assert diameter is not None and float(diameter.text) == pytest.approx(0.315)
    assert diameter.attrib["Caption"] == "Impeller diameter"
    blade_count = project.find(
        "Updates/CFturboProject/PolyList_CFturboDesign/CFturboDesign_RadialImpeller/BladeProperties/nBl"
    )
    assert blade_count is not None and blade_count.text == "8"
    assert blade_count.attrib["Type"] == "Integer"
    assert blade_count.attrib["Caption"] == "Number of blades"
    assert "Unit" not in blade_count.attrib
    assert project.findtext("BatchAction/OutputFile") == "updated.cft"

    source = tmp_path / "source.cft"
    source.write_text('<CFturboFile Version="2026.2.0.0"><CFturboProject/></CFturboFile>', encoding="utf-8")
    assert read_version(source) == "2026.2"

    result_text = text.replace("<Updates>", "<Updates><DoneState>ignored</DoneState>", 1).replace(
        "</BatchAction>", '<State Type="Enum">success</State></BatchAction>', 1
    )
    result_path = tmp_path / "input.cft-res"
    result_path.write_text(result_text, encoding="utf-8")
    parsed = parse_result(result_path)
    assert parsed["state"] == "success"
    values = parsed["values"]
    assert values["DesignPoint_Pump/QFlow"] == pytest.approx(0.15, rel=1e-15)
    assert values["DesignPoint_Pump/Head"] == 162.5
    assert values["DesignPoint_Pump/nRot"] == pytest.approx(3580.0 / 60.0)
    assert values[
        "PolyList_CFturboDesign/CFturboDesign_RadialImpeller/MainDimensions/MainDimensionsElement/d2"
    ] == pytest.approx(0.315)
    assert values["PolyList_CFturboDesign/CFturboDesign_RadialImpeller/BladeProperties/nBl"] == 8


def test_parse_project_values_reads_aliases_geometry_and_summary(tmp_path):
    project = tmp_path / "fixture.cft"
    project.write_text(
        """<CFturboFile Version="2026.2"><CFturboProject>
<Title>fixture</Title><ProjectType>Pump</ProjectType><CurrentDesignIndex>2</CurrentDesignIndex>
<DesignPoint_Pump><nRot>59.6666666666667</nRot><QFlow>0.145</QFlow><Head>152</Head>
<ptInlet>200000</ptInlet><EnergyMode>Head</EnergyMode><FlowMode>Volume flow (total)</FlowMode>
<RotDir>Right</RotDir><SwirlMode>Swirlangle</SwirlMode><TtInlet>293.15</TtInlet>
<FluidLiquidModel>Constant</FluidLiquidModel><FluidLiquid><FluidRho>998.2</FluidRho></FluidLiquid></DesignPoint_Pump>
<PolyList_CFturboDesign><CFturboDesign_RadialImpeller>
<MainDimensions><MainDimensionsElement><Psi>0.95</Psi><b2_d2>0.092</b2_d2><AutoUpdate>False</AutoUpdate>
<d2>0.311</d2><b2>0.023</b2><dS>0.1636</dS><dH>0.089</dH></MainDimensionsElement></MainDimensions>
<BladeProperties><nBl>7</nBl></BladeProperties>
</CFturboDesign_RadialImpeller><CFturboDesign_OutletVolute Name="Volute" Index="2"/></PolyList_CFturboDesign>
</CFturboProject></CFturboFile>""",
        encoding="utf-8",
    )
    parsed = parse_project_values(project)
    values = parsed["values"]
    assert values["DesignPoint_Pump/QFlow"] == pytest.approx(0.145)
    assert values["DesignPoint_Pump/nRot"] == pytest.approx(3580.0 / 60.0)
    assert (
        values["PolyList_CFturboDesign/CFturboDesign_RadialImpeller/MainDimensions/MainDimensionsElement/d2"] == 0.311
    )
    assert values["PolyList_CFturboDesign/CFturboDesign_RadialImpeller/BladeProperties/nBl"] == 7
    described = describe_project_values(values)
    assert described["design.speed_rpm"]["value"] == pytest.approx(3580.0)
    assert described["design.inlet_total_pressure_pa"]["value"] == 200000
    assert described["impeller.outlet_width_m"]["value"] == 0.023
    assert described["impeller.blade_count"]["value"] == 7
    assert parsed["summary"]["geometry"]["outlet_diameter_m"] == 0.311
    assert parsed["summary"]["geometry"]["blade_count"] == 7
    observed = parsed["summary"]["observed"]
    assert observed["design_point"]["energy_mode"] == "Head"
    assert observed["design_point"]["flow_mode"] == "Volume flow (total)"
    assert observed["design_point"]["inlet_total_temperature_k"] == 293.15
    assert observed["impeller"]["style"] is None
    assert observed["impeller"]["main_dimensions_auto_update"] is False
    assert observed["impeller"]["work_coefficient"] == 0.95
    assert observed["impeller"]["outlet_width_ratio"] == 0.092
    assert observed["fluid"]["FluidRho"] == 998.2
    assert parsed["summary"]["components"] == [
        {"tag": "CFturboDesign_RadialImpeller", "name": None, "index": None},
        {"tag": "CFturboDesign_OutletVolute", "name": "Volute", "index": 2},
    ]


def test_assess_project_batch_parameters_uses_actual_modes_conservatively():
    values = {spec.element_key: 1 for spec in PARAMETERS if spec.scale_to_internal == 1.0}
    observed: dict[str, object] = {
        "design_point": {"energy_mode": "Head", "flow_mode": "Volume flow (total)"},
        "impeller": {
            "present": True,
            "component_name": "Impeller",
            "style": "Standard",
            "main_dimensions_auto_update": False,
        },
    }
    report = assess_project_batch_parameters(values, observed)
    assert [item["id"] for item in report["available"]] == [spec.id for spec in PARAMETERS]
    assert report["unavailable"] == []
    assert "software capability only" in report["basis"]

    observed["impeller"]["main_dimensions_auto_update"] = True
    observed["design_point"]["flow_mode"] = "Mass flow"
    observed["design_point"]["energy_mode"] = "Pressure rise"
    report = assess_project_batch_parameters(values, observed)
    available_ids = {item["id"] for item in report["available"]}
    assert available_ids == {
        "design.speed_rpm",
        "design.speed_rps",
        "design.inlet_total_pressure_pa",
        "impeller.blade_count",
    }
    reasons = {item["id"]: item for item in report["unavailable"]}
    assert reasons["design.flow_rate_m3s"]["reason"] == "unsupported_flow_mode_for_volume_flow_parameter"
    assert reasons["design.flow_rate_m3s"]["observed_mode"] == "Mass flow"
    assert reasons["design.head_m"]["reason"] == "unsupported_energy_mode_for_head_parameter"
    assert reasons["impeller.outlet_diameter_m"]["reason"] == "main_dimensions_auto_update_enabled"
    assert all("observed_mode" not in item for item in report["unavailable"] if item["id"] == "impeller.blade_count")

    observed["impeller"] = {}
    report = assess_project_batch_parameters({}, observed)
    assert report["available"] == []
    assert all(item["reason"] == "element_not_present_in_saved_project" for item in report["unavailable"])
