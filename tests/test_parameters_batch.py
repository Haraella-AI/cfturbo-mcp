import math
import xml.etree.ElementTree as ET

import pytest

from cfturbo_mcp.integrations.cfturbo.batch import (
    parse_project_values,
    parse_result,
    read_version,
    render_update_batch,
    resolve_batch_component,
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
    assert by_id["impeller.blade_angle_le_deg"].unit == "deg"
    assert by_id["impeller.blade_angle_le_deg"].xml_unit == "rad"
    assert by_id["impeller.blade_angle_le_deg"].array_indices == (0, 4)
    assert by_id["impeller.hydraulic_efficiency"].maximum == 1.0
    assert len({item.key for item in PARAMETERS}) == 14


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
        component_name="[Impeller_1]",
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
    component = project.find(
        "Updates/CFturboProject/PolyList_CFturboDesign/CFturboDesign_RadialImpeller"
    )
    assert component is not None
    assert component.attrib["Name"] == "[Impeller_1]"
    assert component.attrib["Index"] == "1"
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

    with pytest.raises(ValueError, match="no Name attribute"):
        render_update_batch(
            input_file="input.cft",
            output_file="updated.cft",
            updates_internal=canonical,
            version="2026.2",
        )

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
    values = {
        spec.element_key: 1
        for spec in PARAMETERS
        if spec.scale_to_internal == 1.0 or spec.array_count is not None
    }
    observed: dict[str, object] = {
        "design_point": {"energy_mode": "Head", "flow_mode": "Volume flow (total)"},
        "impeller": {
            "present": True,
            "component_name": "Impeller",
            "style": "Standard",
            "main_dimensions_auto_update": False,
            "parameters_auto_update": False,
            "blade_property_auto_update": {"AutoUpdate1": False, "AutoUpdate2": False},
        },
    }
    report = assess_project_batch_parameters(values, observed)
    assert [item["id"] for item in report["available"]] == [spec.id for spec in PARAMETERS]
    assert report["unavailable"] == []
    assert "software capability only" in report["basis"]
    assert report["target_component"] == {
        "tag": "CFturboDesign_RadialImpeller",
        "name": "Impeller",
        "index": None,
    }

    observed["impeller"]["main_dimensions_auto_update"] = True
    observed["impeller"]["parameters_auto_update"] = True
    observed["impeller"]["blade_property_auto_update"] = {"AutoUpdate1": True, "AutoUpdate2": True}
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
    assert reasons["impeller.blade_angle_le_deg"]["reason"] == "blade_property_auto_update_enabled"
    assert reasons["impeller.hydraulic_efficiency"]["reason"] == "parameters_auto_update_enabled"
    assert all("observed_mode" not in item for item in report["unavailable"] if item["id"] == "impeller.blade_count")

    observed["impeller"]["main_dimensions_auto_update"] = False
    observed["impeller"]["component_count"] = 2
    report = assess_project_batch_parameters(values, observed)
    unavailable_ids = {item["id"]: item for item in report["unavailable"]}
    impeller_ids = [spec.id for spec in PARAMETERS if spec.id.startswith("impeller.")]
    assert all(
        unavailable_ids[item_id]["reason"] == "multiple_radial_impellers_not_addressable"
        for item_id in impeller_ids
    )
    assert not set(impeller_ids) & {item["id"] for item in report["available"]}

    observed["impeller"]["component_count"] = 1
    observed["impeller"]["component_name"] = None
    report = assess_project_batch_parameters(values, observed)
    unavailable_ids = {item["id"]: item for item in report["unavailable"]}
    assert all(
        unavailable_ids[item_id]["reason"] == "impeller_component_name_missing" for item_id in impeller_ids
    )
    assert not set(impeller_ids) & {item["id"] for item in report["available"]}

    observed["impeller"] = {}
    report = assess_project_batch_parameters({}, observed)
    assert report["available"] == []
    assert all(item["reason"] == "element_not_present_in_saved_project" for item in report["unavailable"])


def test_resolve_batch_component_reads_saved_name_index_and_blade_angles(tmp_path):
    project = tmp_path / "renamed.cft"
    project.write_text(
        """<CFturboFile Version="2026.2"><CFturboProject>
<DesignPoint_Pump><QFlow>0.0138888888889</QFlow><Head>30</Head><nRot>48.3333333333333</nRot></DesignPoint_Pump>
<PolyList_CFturboDesign><CFturboDesign_RadialImpeller Type="Object" Name="[Impeller_1]" Index="0">
<MainDimensions><MainDimensionsElement><AutoUpdate>False</AutoUpdate>
<d2>0.161</d2><b2>0.013</b2><dS>0.0811</dS><dH>0.0188</dH></MainDimensionsElement></MainDimensions>
<BladeProperties><nBl>6</nBl><AutoUpdate1>True</AutoUpdate1><AutoUpdate2>True</AutoUpdate2>
<BladePropsArray Type="Object" Name="BladeValues"><BladePropsML Type="Object" Name="Main blade" Index="0">
<Beta1 Count="5" Type="Array1"><Value Type="Float" Index="0">0.314159265358979</Value>
<Value Type="Float" Index="4">0.314159265358979</Value></Beta1>
<Beta2 Count="5" Type="Array1"><Value Type="Float" Index="0">0.359537825910832</Value>
<Value Type="Float" Index="4">0.359537825910832</Value></Beta2>
</BladePropsML></BladePropsArray>
</BladeProperties></CFturboDesign_RadialImpeller></PolyList_CFturboDesign>
</CFturboProject></CFturboFile>""",
        encoding="utf-8",
    )
    component = resolve_batch_component(project)
    assert component == {"tag": "CFturboDesign_RadialImpeller", "name": "[Impeller_1]", "index": 0}
    parsed = parse_project_values(project)
    impeller = parsed["summary"]["observed"]["impeller"]
    assert impeller["component_name"] == "[Impeller_1]"
    assert impeller["component_index"] == 0
    assert impeller["component_count"] == 1
    leading = impeller["blade_angle_leading_edge_deg"]
    trailing = impeller["blade_angle_trailing_edge_deg"]
    assert leading["0"] == pytest.approx(18.0)
    assert leading["4"] == pytest.approx(18.0)
    assert trailing["0"] == pytest.approx(20.6, abs=1e-8)
    assert trailing["4"] == pytest.approx(20.6, abs=1e-8)


def test_render_uniform_blade_angles_and_efficiency_presets_roundtrip(tmp_path):
    canonical, keys = canonicalize_updates(
        {
            "impeller.blade_angle_le_deg": 18.0,
            "impeller.blade_angle_te_deg": 26.0,
            "impeller.hydraulic_efficiency": 0.86,
            "impeller.volumetric_efficiency": 0.95,
            "impeller.mechanical_efficiency": 0.92,
        }
    )
    text = render_update_batch(
        input_file="input.cft",
        output_file="updated.cft",
        updates_internal=canonical,
        version="2026.2",
        component_name="[Impeller_1]",
    )
    root = ET.fromstring(text)
    project = root.find("CFturboBatchProject/Updates/CFturboProject")
    beta1 = project.find(
        ".//PolyList_CFturboDesign/CFturboDesign_RadialImpeller/BladeProperties/"
        "BladePropsArray/BladePropsML/Beta1"
    )
    beta2 = project.find(
        ".//PolyList_CFturboDesign/CFturboDesign_RadialImpeller/BladeProperties/"
        "BladePropsArray/BladePropsML/Beta2"
    )
    assert beta1 is not None and beta2 is not None
    assert beta1.attrib["Count"] == "5" and beta1.attrib["Unit"] == "rad"
    beta1_values = {value.attrib["Index"]: float(value.text) for value in beta1.findall("Value")}
    beta2_values = {value.attrib["Index"]: float(value.text) for value in beta2.findall("Value")}
    assert set(beta1_values) == {"0", "4"}
    assert beta1_values["0"] == pytest.approx(math.radians(18.0))
    assert beta1_values["4"] == pytest.approx(math.radians(18.0))
    assert set(beta2_values) == {"0", "4"}
    assert beta2_values["0"] == pytest.approx(math.radians(26.0))
    assert beta2_values["4"] == pytest.approx(math.radians(26.0))
    project_values = root.find(".//Updates/CFturboProject")
    assert float(project_values.findtext(".//EtaH")) == pytest.approx(0.86)
    assert float(project_values.findtext(".//EtaV")) == pytest.approx(0.95)
    assert float(project_values.findtext(".//EtaM")) == pytest.approx(0.92)

    # CFturbo may echo a uniform array with only index 0; realization uses that value
    # for the registered uniform angle parameter.
    echo = """<CFturboFile Version="2026.2"><CFturboBatchProject><Updates><CFturboProject>
<PolyList_CFturboDesign><CFturboDesign_RadialImpeller><BladeProperties>
<BladePropsArray><BladePropsML><Beta1 Count="5" Type="Array1" Unit="rad">
<Value Type="Float" Index="0">0.314159265358979</Value></Beta1>
<Beta2 Count="5" Type="Array1" Unit="rad"><Value Type="Float" Index="0">0.453785605518526</Value></Beta2>
</BladePropsML></BladePropsArray></BladeProperties>
</CFturboDesign_RadialImpeller></PolyList_CFturboDesign></CFturboProject></Updates></CFturboBatchProject></CFturboFile>"""
    path = tmp_path / "input.cft-res"
    path.write_text(echo, encoding="utf-8")
    parsed = parse_result(path)
    realized = realize_requested(
        ["impeller.blade_angle_le_deg", "impeller.blade_angle_te_deg"], parsed["values"]
    )
    assert realized["impeller.blade_angle_le_deg"] == pytest.approx(18.0)
    assert realized["impeller.blade_angle_te_deg"] == pytest.approx(26.0)
