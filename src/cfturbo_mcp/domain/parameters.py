"""Version-checked, unit-explicit CFturbo parameter registry.

Only inputs that have an explicit CFturbo project/result representation and
that can be carried by the batch XML are listed here.  Raw XML paths are never
accepted from an MCP caller.  Geometry inputs remain subject to CFturbo's own
design-mode constraints and automatic corrections.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

type Number = int | float
type ParameterKey = tuple[tuple[str, ...], str]


@dataclass(frozen=True, slots=True)
class CftParameterSpec:
    id: str
    parent: tuple[str, ...]
    xml_tag: str
    xml_type: str
    unit: str
    caption: str
    description: str
    group: str = "design_point"
    scale_to_internal: float = 1.0
    positive: bool = True
    maximum: float | None = None
    emit_unit: bool = True
    # Path below CFturboProject in an Updates block.  Most parameters use the
    # project path directly; PolyList wrappers are omitted by CFturbo's batch
    # format, and component nodes are addressed directly.
    batch_parent: tuple[str, ...] | None = None

    @property
    def key(self) -> ParameterKey:
        return (self.parent, self.xml_tag)

    @property
    def element_key(self) -> str:
        return "/".join((*self.parent, self.xml_tag))

    @property
    def effective_batch_parent(self) -> tuple[str, ...]:
        return self.batch_parent if self.batch_parent is not None else self.parent

    def validate_external(self, value: object) -> Number:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{self.id} must be numeric")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{self.id} must be finite")
        if self.positive and number <= 0:
            raise ValueError(f"{self.id} must be greater than zero")
        if self.maximum is not None and number > self.maximum:
            raise ValueError(f"{self.id} must be <= {self.maximum:g}")
        if self.xml_type == "Integer":
            if not number.is_integer():
                raise ValueError(f"{self.id} must be an integer")
            return int(number)
        return number

    def to_internal(self, value: object) -> Number:
        number = self.validate_external(value)
        if self.xml_type == "Integer":
            if self.scale_to_internal != 1.0:
                raise ValueError(f"{self.id} has an unsupported integer scale")
            return int(number)
        return float(number) * self.scale_to_internal

    def from_internal(self, value: Number) -> Number:
        raw = float(value) / self.scale_to_internal
        if self.xml_type == "Integer":
            return int(round(raw))
        # CFturbo stores nRot in /s; multiply back for display without exposing
        # binary noise such as 3580.000000000002 rpm.
        return float(f"{raw:.12g}")

    def public_dict(self) -> dict[str, object]:
        data = asdict(self)
        data.pop("scale_to_internal")
        data["parent"] = ".".join(self.parent)
        data["batch_parent"] = ".".join(self.effective_batch_parent)
        constraints = []
        if self.positive:
            constraints.append("> 0")
        if self.maximum is not None:
            constraints.append(f"<= {self.maximum:g}")
        data["constraint"] = " and ".join(constraints) if constraints else "finite"
        return data


_DESIGN_POINT = ("DesignPoint_Pump",)
_IMPELLER = ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller")
_MAIN_DIMENSIONS = (*_IMPELLER, "MainDimensions", "MainDimensionsElement")
_BLADE_PROPERTIES = (*_IMPELLER, "BladeProperties")


PARAMETERS: tuple[CftParameterSpec, ...] = (
    CftParameterSpec(
        id="design.flow_rate_m3s",
        parent=_DESIGN_POINT,
        xml_tag="QFlow",
        xml_type="Float",
        unit="m³/s",
        caption="Volume flow",
        description="Volume flow (constant throughout the entire machine)",
    ),
    CftParameterSpec(
        id="design.flow_rate_m3h",
        parent=_DESIGN_POINT,
        xml_tag="QFlow",
        xml_type="Float",
        unit="m³/h",
        caption="Volume flow",
        description="Volumetric flow at the design point, in m³/h; converted to CFturbo internal m³/s.",
        scale_to_internal=1.0 / 3600.0,
    ),
    CftParameterSpec(
        id="design.head_m",
        parent=_DESIGN_POINT,
        xml_tag="Head",
        xml_type="Float",
        unit="m",
        caption="Head",
        description="Head (can be split in the stages)",
    ),
    CftParameterSpec(
        id="design.speed_rpm",
        parent=_DESIGN_POINT,
        xml_tag="nRot",
        xml_type="Float",
        unit="rpm",
        caption="Revolutions",
        description="Design-point rotational speed in revolutions per minute.",
        scale_to_internal=1.0 / 60.0,
    ),
    CftParameterSpec(
        id="design.speed_rps",
        parent=_DESIGN_POINT,
        xml_tag="nRot",
        xml_type="Float",
        unit="/s",
        caption="Revolutions",
        description="Rotational speed",
    ),
    CftParameterSpec(
        id="design.inlet_total_pressure_pa",
        parent=_DESIGN_POINT,
        xml_tag="ptInlet",
        xml_type="Float",
        unit="Pa",
        caption="Pressure (total)",
        description="Pressure (total)",
    ),
    CftParameterSpec(
        id="impeller.outlet_diameter_m",
        parent=_MAIN_DIMENSIONS,
        xml_tag="d2",
        xml_type="Float",
        unit="m",
        caption="Impeller diameter",
        description="Defined at midline position",
        group="impeller_main_dimensions",
        batch_parent=_MAIN_DIMENSIONS,
    ),
    CftParameterSpec(
        id="impeller.outlet_width_m",
        parent=_MAIN_DIMENSIONS,
        xml_tag="b2",
        xml_type="Float",
        unit="m",
        caption="Outlet width",
        description="Distance between hub and shroud at outlet",
        group="impeller_main_dimensions",
        batch_parent=_MAIN_DIMENSIONS,
    ),
    CftParameterSpec(
        id="impeller.suction_diameter_m",
        parent=_MAIN_DIMENSIONS,
        xml_tag="dS",
        xml_type="Float",
        unit="m",
        caption="Suction diameter",
        description="Outer diameter at inlet side",
        group="impeller_main_dimensions",
        batch_parent=_MAIN_DIMENSIONS,
    ),
    CftParameterSpec(
        id="impeller.hub_diameter_m",
        parent=_MAIN_DIMENSIONS,
        xml_tag="dH",
        xml_type="Float",
        unit="m",
        caption="Hub diameter",
        description="Inner diameter at inlet side",
        group="impeller_main_dimensions",
        batch_parent=_MAIN_DIMENSIONS,
    ),
    CftParameterSpec(
        id="impeller.blade_count",
        parent=_BLADE_PROPERTIES,
        xml_tag="nBl",
        xml_type="Integer",
        unit="1",
        caption="Number of blades",
        description="Number of blades (incl. splitter)",
        group="impeller_blades",
        emit_unit=False,
        batch_parent=_BLADE_PROPERTIES,
    ),
)

PARAMETERS_BY_ID = {item.id: item for item in PARAMETERS}
# XML metadata describes the canonical internal-unit element (m³/s for QFlow).
PARAMETERS_BY_ELEMENT: dict[ParameterKey, CftParameterSpec] = {
    item.key: item for item in PARAMETERS if item.scale_to_internal == 1.0
}
PARAMETERS_BY_ELEMENT_KEY = {item.element_key: item for item in PARAMETERS}
PARAMETERS_BY_BATCH_KEY = {
    "/".join((*item.effective_batch_parent, item.xml_tag)): item
    for item in PARAMETERS
    if item.key in PARAMETERS_BY_ELEMENT
}


def element_key(parent: tuple[str, ...], tag: str) -> str:
    return "/".join((*parent, tag))


def canonicalize_updates(updates: dict[str, Number]) -> tuple[dict[ParameterKey, Number], list[str]]:
    """Validate semantic ids and return internal values keyed by XML element.

    Unit aliases that map to the same element are rejected when both are sent
    in one request, avoiding ambiguous last-writer-wins behaviour.
    """
    if not updates:
        raise ValueError("updates must contain at least one parameter")
    unknown = sorted(set(updates) - set(PARAMETERS_BY_ID))
    if unknown:
        raise ValueError("unknown parameter id(s): " + ", ".join(unknown))
    canonical: dict[ParameterKey, Number] = {}
    for key, value in updates.items():
        spec = PARAMETERS_BY_ID[key]
        if spec.key in canonical:
            raise ValueError(f"{key} conflicts with another alias for the same CFturbo element")
        canonical[spec.key] = spec.to_internal(value)
    return canonical, list(updates)


def realize_requested(requested_keys: list[str], realized_internal: dict[str, Number]) -> dict[str, Number]:
    realized: dict[str, Number] = {}
    for key in requested_keys:
        spec = PARAMETERS_BY_ID[key]
        if spec.element_key in realized_internal:
            realized[key] = spec.from_internal(realized_internal[spec.element_key])
    return realized


def describe_project_values(values: dict[str, Number]) -> dict[str, dict[str, object]]:
    """Present every unit-explicit alias of the actual project values."""
    result: dict[str, dict[str, object]] = {}
    for spec in PARAMETERS:
        if spec.element_key in values:
            result[spec.id] = {
                "value": spec.from_internal(values[spec.element_key]),
                "unit": spec.unit,
                "group": spec.group,
                "element": spec.element_key,
            }
    return result


def assess_project_batch_parameters(
    values: dict[str, Number],
    observed: dict[str, object],
) -> dict[str, object]:
    """Assess registry ids against the actual saved project and known mode flags.

    This is a conservative software-capability check, not an engineering
    suitability judgment. Only modes validated for CFturbo 2026.2 radial-pump
    projects are reported as available; other recognized-but-unvalidated modes
    are left explicitly unavailable rather than guessed.
    """
    design_point = observed.get("design_point")
    design_point = design_point if isinstance(design_point, dict) else {}
    impeller = observed.get("impeller")
    impeller = impeller if isinstance(impeller, dict) else {}
    radial_present = impeller.get("present") is True
    available: list[dict[str, object]] = []
    unavailable: list[dict[str, object]] = []
    for spec in PARAMETERS:
        reason: str | None = None
        observed_mode: object = None
        if spec.element_key not in values:
            reason = "element_not_present_in_saved_project"
        elif spec.id.startswith("design.flow_rate_"):
            observed_mode = design_point.get("flow_mode")
            if observed_mode != "Volume flow (total)":
                reason = "unsupported_flow_mode_for_volume_flow_parameter"
        elif spec.id == "design.head_m":
            observed_mode = design_point.get("energy_mode")
            if observed_mode != "Head":
                reason = "unsupported_energy_mode_for_head_parameter"
        elif spec.id in {
            "impeller.outlet_diameter_m",
            "impeller.outlet_width_m",
            "impeller.suction_diameter_m",
            "impeller.hub_diameter_m",
        }:
            if not radial_present:
                reason = "radial_impeller_not_present"
            else:
                observed_mode = impeller.get("main_dimensions_auto_update")
                if observed_mode is True:
                    reason = "main_dimensions_auto_update_enabled"
                elif observed_mode is not False:
                    reason = "main_dimensions_auto_update_mode_unknown"
        elif spec.id == "impeller.blade_count":
            if not radial_present:
                reason = "radial_impeller_not_present"
        if reason is None:
            available.append(
                {
                    "id": spec.id,
                    "unit": spec.unit,
                    "group": spec.group,
                    "element": spec.element_key,
                }
            )
        else:
            entry: dict[str, object] = {
                "id": spec.id,
                "element": spec.element_key,
                "reason": reason,
            }
            if observed_mode is not None:
                entry["observed_mode"] = observed_mode
            unavailable.append(entry)
    return {
        "available": available,
        "unavailable": unavailable,
        "basis": (
            "registered element present in the saved project and recognized CFturbo "
            "2026.2 radial-pump modes; software capability only"
        ),
    }
