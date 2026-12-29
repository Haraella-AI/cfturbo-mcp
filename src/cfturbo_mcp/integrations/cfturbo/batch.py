"""Generate CFturbo batch update XML and parse its result/project contracts."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import quoteattr

from cfturbo_mcp.shared.parameters import (
    GEOMETRY_CONSTRAINT_KEYS,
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


class _ArrayLeaf:
    def __init__(self, spec: CftParameterSpec, value: Number) -> None:
        self.spec = spec
        self.value = value


# Attribute hints needed by the CFturbo batch XML schema.  Values are fixed
# local metadata; callers can only select registered parameter ids.
_BATCH_CONTAINER_ATTRIBUTES: dict[tuple[str, ...], dict[str, str]] = {
    ("DesignPoint_Pump",): {"Type": "Object"},
    ("PolyList_CFturboDesign",): {"Type": "Object"},
    ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller"): {"Type": "Object"},
    ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller", "MainDimensions"): {"Type": "Object"},
    (
        "PolyList_CFturboDesign",
        "CFturboDesign_RadialImpeller",
        "MainDimensions",
        "MainDimensionsElement",
    ): {"Type": "Object", "Name": "Version 1."},
    ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller", "BladeProperties"): {"Type": "Object"},
    (
        "PolyList_CFturboDesign",
        "CFturboDesign_RadialImpeller",
        "BladeProperties",
        "BladePropsArray",
    ): {"Type": "Object", "Name": "BladeValues"},
    (
        "PolyList_CFturboDesign",
        "CFturboDesign_RadialImpeller",
        "BladeProperties",
        "BladePropsArray",
        "BladePropsML",
    ): {"Type": "Object", "Name": "Main blade", "Index": "0"},
    # Kept for batch files produced by earlier server versions.
    ("CFturboDesign_RadialImpeller",): {"Type": "Object"},
    ("CFturboDesign_RadialImpeller", "MainDimensions"): {"Type": "Object"},
    (
        "CFturboDesign_RadialImpeller",
        "MainDimensions",
        "MainDimensionsElement",
    ): {"Type": "Object", "Name": "Version 1."},
    ("CFturboDesign_RadialImpeller", "BladeProperties"): {"Type": "Object"},
    ("CFturboDesign_RadialImpeller", "BladeProperties", "BladePropsArray"): {
        "Type": "Object",
        "Name": "BladeValues",
    },
    (
        "CFturboDesign_RadialImpeller",
        "BladeProperties",
        "BladePropsArray",
        "BladePropsML",
    ): {"Type": "Object", "Name": "Main blade", "Index": "0"},
}

_COMPONENT_PATHS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller"),
        ("CFturboDesign_RadialImpeller",),
    }
)

_CONSTRAINT_OUTPUT_TAGS: dict[str, str] = {
    "MaxSphereRadius": "max_sphere_radius_m",
    "B2BDistance_LE": "blade_to_blade_distance_le_m",
    "B2BDistance_TE": "blade_to_blade_distance_te_m",
    "H2SDistance_TE": "hub_to_shroud_distance_te_m",
}
assert tuple(_CONSTRAINT_OUTPUT_TAGS.values()) == GEOMETRY_CONSTRAINT_KEYS


def _attributes(attributes: dict[str, str]) -> str:
    return "".join(f" {name}={quoteattr(str(value))}" for name, value in attributes.items())


def _render_tree(
    tree: dict[str, object],
    path: tuple[str, ...],
    indent: int,
    *,
    component_name: str | None,
) -> list[str]:
    prefix = "\t" * indent
    lines: list[str] = []
    for name, item in tree.items():
        here = (*path, name)
        if isinstance(item, _ArrayLeaf):
            specification = item.spec
            value = f"{float(item.value):.17g}"
            attributes = {
                "Count": str(specification.array_count),
                "Type": "Array1",
                "Caption": specification.caption,
                "Desc": specification.description,
                "Alias": "",
            }
            if specification.emit_unit:
                attributes["Unit"] = specification.xml_unit_name
            lines.append(f"{prefix}<{name}{_attributes(attributes)}>")
            for index in specification.array_indices:
                lines.append(
                    f'{prefix}\t<Value Type="Float" Index="{index}">{value}</Value>'
                )
            lines.append(f"{prefix}</{name}>")
            continue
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
                attributes["Unit"] = specification.xml_unit_name
            leaf_attributes = _attributes(attributes)
            lines.append(f"{prefix}<{name}{leaf_attributes}>{value}</{name}>")
            continue
        assert isinstance(item, dict)
        attributes = dict(_BATCH_CONTAINER_ATTRIBUTES.get(here, {"Type": "Object"}))
        if here in _COMPONENT_PATHS:
            # CFturbo addresses the component by its saved Name. Renamed
            # instances such as "[Impeller_1]" are common, so never guess it.
            if not component_name:
                raise ValueError(
                    "batch update targets CFturboDesign_RadialImpeller but the source project "
                    "component has no Name attribute"
                )
            attributes["Name"] = component_name
            # CFturbo's batch template uses 1-based object ordinals here. The
            # saved project (and the .cft-res echo) stores Index="0"; observed
            # successful batches write Index="1" while addressing by saved Name.
            attributes["Index"] = "1"
        lines.append(f"{prefix}<{name}{_attributes(attributes)}>")
        lines.extend(
            _render_tree(
                item,
                here,
                indent + 1,
                component_name=component_name,
            )
        )
        lines.append(f"{prefix}</{name}>")
    return lines


def _render_output_block(component_name: str | None) -> list[str]:
    if not component_name:
        raise ValueError(
            "geometry constraint output targets CFturboDesign_RadialImpeller but the source project "
            "component has no Name attribute"
        )
    return [
        "\t\t<Output>",
        '\t\t\t<CFturboProject Type="Object">',
        '\t\t\t\t<PolyList_CFturboDesign Type="Object">',
        f'\t\t\t\t\t<CFturboDesign_RadialImpeller Type="Object" Name={quoteattr(component_name)} Index="1">',
        '\t\t\t\t\t\t<SkeletonLines Type="Object">',
        '\t\t\t\t\t\t\t<Info_RotSym Type="Object" Name="Info_Blade_Passage">',
        '\t\t\t\t\t\t\t\t<MaxSphereRadius Type="Float" Caption="Max. sphere radius" '
        'Desc="Maximum sphere radius inside blade passage" Alias="" Unit="m">0</MaxSphereRadius>',
        '\t\t\t\t\t\t\t\t<B2BDistance_LE Type="Float" Caption="Distance blade-to-blade" '
        'Desc="Smallest distance between neighboring blades" Alias="" Unit="m">0</B2BDistance_LE>',
        '\t\t\t\t\t\t\t\t<B2BDistance_TE Type="Float" Caption="Distance blade-to-blade" '
        'Desc="Smallest distance between neighboring blades" Alias="" Unit="m">0</B2BDistance_TE>',
        '\t\t\t\t\t\t\t\t<H2SDistance_TE Type="Float" Caption="Distance hub-to-shroud" '
        'Desc="Smallest distance between hub and shroud" Alias="" Unit="m">0</H2SDistance_TE>',
        "\t\t\t\t\t\t\t</Info_RotSym>",
        "\t\t\t\t\t\t</SkeletonLines>",
        "\t\t\t\t\t</CFturboDesign_RadialImpeller>",
        "\t\t\t\t</PolyList_CFturboDesign>",
        "\t\t\t</CFturboProject>",
        "\t\t</Output>",
    ]


def render_update_batch(
    *,
    input_file: str,
    output_file: str,
    updates_internal: dict[ParameterKey, Number],
    version: str = "2026.2",
    component_name: str | None = None,
    include_performance_1d: bool = False,
    include_geometry_constraints: bool = False,
    performance_base_name: str = "performance",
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
        cursor[tag] = (
            _ArrayLeaf(specification, value) if specification.array_count is not None else _Leaf(specification, value)
        )

    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        f"<CFturboFile Version={quoteattr(version)}>",
        f"\t<CFturboBatchProject InputFile={quoteattr('.' + chr(92) + input_file)}>",
        "\t\t<Updates>",
        f'\t\t\t<CFturboProject Type="Object" Version={quoteattr(version)}>',
    ]
    lines.extend(
        _render_tree(
            tree,
            (),
            4,
            component_name=component_name,
        )
    )
    lines.extend(
        [
            "\t\t\t</CFturboProject>",
            "\t\t</Updates>",
        ]
    )
    if include_performance_1d:
        lines.extend(
            [
                '\t\t<BatchAction Type="Object" Name="Export">',
                "\t\t\t<WorkingDir>.</WorkingDir>",
                f"\t\t\t<BaseFileName>{performance_base_name}</BaseFileName>",
                '\t\t\t<ExportInterface Type="Enum">PerformanceData</ExportInterface>',
                "\t\t</BatchAction>",
            ]
        )
    lines.extend(
        [
            '\t\t<BatchAction Type="Object" Name="Save" Desc="CFT file name of modified project">',
            f"\t\t\t<OutputFile>{output_file}</OutputFile>",
            "\t\t</BatchAction>",
        ]
    )
    if include_geometry_constraints:
        lines.extend(_render_output_block(component_name))
    else:
        lines.append("\t\t<Output/>")
    lines.extend(["\t</CFturboBatchProject>", "</CFturboFile>", ""])
    return "\n".join(lines)


def _collect_values(element: ET.Element, path: tuple[str, ...], values: dict[str, Number]) -> None:
    for child in element:
        here = (*path, child.tag)
        array_spec = PARAMETERS_BY_ELEMENT_KEY.get("/".join(here))
        if array_spec is not None and array_spec.array_count is not None:
            if len(child):
                array_values = child.findall("Value")
                chosen = next(
                    (item for item in array_values if item.attrib.get("Index") == "0"),
                    array_values[0] if array_values else None,
                )
                if chosen is not None and (chosen.text or "").strip():
                    try:
                        number = float(chosen.text or "")
                    except ValueError:
                        number = None
                    if number is not None:
                        values[array_spec.element_key] = number
            continue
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
    outputs: dict[str, float] = {}
    for output in root.findall(".//Output"):
        for element in output.iter():
            key = _CONSTRAINT_OUTPUT_TAGS.get(element.tag)
            if key is None or len(element):
                continue
            text = (element.text or "").strip()
            if not text:
                continue
            try:
                outputs[key] = float(text)
            except ValueError:
                continue
    return {"state": (state or "missing").strip(), "values": values, "outputs": outputs}


def _performance_curve_semantic(name: str, description: str) -> str:
    text = f"{name} {description}".lower()
    if "efficiency" in text or "η" in name:
        return "efficiency_pct"
    if "pressure" in text or "Δpt" in name or "δpt" in text:
        return "total_pressure_diff_bar"
    return "unknown"


def parse_performance(path: Path) -> dict[str, object]:
    """Parse CFturbo's PerformanceData export (``.cft-pp``).

    The export stores 1D characteristic curves as (mass flow kg/s, value)
    pairs. Unit meaning is identified from the curve name/description; unknown
    curves are preserved with ``semantic="unknown"`` instead of guessed.
    """
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as exc:
        raise ValueError(f"not a readable CFturbo performance export: {path}: {exc}") from exc
    if root.tag != "CFturboPerformancePredictionFile":
        raise ValueError(f"unexpected CFturbo performance export root element: {root.tag}")
    curves: list[dict[str, object]] = []
    for curve in root.findall("Characteristic/Curve"):
        name = curve.get("Name") or ""
        description = curve.get("Desc") or ""
        x_values: list[float] = []
        y_values: list[float] = []
        for value in curve.findall("Points/Value"):
            x_text = value.findtext("x")
            y_text = value.findtext("y")
            if x_text is None or y_text is None:
                continue
            try:
                x = float(x_text)
                y = float(y_text)
            except ValueError:
                continue
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            x_values.append(x)
            y_values.append(y)
        if not x_values:
            continue
        order = sorted(range(len(x_values)), key=lambda index: x_values[index])
        semantic = _performance_curve_semantic(name, description)
        y_unit = "%" if semantic == "efficiency_pct" else "bar" if semantic == "total_pressure_diff_bar" else None
        curves.append(
            {
                "semantic": semantic,
                "name": name,
                "description": description,
                "x": [x_values[index] for index in order],
                "y": [y_values[index] for index in order],
                "x_unit": "kg/s",
                "y_unit": y_unit,
            }
        )
    if not curves:
        raise ValueError(f"CFturbo performance export has no readable curves: {path}")
    version = root.get("Version") or (root.findtext("Version") or "").strip() or None
    return {
        "version": version,
        "x_quantity": "mass_flow",
        "x_unit": "kg/s",
        "curves": curves,
    }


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


def _blade_angle_data(blades: ET.Element | None, tag: str) -> dict[str, float] | None:
    """Read CFturbo's sparse angle array (for example index 0=hub, 4=shroud)."""
    if blades is None:
        return None
    node = blades.find(f".//{tag}")
    if node is None:
        return None
    values: dict[str, float] = {}
    for value in node.findall("Value"):
        index = value.attrib.get("Index")
        text = (value.text or "").strip()
        if index is None or not text:
            continue
        try:
            values[index] = round(math.degrees(float(text)), 9)
        except ValueError:
            continue
    return values or None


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
    radial_components = [item for item in components if item.get("tag") == "CFturboDesign_RadialImpeller"]
    radial_component = radial_components[0] if len(radial_components) == 1 else None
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
            "component_index": radial_component.get("index") if radial_component is not None else None,
            "component_count": len(radial_components),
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
            "blade_angle_leading_edge_deg": _blade_angle_data(blades, "Beta1"),
            "blade_angle_trailing_edge_deg": _blade_angle_data(blades, "Beta2"),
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
        if specification.scale_to_internal != 1.0 and specification.array_count is None:
            continue
        matches = project.findall(specification.element_key)
        if not matches:
            continue
        node = matches[0]
        if specification.array_count is not None:
            array_values = node.findall("Value")
            chosen = next(
                (item for item in array_values if item.attrib.get("Index") == "0"),
                array_values[0] if array_values else None,
            )
            node = chosen if chosen is not None else node
        text = (node.text or "").strip()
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


def resolve_batch_component(cft_path: Path) -> dict[str, object]:
    """Resolve the single radial-impeller component a batch update can address.

    CFturbo stores renamed components as e.g. ``Name="[Impeller_1]"``. The
    batch interpreter matches that stored Name, so callers must pass the value
    read from the source project rather than a hard-coded component name.
    """
    parsed = parse_project_values(cft_path)
    summary = parsed.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    components = summary.get("components")
    components = components if isinstance(components, list) else []
    radial = [
        item
        for item in components
        if isinstance(item, dict) and item.get("tag") == "CFturboDesign_RadialImpeller"
    ]
    if len(radial) != 1:
        raise ValueError(
            "batch update requires exactly one CFturboDesign_RadialImpeller component; "
            f"found {len(radial)}"
        )
    component = radial[0]
    name = component.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            "the CFturboDesign_RadialImpeller component in the source project has no usable Name attribute"
        )
    return {
        "tag": "CFturboDesign_RadialImpeller",
        "name": name,
        "index": component.get("index"),
    }
