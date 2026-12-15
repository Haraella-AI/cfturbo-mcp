import xml.etree.ElementTree as ET

import pytest

from cfturbo_mcp.adapters.cfturbo.batch import parse_result, read_version, render_update_batch
from cfturbo_mcp.domain.parameters import PARAMETERS, canonicalize_updates, realize_requested


def test_unit_explicit_parameter_catalog():
    by_id = {item.id: item for item in PARAMETERS}
    assert by_id["design.flow_rate_m3s"].unit == "m³/s"
    assert by_id["design.flow_rate_m3h"].unit == "m³/h"
    assert by_id["design.head_m"].unit == "m"
    assert len({(item.parent, item.xml_tag) for item in PARAMETERS}) == 2


def test_convert_flow_and_reject_alias_conflict_and_unknown():
    canonical, keys = canonicalize_updates({"design.flow_rate_m3h": 522.0})
    assert keys == ["design.flow_rate_m3h"]
    assert canonical[(("DesignPoint_Pump",), "QFlow")] == pytest.approx(0.145, rel=1e-15)
    assert realize_requested(keys, {"QFlow": 0.145})["design.flow_rate_m3h"] == pytest.approx(522.0)
    with pytest.raises(ValueError, match="conflicts"):
        canonicalize_updates({"design.flow_rate_m3h": 522.0, "design.flow_rate_m3s": 0.145})
    with pytest.raises(ValueError, match="unknown"):
        canonicalize_updates({"design.made_up": 1})
    with pytest.raises(ValueError, match="greater than zero"):
        canonicalize_updates({"design.head_m": 0})


def test_render_batch_uses_internal_units_and_parses_returned_values(tmp_path):
    canonical, _ = canonicalize_updates({"design.flow_rate_m3h": 540.0, "design.head_m": 162.5})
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
    assert parsed["values"]["QFlow"] == pytest.approx(0.15, rel=1e-15)
    assert parsed["values"]["Head"] == 162.5
