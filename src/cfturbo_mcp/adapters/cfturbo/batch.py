"""Generate CFturbo batch update XML and parse its result/project contracts."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import quoteattr

from cfturbo_mcp.domain.parameters import (
    PARAMETERS,
    PARAMETERS_BY_BATCH_KEY,
    PARAMETERS_BY_ELEMENT,
    PARAMETERS_BY_ELEMENT_KEY,
    CftParameterSpec,
    Number,
    ParameterKey,
)


class _Leaf:
    def __init__(self, spec: CftParameterSpec, value: Number) -> None:
        self.spec = spec
        self.value = value


# Attribute hints needed by the CFturbo batch XML schema.  Values are fixed
# local metadata; callers can only select registered parameter ids.
_BATCH_CONTAINER_ATTRIBUTES: dict[tuple[str, ...], dict[str, str]] = {
    ("DesignPoint_Pump",): {"Type": "Object"},
    ("PolyList_CFturboDesign",): {"Type": "Object"},
    ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller"): {
        "Type": "Object",
        "Name": "Impeller",
        "Index": "1",
    },
    ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller", "MainDimensions"): {"Type": "Object"},
    (
        "PolyList_CFturboDesign",
        "CFturboDesign_RadialImpeller",
        "MainDimensions",
        "MainDimensionsElement",
    ): {"Type": "Object", "Name": "Version 1."},
    ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller", "BladeProperties"): {"Type": "Object"},
    # Kept for batch files produced by earlier server versions.
    ("CFturboDesign_RadialImpeller",): {"Type": "Object", "Name": "Impeller", "Index": "1"},
    ("CFturboDesign_RadialImpeller", "MainDimensions"): {"Type": "Object"},
    (
        "CFturboDesign_RadialImpeller",
        "MainDimensions",
        "MainDimensionsElement",
    ): {"Type": "Object", "Name": "Version 1."},
    ("CFturboDesign_RadialImpeller", "BladeProperties"): {"Type": "Object"},
}


def _attributes(attributes: dict[str, str]) -> str:
    return "".join(f" {name}={quoteattr(str(value))}" for name, value in attributes.items())


def _render_tree(tree: dict[str, object], path: tuple[str, ...], indent: int) -> list[str]:
    prefix = "\t" * indent
    lines: list[str] = []
    for name, item in tree.items():
        here = (*path, name)
        if isinstance(item, _Leaf):
            specification = item.spec
            value = str(int(item.value)) if specification.xml_type == "Integer" else f"{float(item.value):.17g}"
            attributes = {
                "Type": specification.xml_type,
                "Caption": specification.caption,
                "Desc": specification.description,
                "Alias": "",
            }
            if specification.emit_unit:
                attributes["Unit"] = specification.unit
            leaf_attributes = _attributes(attributes)
            lines.append(f"{prefix}<{name}{leaf_attributes}>{value}</{name}>")
            continue
        assert isinstance(item, dict)
        attributes = _BATCH_CONTAINER_ATTRIBUTES.get(here, {"Type": "Object"})
        lines.append(f"{prefix}<{name}{_attributes(attributes)}>")
        lines.extend(_render_tree(item, here, indent + 1))
        lines.append(f"{prefix}</{name}>")
    return lines


def render_update_batch(
    *,
    input_file: str,
    output_file: str,
    updates_internal: dict[ParameterKey, Number],
    version: str = "2026.2",
) -> str:
    """Render a CFturbo 2026.2 update file for registered parameter elements.

    Values are already in CFturbo internal units. Semantic API units and
    constraints are handled by ``domain.parameters`` before this function.
    """
    tree: dict[str, object] = {}
    for (parent, tag), value in updates_internal.items():
        key = (parent, tag)
        specification = PARAMETERS_BY_ELEMENT.get(key)
        if specification is None:
            raise ValueError(f"unregistered CFturbo element: {parent}/{tag}")
        batch_parent = specification.effective_batch_parent
        if not batch_parent:
            raise ValueError(f"parameter has no batch path: {specification.id}")
        cursor = tree
        for component in batch_parent:
            child = cursor.setdefault(component, {})
            if not isinstance(child, dict):
                raise ValueError("batch path collides with a scalar parameter")
            cursor = child
        if tag in cursor:
            raise ValueError(f"duplicate batch parameter: {specification.id}")
        cursor[tag] = _Leaf(specification, value)

    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f"<CFturboFile Version={quoteattr(version)}>",
        f"\t<CFturboBatchProject InputFile={quoteattr('.' + chr(92) + input_file)}>",
        "\t\t<Updates>",
        f'\t\t\t<CFturboProject Type="Object" Version={quoteattr(version)}>',
    ]
    lines.extend(_render_tree(tree, (), 4))
    lines.extend(
        [
            "\t\t\t</CFturboProject>",
            "\t\t</Updates>",
            '\t\t<BatchAction Type="Object" Name="Save" Desc="CFT file name of modified project">',
            f"\t\t\t<OutputFile>{output_file}</OutputFile>",
            "\t\t</BatchAction>",
            "\t\t<Output/>",
            "\t</CFturboBatchProject>",
            "</CFturboFile>",
            "",
        ]
    )
    return "\n".join(lines)


def _collect_values(element: ET.Element, path: tuple[str, ...], values: dict[str, Number]) -> None:
    for child in element:
        here = (*path, child.tag)
        if len(child):
            _collect_values(child, here, values)
            continue
        key = "/".join(here)
        specification = PARAMETERS_BY_BATCH_KEY.get(key) or PARAMETERS_BY_ELEMENT_KEY.get(key)
        if specification is None or not (child.text or "").strip():
            continue
        try:
            number = float(child.text or "")
        except ValueError:
            continue
        values[specification.element_key] = int(round(number)) if specification.xml_type == "Integer" else number


def parse_result(path: Path) -> dict[str, object]:
    """Read actual values from ``.cft-res`` and extract the Save action state."""
    root = ET.parse(path).getroot()
    save_action = None
    for action in root.findall(".//BatchAction"):
        if action.get("Name") == "Save":
            save_action = action
            break
    state = save_action.findtext("State") if save_action is not None else None
    values: dict[str, Number] = {}
    for project in root.findall(".//Updates/CFturboProject"):
        _collect_values(project, (), values)
    return {"state": (state or "missing").strip(), "values": values}


def read_version(cft_path: Path) -> str:
    try:
        root = ET.parse(cft_path).getroot()
        version = root.get("Version") or "2026.2"
        parts = version.split(".")
        return ".".join(parts[:2])
    except (ET.ParseError, OSError, AttributeError) as exc:
        raise ValueError(f"not a readable CFturbo XML project: {cft_path}: {exc}") from exc


def _optional_float(parent: ET.Element | None, tag: str) -> float | None:
    if parent is None:
        return None
    text = (parent.findtext(tag) or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _optional_text(parent: ET.Element | None, tag: str) -> str | None:
    if parent is None:
        return None
    text = (parent.findtext(tag) or "").strip()
    return text or None


def _optional_bool(parent: ET.Element | None, tag: str) -> bool | None:
    value = _optional_text(parent, tag)
    if value is None:
        return None
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    return None


def _project_summary(project: ET.Element) -> dict[str, object]:
    design_point = project.find("DesignPoint_Pump")
    impeller = project.find("PolyList_CFturboDesign/CFturboDesign_RadialImpeller")
    main = impeller.find("MainDimensions/MainDimensionsElement") if impeller is not None else None
    blades = impeller.find("BladeProperties") if impeller is not None else None
    fluid = design_point.find("FluidLiquid") if design_point is not None else None
    design_index = (project.findtext("CurrentDesignIndex") or "").strip()
    geometry: dict[str, object] = {
        "impeller_component": "CFturboDesign_RadialImpeller" if impeller is not None else None,
        "outlet_diameter_m": _optional_float(main, "d2"),
        "outlet_width_m": _optional_float(main, "b2"),
        "suction_diameter_m": _optional_float(main, "dS"),
        "hub_diameter_m": _optional_float(main, "dH"),
        "blade_count": None,
    }
    if blades is not None:
        raw_blades = _optional_float(blades, "nBl")
        geometry["blade_count"] = int(round(raw_blades)) if raw_blades is not None else None
    components: list[dict[str, object]] = []
    polylist = project.find("PolyList_CFturboDesign")
    if polylist is not None:
        for component in polylist:
            raw_index = component.attrib.get("Index")
            components.append(
                {
                    "tag": component.tag,
                    "name": component.attrib.get("Name"),
                    "index": int(raw_index) if raw_index and raw_index.isdigit() else None,
                }
            )
    fluid_values: dict[str, float] = {}
    if fluid is not None:
        for tag in ("FluidCp", "FluidRho", "FluidVapPressure", "FluidVisc", "FluidLambda"):
            number = _optional_float(fluid, tag)
            if number is not None:
                fluid_values[tag] = number
    observed: dict[str, object] = {
        "design_point": {
            "energy_mode": _optional_text(design_point, "EnergyMode"),
            "flow_mode": _optional_text(design_point, "FlowMode"),
            "rotational_direction": _optional_text(design_point, "RotDir"),
            "swirl_mode": _optional_text(design_point, "SwirlMode"),
            "fluid_model": _optional_text(design_point, "FluidLiquidModel"),
            "inlet_total_temperature_k": _optional_float(design_point, "TtInlet"),
            "inlet_swirl_angle_hub_rad": _optional_float(design_point, "Alphahub"),
            "inlet_swirl_angle_shroud_rad": _optional_float(design_point, "Alphashroud"),
        },
        "impeller": {
            "present": impeller is not None,
            "component_name": impeller.attrib.get("Name") if impeller is not None else None,
            "style": _optional_text(main, "Type"),
            "unshrouded": _optional_bool(main, "UnShrouded"),
            "splitter_blades": _optional_bool(main, "SplitterBlades"),
            "main_dimensions_auto_update": _optional_bool(main, "AutoUpdate"),
            "parameters_auto_update": _optional_bool(main, "ParaEffAutoUpdate"),
            "has_alternative_speed": _optional_bool(main, "HasAlternativeSpeed"),
            "diameter_selection_mode": _optional_text(main, "d2Type"),
            "outlet_width_selection_mode": _optional_text(main, "b2Type"),
            "suction_diameter_selection_mode": _optional_text(main, "dsType"),
            "work_coefficient": _optional_float(main, "Psi"),
            "outlet_width_ratio": _optional_float(main, "b2_d2"),
            "intake_coefficient": _optional_float(main, "Eps"),
            "hydraulic_efficiency": _optional_float(main, "EtaH"),
            "volumetric_efficiency": _optional_float(main, "EtaV"),
            "mechanical_efficiency": _optional_float(main, "EtaM"),
            "blade_count": geometry["blade_count"],
            "blade_property_auto_update": {
                "AutoUpdate1": _optional_bool(blades, "AutoUpdate1"),
                "AutoUpdate2": _optional_bool(blades, "AutoUpdate2"),
            },
        },
        "fluid": fluid_values,
    }
    return {
        "title": (project.findtext("Title") or "").strip(),
        "project_type": (project.findtext("ProjectType") or "").strip(),
        "current_design_index": int(design_index) if design_index.isdigit() else None,
        "geometry": geometry,
        "components": components,
        "observed": observed,
    }


def parse_project_values(cft_path: Path) -> dict[str, object]:
    """Parse the saved project itself so verification does not trust only .cft-res."""
    try:
        root = ET.parse(cft_path).getroot()
    except (ET.ParseError, OSError) as exc:
        raise ValueError(f"not a readable CFturbo XML project: {cft_path}: {exc}") from exc
    if root.tag != "CFturboFile":
        raise ValueError(f"unexpected CFturbo project root element: {root.tag}")
    project = root.find("CFturboProject")
    if project is None:
        raise ValueError("CFturbo project has no CFturboProject element")
    design_points = project.findall("DesignPoint_Pump")
    if len(design_points) != 1:
        raise ValueError("CFturbo project must contain exactly one DesignPoint_Pump")
    values: dict[str, Number] = {}
    for specification in PARAMETERS:
        if specification.scale_to_internal != 1.0:
            continue
        matches = project.findall(specification.element_key)
        if not matches:
            continue
        text = (matches[0].text or "").strip()
        if not text:
            continue
        try:
            number = float(text)
        except ValueError:
            continue
        values[specification.element_key] = int(round(number)) if specification.xml_type == "Integer" else number
    return {
        "version": root.get("Version") or (project.findtext("Version") or "").strip() or None,
        "values": values,
        "summary": _project_summary(project),
    }
